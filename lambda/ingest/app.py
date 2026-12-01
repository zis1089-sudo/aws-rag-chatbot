"""문서 등록 Lambda (3주차).

S3 원본 버킷에 안내문이 올라오거나 지워지면 실행된다.
  올라옴: 줄 단위로 나눈 문장을 BGE-M3로 벡터화한 뒤, 그 파일의 기존 조각을 지우고 DynamoDB에 저장
         (벡터화에 실패하면 기존 조각은 그대로 남는다)
  지워짐: 그 파일의 조각만 지움

환경 변수
  TABLE_NAME   조각 테이블 (deptroom-chunks)
  MODEL_URL    모델 서버(내부 ALB) 주소, 예: http://internal-xxx.ap-northeast-2.elb.amazonaws.com
  EMBED_MODEL  임베딩 모델 (기본 bge-m3)
"""
import json
import logging
import os
import struct
import time
import urllib.parse
import urllib.request

import boto3
from boto3.dynamodb.conditions import Key

TABLE_NAME = os.environ["TABLE_NAME"]
MODEL_URL = os.environ.get("MODEL_URL", "").rstrip("/")
EMBED_MODEL = os.environ.get("EMBED_MODEL", "bge-m3")

s3 = boto3.client("s3")
table = boto3.resource("dynamodb").Table(TABLE_NAME)
logger = logging.getLogger()
logger.setLevel(logging.INFO)


def embed(texts):
    """Ollama /api/embed 로 여러 문장을 한 번에 벡터화한다."""
    body = json.dumps({"model": EMBED_MODEL, "input": texts, "keep_alive": -1}).encode("utf-8")
    req = urllib.request.Request(f"{MODEL_URL}/api/embed", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as res:
        return json.loads(res.read().decode("utf-8"))["embeddings"]


def to_binary(vector):
    """float32 배열을 바이트로 묶어 DynamoDB Binary로 저장한다(숫자 1024개 목록보다 작고 빠름)."""
    return struct.pack(f"<{len(vector)}f", *vector)


def delete_chunks(file_name):
    deleted = 0
    kwargs = {"KeyConditionExpression": Key("file_name").eq(file_name),
              "ProjectionExpression": "file_name, sentence_no"}
    with table.batch_writer() as batch:
        while True:
            page = table.query(**kwargs)
            for item in page["Items"]:
                batch.delete_item(Key={"file_name": item["file_name"], "sentence_no": item["sentence_no"]})
                deleted += 1
            if "LastEvaluatedKey" not in page:
                break
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    return deleted


def index_file(bucket, key):
    raw = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
    text = raw.decode("utf-8-sig")  # BOM이 있어도 첫 문장이 깨지지 않게
    sentences = [line.strip() for line in text.splitlines() if line.strip()]
    # 벡터화를 삭제보다 먼저 한다: 여기서 실패하면 예외가 올라가고 기존 조각이 남는다.
    vectors = embed(sentences) if sentences else []
    deleted = delete_chunks(key)
    with table.batch_writer() as batch:
        for no, (sentence, vector) in enumerate(zip(sentences, vectors), start=1):
            batch.put_item(Item={
                "file_name": key,
                "sentence_no": no,
                "source_id": f"{key}#{no}",
                "text": sentence,
                "embedding": to_binary(vector),
                "dim": len(vector),
            })
    return deleted, len(sentences)


def handler(event, context):
    started = time.time()
    results = []
    for record in event.get("Records", []):
        bucket = record["s3"]["bucket"]["name"]
        # S3 이벤트의 객체 키는 URL 인코딩돼 있다(한글 파일명은 %EB%8C%80... 형태).
        key = urllib.parse.unquote_plus(record["s3"]["object"]["key"])
        event_name = record.get("eventName", "")
        if not key.endswith(".txt"):
            results.append({"file": key, "status": "skipped"})
            continue
        if event_name.startswith("ObjectCreated"):
            deleted, saved = index_file(bucket, key)
            results.append({"file": key, "status": "indexed", "deleted": deleted, "saved": saved})
        else:
            results.append({"file": key, "status": "removed", "deleted": delete_chunks(key)})
    logger.info(json.dumps({
        "request_id": getattr(context, "aws_request_id", None),
        "duration_ms": round((time.time() - started) * 1000),
        "results": results,
    }, ensure_ascii=False))
    return {"results": results}
