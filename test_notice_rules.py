"""2025·2026년 공고 정답표 40건과 원문 행·열 검증 실패 사례를 검사합니다."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
from unittest import TestCase

from notice_index import DEFAULT_INDEX, load_index
from notice_rules import build_rules, extract_notice_rules


ROOT = Path(__file__).resolve().parent


def gold_rows(filename):
    for line in (ROOT / "docs" / filename).read_text(encoding="utf-8").splitlines():
        if line.startswith(("| 서울-", "| 경기남부-")):
            yield [item.strip() for item in line.strip("|").split("|")]


class NoticeRulesTests(TestCase):
    def test_sixteen_rules_match_gold_rows_and_source_cells(self):
        index = load_index()
        documents = {doc["key"]: doc for doc in index["documents"]}
        rules = extract_notice_rules()["rules"]
        by_id = {rule["id"]: rule for rule in rules}
        self.assertEqual(len(rules), 40)
        self.assertEqual(len(by_id), 40)
        for row in gold_rows("lh-youth-income-ground-truth.md"):
            name, region, rank, subject, people, amount, page, _ = row
            key = "seoul" if region == "서울" else "gyeonggi"
            rule = by_id[f"{key}-{rank}-{people[0]}"]
            self.assertEqual(rule["kind"], "월평균소득")
            self.assertEqual(rule["subjects"], subject)
            self.assertEqual(rule["verified_people"], int(people[0]))
            self.assertEqual(rule["ceiling_won"], int(amount.replace(",", "")))
            self.assertEqual(rule["source"]["pdf_page"], int(page))
            self.assertEqual(rule["source"]["column_label"], "소득기준")
            self.assertTrue(any("가산 적용한 금액" in note["text"] for note in rule["footnotes"]))
        for row in gold_rows("lh-youth-asset-ground-truth.md"):
            _, region, rank, program, kind, _, amount, page, _ = row
            key = "seoul" if region == "서울" else "gyeonggi"
            rule = by_id[f"{key}-{rank}-{kind}"]
            self.assertEqual(rule["kind"], kind)
            self.assertIsNone(rule["verified_people"])
            self.assertIsNone(rule["subjects"])
            self.assertEqual(rule["ceiling_won"], int(amount.replace(",", "")))
            self.assertEqual(rule["source"]["pdf_page"], int(page))
            self.assertEqual(rule["source"]["column_label"], "자산기준")
            self.assertIn("국민임대주택" if rank == "2" else "행복주택", rule["source"]["cell_text"])
        by_notice_id = {doc["notice_id"]: doc for doc in documents.values()}
        for rule in rules:
            document = by_notice_id[rule["notice_id"]]
            source = rule["source"]
            chunk = next(item for item in document["chunks"] if item["id"] == source["chunk_id"])
            table = chunk["tables"][source["table_number"]]
            self.assertEqual(source["cell_text"], table["rows"][source["row_number"]][source["column_number"]])
            self.assertEqual(source["cell_bbox"], table["cell_bboxes"][source["row_number"]][source["column_number"]])
            self.assertEqual(source["row_label"], f"{rule['rank']}순위")
            self.assertEqual(rule["operator"], "<=")
            self.assertEqual(rule["pdf_sha256"], document["sha256"])

    def test_2026_new_original_and_corrected_gold_rows(self):
        rules = {rule["id"]: rule for rule in extract_notice_rules()["rules"]}
        for filename in ("lh-youth-2026-income-ground-truth.md", "lh-youth-2026-asset-ground-truth.md"):
            for line in (ROOT / "docs" / filename).read_text(encoding="utf-8").splitlines():
                if not line.startswith(("| seoul_2026_", "| gyeonggi_2026_")):
                    continue
                cells = [cell.strip() for cell in line.strip("|").split("|")]
                rule = rules[cells[0]]
                if "income" in filename:
                    _, _, rank, subjects, people, amount, page, _ = cells
                    self.assertEqual(rule["kind"], "월평균소득")
                    self.assertEqual(rule["subjects"], subjects)
                    self.assertEqual(rule["verified_people"], int(people[0]))
                else:
                    _, _, rank, _, kind, _, amount, page, _ = cells
                    self.assertEqual(rule["kind"], kind)
                self.assertEqual(rule["rank"], int(rank))
                self.assertEqual(rule["ceiling_won"], int(amount.replace(",", "")))
                self.assertEqual(rule["source"]["pdf_page"], int(page))
                self.assertEqual(rule["operator"], "<=")

    def test_wrong_unit_and_operator_abort_build(self):
        original = load_index()
        scenarios = (
            (1, lambda cell: cell.replace("6,024,703원", "6,024,703만원")),
            (1, lambda cell: cell.replace("100% 이하", "100% 초과")),
            (2, lambda cell: cell.replace("3,803만원 이하", "3,803만원 초과")),
        )
        for column, scenario in scenarios:
            with self.subTest(column=column, scenario=scenario):
                index = deepcopy(original)
                table = next(table for chunk in index["documents"][0]["chunks"]
                             for table in chunk["tables"]
                             if table["rows"][0] == ["순위", "소득기준", "자산기준"])
                table["rows"][2][column] = scenario(table["rows"][2][column])
                with tempfile.TemporaryDirectory() as folder:
                    path = Path(folder) / "index.json"
                    output = Path(folder) / "rules.json"
                    output.write_text("기존 검증 결과", encoding="utf-8")
                    path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        build_rules(output, path)
                    self.assertEqual(output.read_text(encoding="utf-8"), "기존 검증 결과")

    def test_wrong_row_or_column_aborts_build(self):
        for swap in ("row", "column"):
            with self.subTest(swap=swap):
                index = deepcopy(load_index())
                table = next(table for chunk in index["documents"][0]["chunks"]
                             for table in chunk["tables"]
                             if table["rows"][0] == ["순위", "소득기준", "자산기준"])
                rows = table["rows"]
                if swap == "row":
                    rows[2][1], rows[3][1] = rows[3][1], rows[2][1]
                else:
                    rows[2][1], rows[2][2] = rows[2][2], rows[2][1]
                with tempfile.TemporaryDirectory() as folder:
                    path = Path(folder) / "index.json"
                    path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        extract_notice_rules(path)
