"""질문 처리 Lambda (3주차: RAG).

흐름
  1. 질문을 BGE-M3로 벡터화
  2. 조각 테이블 전체를 Scan해 문장 벡터와 코사인 유사도 계산
  3. 가장 높은 유사도가 기준값 이상이면 상위 TOP_K개를 모두 선택, 미만이면 "근거 없음"
  4. EXAONE에 질문과 문장(출처 ID 포함)을 주고 {"answer", "source_ids"} JSON으로 답을 받음
  5. 모델이 댄 출처 ID가 3단계에서 고른 문장인지 확인하고, DB의 원문을 근거로 돌려줌

환경 변수
  TABLE_NAME, ALLOW_ORIGIN
  MODEL_URL       모델 서버(내부 ALB) 주소
  EMBED_MODEL     기본 bge-m3
  CHAT_MODEL      기본 exaone3.5:2.4b
  TOP_K           기본 7
  MIN_SCORE       근거가 있다고 볼 최고 유사도, 기본 0.5 (테스트 질문으로 조정)
  MODEL_TIMEOUT   답변 생성 호출 제한 시간(초), 기본 25. 임베딩 호출은 EMBED_TIMEOUT(10초).
                  어느 호출이든 'Lambda 남은 시간 - 3초'를 넘지 않는다. 남은 시간이 3초 이하면
                  모델을 부르지 않고 model_timeout으로 처리한다(Lambda 강제 종료 전에 504를 돌려주려는 것).

로그(요청마다 JSON 한 줄, 질문 원문은 기록하지 않음)
  status      answer / no_evidence / bad_request / model_timeout / model_unavailable / error
  embed_ms    질문 벡터화 시간, chat_ms 답변 생성 시간(모델을 부르지 않았으면 0)
  cited       답에 붙여 돌려준 출처 수
  그 밖에 request_id, top_score, retrieved, model_ids_valid, detail, duration_ms
"""
import contextlib
import json
import logging
import math
import os
import struct
import time
import urllib.error
import urllib.request

import boto3

TABLE_NAME = os.environ["TABLE_NAME"]
ALLOW_ORIGIN = os.environ.get("ALLOW_ORIGIN", "*")
MODEL_URL = os.environ.get("MODEL_URL", "").rstrip("/")
EMBED_MODEL = os.environ.get("EMBED_MODEL", "bge-m3")
CHAT_MODEL = os.environ.get("CHAT_MODEL", "exaone3.5:2.4b")
TOP_K = int(os.environ.get("TOP_K", "7"))
MIN_SCORE = float(os.environ.get("MIN_SCORE", "0.5"))
MODEL_TIMEOUT = float(os.environ.get("MODEL_TIMEOUT", "25"))
EMBED_TIMEOUT = 10
MAX_QUESTION_LEN = 300

NO_EVIDENCE = "안내문으로는 확인할 수 없어요. 학과방 운영진에게 문의해 주세요."
MODEL_UNAVAILABLE = ("지금은 모델 서버가 꺼져 있거나 준비 중이에요. "
                     "비용 절감을 위해 시연 시간에만 운영합니다. 잠시 후 다시 시도해 주세요.")
MODEL_SLOW = "요청이 몰려 답변이 늦어지고 있어요. 잠시 후 다시 시도해 주세요."

SYSTEM_PROMPT = (
    "너는 학과방 물품 대여 안내 챗봇이다. 아래 '근거 문장'에 적힌 내용만 사용해 답한다. "
    "근거 문장에 없는 사실은 지어내지 않는다. "
    "답은 한국어 존댓말로 한두 문장으로 쓴다.\n"
    "규칙:\n"
    "1. 질문이 묻는 것(남은 수량, 벌금, 다른 물품 등)이 근거 문장에 직접 적혀 있지 않으면 "
    "answer를 \"확인 불가\"로, source_ids를 []로 한다.\n"
    "2. 우산과 충전기는 반납 규칙이 다르다. 섞지 말고 질문한 물품의 문장을 쓴다.\n"
    "3. 운영일은 월요일부터 금요일까지이며 공휴일은 아니다. 금요일의 다음 운영일은 월요일이다.\n"
    "4. 질문의 내용이 근거 문장과 다르면 \"아니요\"로 시작해 바로잡는다.\n"
    "반드시 다음 JSON 형식으로만 답한다: "
    "{\"answer\": \"답변\", \"source_ids\": [\"답에 실제로 쓴 근거 문장의 ID\"]}"
)

