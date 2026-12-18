"""실제 정답 공고의 표·각주·쪽 번호와 버전 격리 회귀 검사."""
from copy import deepcopy
from collections import Counter
import json
from pathlib import Path
import tempfile
from unittest import TestCase, mock

from notice_index import (DEFAULT_INDEX, SOURCES, build_index, extract_document,
                          load_index, normalize, search_index, continues_table)


class NoticeIndexTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.documents = {doc["key"]: doc for doc in load_index()["documents"]}

    def test_all_pages_and_distinct_spread_regions(self):
        self.assertEqual(len(self.documents["seoul"]["pages"]), 25)
        self.assertEqual(len(self.documents["gyeonggi"]["pages"]), 27)
        chunks = self.documents["gyeonggi"]["pages"]
        left, right = chunks[2:4]
        self.assertEqual((left["pdf_page"], right["pdf_page"]), (2, 2))
        self.assertEqual((left["printed_page"], right["printed_page"]), (3, 4))
        self.assertEqual(left["bbox"][2], right["bbox"][0])
        self.assertNotIn("7,626,973", left["text"])
        self.assertIn("7,626,973", right["text"])
        last = chunks[-1]
        self.assertEqual((last["pdf_page"], last["side"]), (14, "전체"))
        self.assertEqual(last["printed_page"], 27)
        self.assertIn("법인등록번호", normalize(last["text"]))
        self.assertEqual(len(self.documents["seoul_2026_4"]["pages"]), 26)
        self.assertEqual(len(self.documents["gyeonggi_2026_3_original"]["pages"]), 27)
        self.assertEqual(len(self.documents["gyeonggi_2026_3_corrected"]["pages"]), 27)

    def test_income_and_asset_gold_rows_and_footnotes(self):
        for key, car, page, printed in [("seoul", "3,803", 3, 3), ("gyeonggi", "4,563", 2, 4)]:
            with self.subTest(notice=key):
                result = search_index("2순위 소득 자산", key, limit=1)[0]
                chunk = result["chunk"]
                self.assertEqual(chunk["kind"], "table")
                self.assertEqual(len(chunk["tables"]), 1)
                self.assertNotIn("■ 입주순위", chunk["text"])
                self.assertEqual((chunk["pdf_page"], chunk["printed_page"]), (page, printed))
                table = next(table for table in chunk["tables"]
                             if table["rows"][0] == ["순위", "소득기준", "자산기준"])
                rows = {row[0]: row for row in table["rows"][1:]}
                second, third = rows["2순위"], rows["3순위"]
                for value in ("4,317,797", "6,024,703", "7,626,973"):
                    self.assertIn(value, second[1])
                self.assertIn("4,317,797", third[1])
                self.assertIn("33,700", second[2])
                self.assertIn("25,400", third[2])
                for row in (second, third):
                    self.assertIn(car, row[2])
                notes = normalize(table["following_text"])
                self.assertIn("1인가구는20%p", notes)
                self.assertIn("2인가구는10%p", notes)
                self.assertIn("부모의범위", notes)
                self.assertIn(f"#page={page}", chunk["source_url"])
                for note in chunk["footnotes"]:
                    self.assertEqual(note["pdf_page"], page)
                    self.assertEqual(len(note["bbox"]), 4)

    def test_table_continuation_and_same_version_context(self):
        result = search_index("자동차 보조금", "seoul", limit=1, context=0)[0]
        chunk = result["chunk"]
        self.assertEqual([ref["pdf_page"] for ref in chunk["sources"]], [14, 15, 16])
        self.assertEqual(result["context"], [])
        self.assertIn("보조금", chunk["tables"][-1]["text"])
        self.assertNotIn("소득자료 출처", chunk["text"])
        for table in chunk["tables"]:
            self.assertIn(result["sha256"], table["page_id"])
            self.assertIn(result["notice_id"], table["page_id"])
            self.assertEqual(len(table["rows"]), len(table["row_bboxes"]))
            self.assertEqual(len(table["rows"]), len(table["cell_bboxes"]))

    def test_all_continuation_groups_and_separate_summary_table(self):
        expected = {"seoul": [[9, 10, 11], [14, 15, 16], [16, 17, 18]],
                    "gyeonggi": [[11, 12, 13], [16, 17], [18, 19, 20]]}
        for key, groups in expected.items():
            merged = [c for c in self.documents[key]["chunks"] if len(c["sources"]) > 1]
            self.assertEqual([[s["printed_page"] for s in c["sources"]] for c in merged], groups)
        seoul = self.documents["seoul"]
        summary = next(c for c in seoul["chunks"] if c["kind"] == "table"
                       and c["pdf_page"] == 14 and len(c["sources"]) == 1)
        self.assertLess(summary["bbox"][3], 491)
        merged = next(c for c in seoul["chunks"] if c["pdf_page"] == 14 and len(c["sources"]) > 1)
        candidate = deepcopy(merged)
        candidate["tables"] = [merged["tables"][1]]
        pages = {p["id"]: p for p in seoul["pages"]}
        self.assertFalse(continues_table(summary, candidate, pages))
        previous = deepcopy(merged)
        previous["tables"] = [merged["tables"][0]]
        previous["footnotes"] = [{"text": "표 끝 각주"}]
        self.assertFalse(continues_table(previous, candidate, pages))

    def test_elements_preserve_page_characters_and_footnote_locations(self):
        for doc in self.documents.values():
            for page in doc["pages"]:
                parts = []
                for chunk in doc["chunks"]:
                    if chunk["kind"] == "table":
                        parts.extend(t["text"] for t in chunk["tables"] if t["page_id"] == page["id"])
                    elif chunk["page_id"] == page["id"]:
                        parts.append(chunk["text"])
                    parts.extend(n["text"] for n in chunk["footnotes"] if n["page_id"] == page["id"])
                missing = Counter(normalize(page["text"])) - Counter(normalize("".join(parts)))
                # 본문·표·각주의 글자는 모두 남고 독립된 쪽 번호만 검색 본문에서 빠집니다.
                self.assertFalse({char: count for char, count in missing.items() if not char.isdigit()},
                                 page["id"])

    def test_legacy_index_is_migrated_using_verified_original(self):
        doc = dict(self.documents["gyeonggi"])
        doc.pop("pages")
        doc["chunks"] = [{"text": "기존 쪽 단위 데이터"}]
        doc["local_pdf"] = str(DEFAULT_INDEX.parent / doc["local_pdf"])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "old.json"
            path.write_text(json.dumps(dict(schema_version=1, documents=[doc])), encoding="utf-8")
            migrated = load_index(path)
        self.assertEqual(migrated["schema_version"], 2)
        self.assertEqual(migrated["documents"][0]["chunks"], self.documents["gyeonggi"]["chunks"])

    def test_notice_filter_and_empty_query(self):
        self.assertEqual(search_index("4,563만원", "seoul"), [])
        self.assertEqual(search_index("3,803만원", "gyeonggi"), [])
        self.assertTrue(search_index("4,563만원", "2015122300019211"))
        self.assertEqual(search_index("   !!!"), [])
        self.assertEqual(search_index("존재하지않는검색어"), [])
        with self.assertRaises(ValueError):
            search_index("소득", "없는공고")

    def test_2026_new_and_revision_are_separate(self):
        expected = {"seoul_2026_4": 3, "gyeonggi_2026_3_original": 4,
                    "gyeonggi_2026_3_corrected": 4}
        for key, page in expected.items():
            with self.subTest(key=key):
                result = search_index("2순위 4,576,036원 34,500만원", key, limit=1)[0]
                self.assertEqual(result["chunk"]["kind"], "table")
                self.assertEqual(result["chunk"]["pdf_page"], page)
                self.assertEqual(result["notice_id"], self.documents[key]["notice_id"])
                self.assertEqual(result["sha256"], self.documents[key]["sha256"])
                self.assertTrue(any("가산 적용한 금액" in note["text"] for note in result["chunk"]["footnotes"]))
        old = self.documents["gyeonggi_2026_3_original"]
        new = self.documents["gyeonggi_2026_3_corrected"]
        self.assertEqual(old["superseded_by"], new["notice_id"])
        self.assertEqual(new["corrects"], old["notice_id"])
        self.assertNotEqual(old["sha256"], new["sha256"])
        self.assertNotEqual(old["pages"][0]["text"], new["pages"][0]["text"])
        def qualification_rows(document):
            return next(table["rows"] for chunk in document["chunks"] for table in chunk["tables"]
                        if table["rows"][0] == ["순위", "소득기준", "자산기준"])
        self.assertEqual(qualification_rows(old), qualification_rows(new))

    def test_raw_pdf_and_reextraction_match_saved_tables(self):
        source = SOURCES[1]
        document = self.documents[source["key"]]
        data = (DEFAULT_INDEX.parent / document["local_pdf"]).read_bytes()
        extracted = extract_document(data, source)
        self.assertEqual(extracted["chunks"], document["chunks"])
        changed = deepcopy(source)
        changed["sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            extract_document(data, changed)

    def test_failed_build_keeps_existing_index(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "index.json"
            output.write_text("기존 색인", encoding="utf-8")
            with mock.patch("notice_index._download_lh", return_value=("손상된 원문".encode(), "", "")):
                with self.assertRaises(ValueError):
                    build_index(output)
            self.assertEqual(output.read_text(encoding="utf-8"), "기존 색인")
