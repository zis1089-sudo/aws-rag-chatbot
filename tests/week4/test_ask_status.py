"""질문 처리 Lambda의 상태 구분과 로그 필드 확인 (AWS와 모델 서버 없이 PC에서 실행).

  .venv\\Scripts\\python.exe tests/week4/test_ask_status.py
"""
import importlib.util
import json
import os
import socket
import struct
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.update(TABLE_NAME="test", AWS_DEFAULT_REGION="ap-northeast-2")
spec = importlib.util.spec_from_file_location("ask_app", Path(__file__).resolve().parents[2] / "lambda/ask/app.py")
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)

Q = "우산 언제까지 반납해요?"
CHAT_OK = {"message": {"content": json.dumps({"answer": "다음 운영일 오후 5시까지예요.",
                                              "source_ids": ["반납안내.txt#1"]}, ensure_ascii=False)}}
mode = {"v": "ok"}  # 가짜 모델 서버의 동작: ok / slow / 502 / 503 / 504
hits = []  # 가짜 모델 서버가 받은 요청 경로


class FakeContext:
    aws_request_id = "test"

    def __init__(self, *ms):  # 남은 시간(ms)을 호출마다 하나씩 돌려주고, 마지막 값은 계속 돌려준다
        self.ms = list(ms) or [28000]

    def get_remaining_time_in_millis(self):
        return self.ms.pop(0) if len(self.ms) > 1 else self.ms[0]


class FakeModel(BaseHTTPRequestHandler):
    def do_POST(self):
        hits.append(self.path)
        self.rfile.read(int(self.headers["Content-Length"]))
        if mode["v"] == "slow":
            time.sleep(0.8)
        code = int(mode["v"]) if mode["v"].isdigit() else 200
        body = json.dumps(CHAT_OK if code == 200 else {}).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:  # 클라이언트가 시간 초과로 먼저 끊은 경우
            pass

    def log_message(self, *args):
        pass


def closed_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class AskStatus(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeModel)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        chunk = {"source_id": "반납안내.txt#1", "file_name": "반납안내.txt", "text": "우산은 다음 운영일 오후 5시까지 반납한다.",
                 "embedding": struct.pack("<2f", 1.0, 0.0)}
        app.load_chunks = lambda: [chunk]
        app.embed = lambda text, timeout: (time.sleep(0.01), [1.0, 0.0])[1]  # 유사도 1.0, 10ms
        app.MODEL_URL, app.MODEL_TIMEOUT, app.MIN_SCORE = self.url, 0.3, 0.5
        mode["v"] = "ok"
        hits.clear()

    def call(self, question, context=None):
        with self.assertLogs(level="INFO") as cm:
            res = app.handler({"body": json.dumps({"question": question})}, context or FakeContext())
        if question:
            self.assertNotIn(question, "\n".join(cm.output))  # 질문 원문은 로그에 없어야 한다
        return res["statusCode"], json.loads(res["body"]), json.loads(cm.records[-1].getMessage())

    def test_answer(self):
        code, body, log = self.call(Q)
        self.assertEqual((code, log["status"], log["cited"]), (200, "answer", 1))
        self.assertGreaterEqual(log["embed_ms"], 10)
        self.assertGreater(log["chat_ms"], 0)

    def test_bad_request(self):
        for q in ("", "가" * 301):
            code, _, log = self.call(q)
            self.assertEqual((code, log["status"], log["embed_ms"], log["chat_ms"], log["cited"]), (400, "bad_request", 0, 0, 0))

    def test_no_evidence_skips_chat(self):
        app.MIN_SCORE = 2.0  # 코사인 유사도는 1을 넘지 않으므로 항상 근거 없음
        code, _, log = self.call(Q)
        self.assertEqual((code, log["status"], log["chat_ms"], log["cited"]), (200, "no_evidence", 0, 0))
        self.assertGreaterEqual(log["embed_ms"], 10)

    def test_chat_timeout(self):
        mode["v"] = "slow"
        code, body, log = self.call(Q)
        self.assertEqual((code, log["status"], body["error"]), (504, "model_timeout", app.MODEL_SLOW))
        self.assertGreaterEqual(log["chat_ms"], 250)  # 기다린 시간이 남는다(제한 0.3초)

    def test_embed_timeout_keeps_elapsed_time(self):
        def slow_fail(text, timeout):
            time.sleep(0.05)
            raise app.ModelTimeout("timed out")
        app.embed = slow_fail
        _, _, log = self.call(Q)
        self.assertEqual((log["status"], log["chat_ms"]), ("model_timeout", 0))
        self.assertGreaterEqual(log["embed_ms"], 50)

    def test_lambda_time_budget(self):
        """남은 시간이 3초 이하면 모델을 부르지 않고 model_timeout. 그보다 많아도 제한 시간은 '남은 시간 - 3초'로 줄어든다."""
        embed_timeouts = []
        app.embed = lambda text, timeout: (embed_timeouts.append(timeout), [1.0, 0.0])[1]
        app.MODEL_TIMEOUT = 22
        # 처음부터 3초 남음: 임베딩도 부르지 않는다
        code, _, log = self.call(Q, FakeContext(3000))
        self.assertEqual((code, log["status"], log["detail"], embed_timeouts), (504, "model_timeout", "lambda time budget exhausted", []))
        # 임베딩이 시간을 써서 3초만 남음: 임베딩은 기존 상한(10초)으로 불렀고, 답변 생성은 모델 서버에 요청하지 않는다
        code, _, log = self.call(Q, FakeContext(28000, 3000))
        self.assertEqual((code, log["status"], log["chat_ms"], embed_timeouts, hits), (504, "model_timeout", 0, [app.EMBED_TIMEOUT], []))
        # 3.3초 남음: 답변 생성은 MODEL_TIMEOUT(22초)이 아니라 0.3초만 기다린다
        mode["v"] = "slow"
        _, _, log = self.call(Q, FakeContext(3300))
        self.assertEqual(log["status"], "model_timeout")
        self.assertTrue(250 <= log["chat_ms"] < 700, log["chat_ms"])
        self.assertAlmostEqual(embed_timeouts[-1], 0.3)

    def test_alb_504_is_timeout_502_503_are_unavailable(self):
        for m, status in (("504", "model_timeout"), ("502", "model_unavailable"), ("503", "model_unavailable")):
            mode["v"] = m
            self.assertEqual(self.call(Q)[2]["status"], status, m)

    def test_unavailable(self):
        app.MODEL_URL = f"http://127.0.0.1:{closed_port()}"  # 연결 거부
        code, body, log = self.call(Q)
        self.assertEqual((code, log["status"], body["status"]), (503, "model_unavailable", "model_unavailable"))
        app.MODEL_URL = ""  # down 상태: MODEL_URL이 비어 있음
        self.assertEqual(self.call(Q)[2]["status"], "model_unavailable")

    def test_error(self):
        def boom():
            raise RuntimeError("scan failed")
        app.load_chunks = boom
        code, _, log = self.call(Q)
        self.assertEqual((code, log["status"]), (500, "error"))


if __name__ == "__main__":
    unittest.main()
