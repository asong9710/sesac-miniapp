from unittest import TestCase

from notice_chunks import MAX_CHARS, chunk_pages


PAGES = [
    "- 1 - 테스트 행복주택 입주자 모집 공고문입니다. " + "안내 문장입니다. " * 20
    + "1. 공급대상 ■ 공급 위치 경기도 어느 시 " + "위치 설명입니다. " * 20,
    "- 2 - 2. 신청자격 및 입주자 선정방법 ■ 입주자 신청자격 • 무주택세대구성원일 것 "
    + "5. 실종선고 절차가 진행 중인 사람 6. 가출 또는 행방불명 " + "자격 설명입니다. " * 15
    + "2-1. 청년 계층 ■ 공급대상자 무주택자로서 ① (청년) 19세 이상 39세 이하 ② 혼인 중이 아닐 것",
    "- 3 - ③ 월평균소득이 100% 이하 ④ 총자산가액 25,100만원 이하 " + "소득 설명입니다. " * 15
    + "2-2. 신혼부부 계층 ■ 공급대상자 2-1. 청년 계층의 요건을 모두 갖추고 " + "신혼 설명입니다. " * 15
    + "자세한 내용은 [3. 신청서류]를 확인하세요. 3. 신청서류 ■ 공통 서류 " + "서류 설명입니다. " * 15,
]


class ChunkTests(TestCase):
    def setUp(self):
        self.chunks = chunk_pages(PAGES)

    def find(self, words):
        return next(c for c in self.chunks if words in c["text"])

    def test_section_spanning_pages_stays_together(self):
        # 청년 계층 요건이 2쪽에서 시작해 3쪽으로 이어져도 한 청크에 들어가고 두 쪽을 모두 가리킵니다.
        chunk = self.find("(청년) 19세 이상")
        self.assertIn("총자산가액 25,100만원", chunk["text"])
        self.assertEqual((chunk["page_start"], chunk["page_end"]), (2, 3))
        # PDF 글은 줄바꿈이 사라져 ■ 블록 제목 뒤에 본문 몇 단어가 붙을 수 있어, 제목 경로는 앞부분만 확인합니다.
        self.assertTrue(chunk["path"].startswith("2. 신청자격 및 입주자 선정방법 > 2-1. 청년 계층 > 공급대상자"))
        self.assertTrue(chunk["embed_text"].startswith(chunk["path"] + "\n"))

    def test_lists_and_references_are_not_headings(self):
        paths = {c["path"] for c in self.chunks}
        # 본문 번호 목록(5. 실종선고), 앞 절 참조(2-1. 청년 계층의 요건), 괄호 참조([3. 신청서류])는 제목이 아닙니다.
        self.assertFalse(any("실종선고" in p or "가출" in p for p in paths))
        self.assertEqual(self.find("2-1. 청년 계층의 요건")["path"], "2. 신청자격 및 입주자 선정방법 > 2-2. 신혼부부 계층 > 공급대상자")
        self.assertFalse(any(c["path"].endswith("요건을 모두") for c in self.chunks))
        self.assertTrue(self.find("공통 서류")["path"].startswith("3. 신청서류 > 공통 서류"))

    def test_page_numbers_removed_and_sizes_bounded(self):
        self.assertFalse(any(c["text"].startswith("- ") for c in self.chunks))
        self.assertTrue(all(len(c["text"]) <= MAX_CHARS + 60 for c in self.chunks))
        self.assertEqual([c["id"] for c in self.chunks], list(range(1, len(self.chunks) + 1)))

    def test_long_text_splits_at_items(self):
        chunks = chunk_pages(["■ 긴 블록 " + " ".join(f"• 항목 {i} " + "설명 " * 30 for i in range(20))])
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(c["text"].startswith("• ") for c in chunks[1:]))
        self.assertTrue(all(c["path"] == "긴 블록" for c in chunks))

    def test_empty_pages(self):
        self.assertEqual(chunk_pages([]), [])
        self.assertEqual(chunk_pages(["", None]), [])


from pathlib import Path

from notice_chunks import chunk_notice, chunk_pdf

SOURCES = Path(__file__).resolve().parent / "data" / "notice_sources"
SEOUL_2026 = SOURCES / "454afced0f15fac34941c411d98e1870eacb3e9bbbb18c5924b2843fe56955cd.pdf"
GYEONGGI_2025 = SOURCES / "96afb9156dc679dad9b5576b799a2949518fcfd6b59021bddb244fbd2952b1cd.pdf"


class PdfChunkTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seoul = chunk_pdf(SEOUL_2026.read_bytes(), "https://example.test/notice.pdf")

    def test_income_table_is_one_chunk_with_rows_and_location(self):
        # 소득·자산 기준표는 표 하나가 청크 하나로, 셀 배열·쪽·좌표·원문 링크를 함께 담습니다.
        chunk = next(c for c in self.seoul if c["kind"] == "table" and "(1인) 4,576,036원" in c["text"])
        self.assertTrue(chunk["path"].endswith("소득·자산 기준"))
        self.assertIn("2순위 | 본인과 부모의 월평균소득이", chunk["text"])
        self.assertEqual(chunk["page_start"], 3)
        self.assertTrue(chunk["tables"] and chunk["tables"][0]["rows"])
        self.assertEqual(chunk["sources"][0]["source_url"], "https://example.test/notice.pdf#page=3")
        self.assertEqual(len(chunk["sources"][0]["bbox"]), 4)
        self.assertTrue(chunk["embed_text"].startswith(chunk["path"] + "\n"))

    def test_chunks_are_numbered_and_not_tiny(self):
        self.assertEqual([c["id"] for c in self.seoul], list(range(1, len(self.seoul) + 1)))
        self.assertTrue(all(c["text"] for c in self.seoul))
        self.assertLess(sum(len(c["text"]) < 60 for c in self.seoul), 3)

    def test_landscape_pages_are_read_as_two_columns(self):
        chunks = chunk_pdf(GYEONGGI_2025.read_bytes())
        # 가로 A4(폭 약 842pt)의 왼쪽 단과 오른쪽 단에서 모두 요소를 뽑습니다.
        sides = {s["bbox"][0] >= 421 for c in chunks for s in c["sources"]}
        self.assertEqual(sides, {True, False})

    def test_falls_back_to_page_text(self):
        chunks = chunk_notice(b"not a pdf", ["1. 공급대상 ■ 공급 위치 " + "설명입니다. " * 30])
        self.assertEqual(chunks[0]["kind"], "text")
        self.assertTrue(chunks[0]["path"].startswith("1. 공급대상"))


from unittest import mock


def fragment(page, top, bottom, rows, edges=(50, 120, 300)):
    return dict(page_id=f"{page}:0", next_page_id=f"{page + 1}:0", pdf_page=page, page_top=0, page_bottom=840,
                bbox=[50, top, 540, bottom], rows=rows, cell_bboxes=[[[x, 0, x + 10, 0] for x in edges] for _ in rows])


def table(page, top, bottom, rows, footnotes=(), **shape):
    part = fragment(page, top, bottom, rows, **shape)
    source = dict(pdf_page=page, printed_page=page, bbox=part["bbox"], source_url="")
    return dict(kind="table", text="\n".join(" ".join(r) for r in rows), tables=[part], sources=[source],
                footnotes=[dict(text=t) for t in footnotes])


HEADER = ["가구원수", "일반", "맞벌이"]
FIRST = table(5, 600, 800, [HEADER, ["2인", "6,452,897원", "7,626,151원"], ["3인", "8,168,429원", "9,802,115원"],
                            ["4인", "8,802,202원", "10,562,642원"]])


class CrossPageTableTests(TestCase):
    def chunks(self, *elements):
        heading = dict(kind="paragraph", text="■ 소득 기준", tables=[], footnotes=[],
                       sources=[dict(pdf_page=5, printed_page=5, bbox=[50, 560, 540, 580], source_url="")])
        # 시험용 표는 짧아서, 작은 표를 문단으로 돌리는 기준(MIN_CHARS)을 낮춰 표로 남깁니다.
        with mock.patch("notice_chunks.layout_elements", return_value=[heading, *elements]), \
                mock.patch("notice_chunks.MIN_CHARS", 10):
            return [c for c in chunk_pdf(b"pdf") if c["kind"] == "table"]

    def test_rows_continuing_on_next_page_join_one_chunk(self):
        # 머리글 없이 다음 쪽 위에서 같은 열로 이어지는 행(5인·6인)은 앞 표에 붙습니다.
        rest = table(6, 50, 120, [["5인", "9,326,985원", "11,192,382원"], ["6인", "9,906,263원", "11,887,516원"]],
                     footnotes=["* 7인 이상은 6인 기준에 더함"])
        [chunk] = self.chunks(FIRST, rest)
        self.assertEqual((chunk["page_start"], chunk["page_end"]), (5, 6))
        self.assertEqual([t["pdf_page"] for t in chunk["tables"]], [5, 6])
        self.assertTrue(chunk["text"].endswith("6인 | 9,906,263원 | 11,887,516원\n* 7인 이상은 6인 기준에 더함"))

    def test_repeated_header_is_dropped(self):
        rest = table(6, 50, 120, [HEADER, ["5인", "9,326,985원", "11,192,382원"]])
        [chunk] = self.chunks(FIRST, rest)
        self.assertEqual(chunk["text"].count("가구원수 | 일반 | 맞벌이"), 1)

    def test_other_tables_stay_apart(self):
        five = [["5인", "9,326,985원", "11,192,382원"], ["6인", "9,906,263원", "11,887,516원"]] * 2
        # 열 경계가 다른 표, 다음 쪽 아래쪽에서 시작하는 표, 각주로 끝난 표 뒤의 표는 묶지 않습니다.
        self.assertEqual(len(self.chunks(FIRST, table(6, 50, 120, five, edges=(50, 200, 400)))), 2)
        self.assertEqual(len(self.chunks(FIRST, table(6, 400, 500, five))), 2)
        noted = dict(FIRST, footnotes=[dict(text="* 끝")])
        self.assertEqual(len(self.chunks(noted, table(6, 50, 120, five))), 2)