table = boto3.resource("dynamodb").Table(TABLE_NAME)
logger = logging.getLogger()
logger.setLevel(logging.INFO)


class ModelUnavailable(Exception):  # 연결 실패, 서버 꺼짐
    pass


class ModelTimeout(Exception):  # 연결은 됐지만 제한 시간 안에 답이 없음
    pass


@contextlib.contextmanager
def timed(log, key):
    """모델 호출에 걸린 시간(ms)을 log[key]에 남긴다. 호출이 실패해도 걸린 시간은 남는다."""
    t = time.time()
    try:
        yield
    finally:
        log[key] = round((time.time() - t) * 1000)


def budget(context, cap):
    """모델 호출 제한 시간(초) = min(cap, Lambda 남은 시간 - 3초). 남은 시간이 3초 이하면 호출하지 않고 시간 초과로 본다."""
    left = context.get_remaining_time_in_millis() / 1000 - 3 if context else cap  # context 없이 부르는 로컬 실행용
    if left <= 0:
        raise ModelTimeout("lambda time budget exhausted")
    return min(cap, left)


def _response(status_code, body):
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json; charset=utf-8",
            "Access-Control-Allow-Origin": ALLOW_ORIGIN,
            "Access-Control-Allow-Headers": "Content-Type",
            "Access-Control-Allow-Methods": "POST,OPTIONS",
        },
        "body": json.dumps(body, ensure_ascii=False),
    }


def _post(path, payload, timeout):
    if not MODEL_URL:
        raise ModelUnavailable("MODEL_URL is empty")
    req = urllib.request.Request(f"{MODEL_URL}{path}", data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        # ALB는 대상(모델 서버)이 없으면 502/503, 대상이 제때 답하지 않으면 504를 돌려준다.
        if e.code == 504:
            raise ModelTimeout("model server HTTP 504") from e
        if e.code in (502, 503):
            raise ModelUnavailable(f"model server HTTP {e.code}") from e
        raise
    except TimeoutError as e:  # 연결 뒤 응답 대기 시간 초과(socket.timeout과 같은 클래스)
        raise ModelTimeout(str(e)) from e
    except (urllib.error.URLError, ConnectionError) as e:  # 연결 거부, 이름 해석 실패, 연결 단계 시간 초과
        raise ModelUnavailable(str(e)) from e


def embed(text, timeout):
    return _post("/api/embed", {"model": EMBED_MODEL, "input": text, "keep_alive": -1}, timeout)["embeddings"][0]


def from_binary(blob):
    data = blob.value if hasattr(blob, "value") else bytes(blob)
    return struct.unpack(f"<{len(data) // 4}f", data)


def cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def load_chunks():
    items, kwargs = [], {"ProjectionExpression": "source_id, file_name, sentence_no, #t, embedding",
                         "ExpressionAttributeNames": {"#t": "text"}}
    while True:
        page = table.scan(**kwargs)
        items.extend(i for i in page["Items"] if "embedding" in i)
        if "LastEvaluatedKey" not in page:
            return items
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def retrieve(question, log, context):
    with timed(log, "embed_ms"):
        qvec = embed(question, budget(context, EMBED_TIMEOUT))
    scored = []
    for item in load_chunks():
        scored.append((cosine(qvec, from_binary(item["embedding"])), item))
    scored.sort(key=lambda x: x[0], reverse=True)
    top_score = scored[0][0] if scored else 0.0
    # 안내문이 7문장뿐이라, 최고 점수가 기준을 넘으면 낮은 문장도 버리지 않는다(거르면 정답 문장이 빠졌다).
    picked = scored[:TOP_K] if top_score >= MIN_SCORE else []
    return picked, top_score


def generate(question, picked, timeout):
    context_lines = "\n".join(f"[{i['source_id']}] {i['text']}" for _, i in picked)
    user = f"근거 문장:\n{context_lines}\n\n질문: {question}"
    res = _post("/api/chat", {
        "model": CHAT_MODEL,
        "messages": [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}],
        "format": "json",
        "stream": False,
        "keep_alive": -1,
        "options": {"temperature": 0, "num_predict": 200},
    }, timeout)
    content = res.get("message", {}).get("content", "")
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError:
        return None, []
    answer = str(parsed.get("answer", "")).strip()
    ids = parsed.get("source_ids") or []
    if isinstance(ids, str):
        ids = [ids]
    return answer, [str(x).strip().strip("[]") for x in ids]


