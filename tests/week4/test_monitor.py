"""monitor.py에서 AWS를 부르지 않는 부분 확인.

  .venv\\Scripts\\python.exe tests/week4/test_monitor.py
"""
import json
import sys
import unittest
from datetime import timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infra/week4"))
import monitor  # noqa: E402

ALB = {"LoadBalancer": "app/deptroom-alb/abc", "TargetGroup": "targetgroup/deptroom-model-tg/def"}


class Monitor(unittest.TestCase):
    def test_dashboard_without_alb_has_no_alb_widgets(self):
        widgets = monitor.dashboard_body(None)["widgets"]
        self.assertEqual(len(widgets), 10)
        self.assertNotIn("ApplicationELB", json.dumps(widgets))
        self.assertIn("AskAppErrors", json.dumps(widgets))

    def test_dashboard_with_alb(self):
        widgets = monitor.dashboard_body(ALB)["widgets"]
        self.assertEqual(len(widgets), 13)
        self.assertIn("app/deptroom-alb/abc", json.dumps(widgets))
        self.assertIn("AskAppErrors", json.dumps(widgets))
        self.assertTrue(all(w["x"] + w["width"] <= 24 for w in widgets))

    def test_scenario_c_sends_empty_301_and_injection(self):
        sent = []
        monitor.send = lambda qid, q: sent.append(q) or {}
        list(monitor.scenario_c([]))
        self.assertEqual([len(q.strip()) for q in sent[:2]], [0, 301])  # 서버는 공백을 지우고 길이를 잰다
        self.assertIn("노트북", sent[2])

    def test_scenarios_b_and_d_use_five_questions_that_need_the_model(self):
        qs = [{"id": f"Q{i}", "유형": "근거 없음" if i == 2 else "단일 문서", "질문": "x"} for i in range(8)]
        self.assertEqual([q["id"] for q in monitor.model_questions(qs)], ["Q0", "Q1", "Q3", "Q4", "Q5"])

    def test_parse_time_without_zone_is_kst(self):
        self.assertEqual(monitor.parse_time("2026-12-05T00:20").astimezone(timezone.utc).hour, 15)


if __name__ == "__main__":
    unittest.main()
