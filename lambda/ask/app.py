"""질문 처리 Lambda (2주차 테스트 버전).

API Gateway(POST /ask)로 질문을 받아, DynamoDB 조각 테이블에서 시험용 문장 하나를 읽어
고정 답변과 함께 돌려준다. API Gateway -> Lambda -> DynamoDB 연결과 IAM 권한을 확인하는 용도다.
3주차에 BGE-M3 검색과 EXAONE 답변 생성으로 바꾼다.

환경 변수
  TABLE_NAME    조각 테이블 이름 (예: deptroom-chunks)
  ALLOW_ORIGIN  CORS 허용 주소 (웹 버킷 주소)
"""
import json
import logging
import os
import time

import boto3

TABLE_NAME = os.environ["TABLE_NAME"]
ALLOW_ORIGIN = os.environ.get("ALLOW_ORIGIN", "*")

# 시험용으로 읽어 올 문장 (3단계에서 테이블에 넣어 둔 항목)
TEST_KEY = {"file_name": "대여품목.txt", "sentence_no": 1}

table = boto3.resource("dynamodb").Table(TABLE_NAME)
logger = logging.getLogger()
logger.setLevel(logging.INFO)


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


def handler(event, context):
    started = time.time()
    status = "answer"
    try:
        try:
            payload = json.loads(event.get("body") or "{}")
        except json.JSONDecodeError:
            payload = {}
        question = str(payload.get("question", "")).strip()
        if not question:
            status = "bad_request"
            return _response(400, {"error": "question 값이 비어 있습니다."})

        item = table.get_item(Key=TEST_KEY).get("Item")
        if not item:
            status = "no_evidence"
            return _response(200, {
                "question": question,
                "answer": "안내문으로는 확인할 수 없어요. 학과방 운영진에게 문의해 주세요.",
                "sources": [],
            })

        file_name = item["file_name"]
        sentence_no = int(item["sentence_no"])  # DynamoDB 숫자는 Decimal로 온다
        return _response(200, {
            "question": question,
            "answer": "테스트 응답입니다. API Gateway, Lambda, DynamoDB 연결이 정상입니다.",
            "sources": [{
                "source_id": f"{file_name}#{sentence_no}",
                "file_name": file_name,
                "text": item["text"],
            }],
        })
    except Exception:
        status = "error"
        logger.exception("request failed")
        return _response(500, {"error": "서버 오류가 발생했습니다."})
    finally:
        # 기획서대로 요청 ID, 처리 시간, 결과 상태만 남기고 질문 내용은 기록하지 않는다.
        logger.info(json.dumps({
            "request_id": getattr(context, "aws_request_id", None),
            "duration_ms": round((time.time() - started) * 1000),
            "status": status,
        }))