def handler(event, context):
    started = time.time()
    log = {"request_id": getattr(context, "aws_request_id", None), "status": "answer",
           "embed_ms": 0, "chat_ms": 0, "cited": 0}
    try:
        try:
            payload = json.loads(event.get("body") or "{}")
        except json.JSONDecodeError:
            payload = {}
        question = str(payload.get("question", "")).strip()
        if not question:
            log["status"] = "bad_request"
            return _response(400, {"error": "question 값이 비어 있습니다."})
        if len(question) > MAX_QUESTION_LEN:
            log["status"] = "bad_request"
            return _response(400, {"error": f"질문은 {MAX_QUESTION_LEN}자 이내로 입력해 주세요."})

        picked, top_score = retrieve(question, log, context)
        log["top_score"] = round(top_score, 4)
        log["retrieved"] = len(picked)
        if not picked:
            log["status"] = "no_evidence"
            return _response(200, {"question": question, "answer": NO_EVIDENCE, "sources": [], "status": "no_evidence"})

        with timed(log, "chat_ms"):
            answer, ids = generate(question, picked, budget(context, MODEL_TIMEOUT))
        by_id = {i["source_id"]: i for _, i in picked}
        valid_ids = [x for x in dict.fromkeys(ids) if x in by_id]
        if not answer or "확인 불가" in answer or not valid_ids:
            log["status"] = "no_evidence"
            log["model_ids_valid"] = bool(valid_ids)
            return _response(200, {"question": question, "answer": NO_EVIDENCE, "sources": [], "status": "no_evidence"})

        log["cited"] = len(valid_ids)
        sources = [{
            "source_id": x,
            "file_name": by_id[x]["file_name"],
            "text": by_id[x]["text"],  # 모델이 쓴 문장이 아니라 DB에 저장된 원문
        } for x in valid_ids]
        return _response(200, {"question": question, "answer": answer, "sources": sources, "status": "answer"})
    except ModelTimeout as e:
        log["status"] = "model_timeout"
        log["detail"] = str(e)[:200]
        return _response(504, {"error": MODEL_SLOW, "status": "model_timeout"})
    except ModelUnavailable as e:
        log["status"] = "model_unavailable"
        log["detail"] = str(e)[:200]
        return _response(503, {"error": MODEL_UNAVAILABLE, "status": "model_unavailable"})
    except Exception:
        log["status"] = "error"
        logger.exception("request failed")
        return _response(500, {"error": "서버 오류가 발생했습니다."})
    finally:
        # 질문 원문은 기록하지 않는다(요청 ID, 처리 시간, 결과 상태, 검색 점수만).
        log["duration_ms"] = round((time.time() - started) * 1000)
        logger.info(json.dumps(log, ensure_ascii=False))