def chars(text, x, top, width=5):
    """x 에서 시작해 글자 폭 width 로 붙여 쓴 글자들(pdfplumber chars 모양)을 만듭니다."""
    return [dict(text=t, x0=x + i * width, x1=x + (i + 1) * width, top=top, bottom=top + 8) for i, t in enumerate(text)]


class RepairCellTests(TestCase):
    def table(self):
        # 머리글 행에만 바깥 세로선이 있어 첫 열과 마지막 열 셀이 아래 행에서 빠진 표 + 세로 병합된 '소득' 칸
        return dict(
            rows=[["구분", "항목", "1인", "7인"], [None, "소득", "100원", None], [None, None, "200원", None]],
            row_bboxes=[[0, 0, 200, 20], [0, 20, 200, 40], [0, 40, 200, 60]],
            cell_bboxes=[[[0, 0, 40, 20], [40, 0, 80, 20], [80, 0, 140, 20], [140, 0, 200, 20]],
                         [None, [40, 20, 80, 60], [80, 20, 140, 40], None],
                         [None, None, [80, 40, 140, 60], None]])

    def test_missing_border_cells_and_vertical_merge_are_filled(self):
        from notice_chunks import _repair_cells
        table = self.table()
        page = (chars("50%", 5, 26) + chars("100원", 85, 26) + chars("300원", 145, 26)
                + chars("70%", 5, 46) + chars("200원", 85, 46)
                # 옆 칸(1인)과 띄어쓰기 없이 붙어 쓰인 7인 금액: 글자 단위라 이 열 글자만 가져옵니다.
                + chars("400원", 141, 46))
        _repair_cells(table, page)
        self.assertEqual(table["rows"][1], ["50%", "소득", "100원", "300원"])
        self.assertEqual(table["rows"][2], ["70%", "소득", "200원", "400원"])

    def test_long_merged_text_is_not_repeated(self):
        from notice_chunks import MERGED_LABEL, _repair_cells
        table = self.table()
        table["rows"][1][1] = "가" * (MERGED_LABEL + 1)
        _repair_cells(table, [])
        self.assertIsNone(table["rows"][2][1])
        self.assertIsNone(table["rows"][1][0])  # 글자가 없는 빈 칸은 그대로 둡니다.


def para(text, size, page=1, kind="paragraph"):
    return dict(kind=kind, text=text, size=size, tables=[], footnotes=[],
                sources=[dict(pdf_page=page, printed_page=page, bbox=[50, 100, 540, 120], source_url="")])


class SectionSizeTests(TestCase):
    def chunks(self, elements):
        with mock.patch("notice_chunks.layout_elements", return_value=elements):
            return chunk_pdf(b"pdf")

    def test_small_numbered_list_is_not_a_section(self):
        body = "신청자는 아래 내용을 확인합니다. " * 5
        elements = [para("1 공급개요", 15), para(body, 10), para("2 입주자격", 15), para(body, 10),
                    para("3 서류제출 안내", 15, page=2),
                    # 서식 속 번호 목록: 번호는 이어지지만 본문보다 작은 글씨라 절 제목이 아닙니다.
                    para("1. 건물등기부등본 : 등기접수일", 10, page=3), para("2. 건축물대장등본 : 처리일", 10, page=3),
                    para("3. 그밖에 주택 소유 여부를 증명할 수 있는 서류 : " + body, 10, page=3)]
        paths = {c["path"] for c in self.chunks(elements)}
        self.assertTrue(any(p.startswith("3. 서류제출 안내") for p in paths))
        self.assertFalse(any("건물등기부등본" in p or "그밖에" in p for p in paths))
        last = self.chunks(elements)[-1]
        self.assertIn("그밖에 주택 소유", last["text"])
        self.assertTrue(last["path"].startswith("3. 서류제출 안내"))

    def test_without_font_size_numbers_alone_decide(self):
        body = "신청자는 아래 내용을 확인합니다. " * 5
        elements = [para("1. 공급개요", None), para(body, None), para("2. 입주자격", None), para(body, None)]
        self.assertEqual([c["path"] for c in self.chunks(elements)], ["1. 공급개요", "2. 입주자격"])

    def test_form_title_becomes_heading(self):
        body = "신청자는 아래 내용을 확인합니다. " * 5
        elements = [para("1. 공급개요", 12), para(body, 10), para("2. 입주자격", 12), para(body, 10),
                    para("3. 문의처", 12), para(body, 10),
                    para("공공임대주택 청약을 위한 개인정보 수집･이용 및 제3자 제공 동의서\n1. [필수] 동의하는 사람의 성명 " + body, 8)]
        last = self.chunks(elements)[-1]
        self.assertEqual(last["path"], "3. 문의처 > [서식] 공공임대주택 청약을 위한 개인정보 수집･이용 및 제3자 제공 동의서")
