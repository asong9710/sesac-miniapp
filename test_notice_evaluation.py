"""실제 공고 정답표를 사용한 통합 평가의 통과·오염 탐지를 확인합니다."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
from unittest import TestCase, mock

from evaluate_notice_pipeline import evaluate, markdown
from notice_rules import DEFAULT_RULES


class NoticeEvaluationTests(TestCase):
    def test_real_pdf_pipeline_matches_gold(self):
        result = evaluate()
        self.assertEqual(result["sample_count"], 5)
        self.assertEqual(result["rule_count"], 40)
        self.assertEqual(result["case_count"], 290)
        self.assertEqual(result["passed"], result["case_count"])
        self.assertEqual(result["failed"], [])
        self.assertIn("290/290", markdown(result))

    def test_modified_saved_limit_is_reported(self):
        payload = deepcopy(json.loads(DEFAULT_RULES.read_text(encoding="utf-8")))
        payload["rules"][0]["ceiling_won"] += 1
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "notice_rules.json"
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            with mock.patch("evaluate_notice_pipeline.DEFAULT_RULES", path):
                result = evaluate()
        self.assertLess(result["passed"], result["case_count"])
        self.assertIn("저장 기준과 재추출 결과 일치", [case["name"] for case in result["failed"]])
