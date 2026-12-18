"""앱의 'Solar로 자격 근거 문장 찾기'에 넘길 근거를 두 방식으로 골라 견줍니다.

- 발췌(지금 앱): eligibility.excerpt — 정규식으로 '입주자격·소득기준·입주순위'가 처음 나오는 쪽부터 2100자씩 최대 4쪽.
- 검색: 그 공고 안에서 하이브리드+리랭킹(notice_rerank.reranked_search)으로 고정 검색어의 상위 청크.
  검색어는 내 입력값을 쓰지 않는 고정 문장입니다(버튼 안내 '내 입력값은 보내지 않습니다'를 지킴).

견주는 것
1. 자격 사실 포함: 자격 골든(1~4번)의 근거 사실이 넘길 글에 들어 있는가. 판사 모델 없이 글자로 확인합니다.
2. 공고별 인용: 두 근거를 eligibility.solar_quotes 와 같은 프롬프트로 Solar 에 넘겨, 원문 검증을 통과한 인용 수와
   그 가운데 자격 낱말(소득·자산·무주택·순위·세 이상 등)이 든 인용 수를 셉니다.
3. 넘기는 글자 수.

실행: uv run python evaluate_quote_source.py            (Solar 를 공고마다 두 번 부릅니다)
      uv run python evaluate_quote_source.py --no-solar (1·3번만)
결과: docs/quote-source-evaluation.md
"""
import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PDF_DIR = ROOT / "data" / "notice_sources"
REPORT = ROOT / "docs" / "quote-source-evaluation.md"
from quote_source import K, QUERY  # 앱과 같은 검색어·개수로 잽니다
# 자격 골든(번호: 공고 원문에 있어야 할 근거 사실). 답에만 나오는 말('판단할 수 없' 등)은 뺐습니다.
ELIGIBILITY_FACTS = {
    1: ["4,317,797", "100%", "20%p"],
    2: ["4,576,036", "100%"],
    3: ["배우자", "직계존속", "직계비속"],
    4: ["30세 미만", "수급자 증명서|수급자증명서", "분리"],
}
ELIGIBILITY_WORDS = re.compile(r"소득|자산|무주택|순위|만\s*\d+세|\d+세\s*(이상|이하|미만)|수급자|세대구성원|자격")
PHONE = re.compile(r"\d{2,4}[-)]\s*\d{3,4}-\d{4}")


def plain(text):
    return re.sub(r"[\s,~]", "", text or "")


def contains(text, fact):
    return any(plain(option) in plain(text) for option in fact.split("|"))


def search_source(pages_count, notice_id, store, search, query=QUERY, k=K):
    """검색 상위 청크를 쪽 번호별로 묶어 excerpt 와 같은 모양(dict[str 쪽, 글])으로 돌려줍니다."""
    source = {}
    for found in search(query, k=k, notice_id=notice_id, store=store):
        page = str(found.get("page_start") or 1)
        text = PHONE.sub("[생략]", found["text"])
        source[page] = f"{source[page]}\n{text}" if page in source else text
    return source


def fact_coverage(source, facts):
    text = "\n".join(source.values())
    found = [f for f in facts if contains(text, f)]
    return found, [f for f in facts if f not in found]


def quotes_for(source, prompt, chat):
    """eligibility.solar_quotes 와 같은 방식으로 인용을 받고 원문에 있는 것만 남깁니다."""
    if not source:
        return []
    result = chat([{"role": "system", "content": prompt},
                   {"role": "user", "content": json.dumps(source, ensure_ascii=False)}],
                  model="solar-mini-4-5", temperature=0, max_tokens=1000, response_format={"type": "json_object"})
    items = json.loads(result["choices"][0]["message"]["content"]).get("items", [])
    verified = []
    for item in items[:5]:
        page, quote = str(item.get("page")), str(item.get("quote", "")).strip()
        if 8 <= len(quote) <= 180 and quote in source.get(page, ""):
            verified.append(quote)
    return verified


def app_prompt():
    """app.py 를 실행하지 않고(화면 코드가 돌지 않게) SYSTEM_PROMPT 값만 읽습니다."""
    import ast
    tree = ast.parse((ROOT / "app.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "SYSTEM_PROMPT" for t in node.targets):
            return ast.literal_eval(node.value)
    raise SystemExit("app.py 에서 SYSTEM_PROMPT 를 찾지 못했습니다.")


def report(rows, golden_rows, solar):
    lines = ["# 자격 근거 문장 찾기: 정규식 발췌 vs 하이브리드+리랭킹 검색", "",
             f"저장된 공고 {len(rows)}개. 검색은 공고 안에서 고정 검색어 '{QUERY}' 의 상위 {K}개 청크. "
             "발췌는 앱의 eligibility.excerpt(정규식으로 찾은 쪽부터 2100자씩 최대 4쪽).", "",
             "## 1. 자격 골든의 근거 사실이 넘길 글에 들어 있는가", "",
             "| 골든 | 공고 | 근거 사실 | 발췌 | 검색 |", "|---:|---|---|---|---|"]
    for g in golden_rows:
        lines.append(f"| {g['number']} | {g['notice_id']} | {' · '.join(g['facts'])} | "
                     f"{len(g['excerpt_found'])}/{len(g['facts'])} {('빠짐 ' + ', '.join(g['excerpt_missing'])) if g['excerpt_missing'] else ''} | "
                     f"{len(g['search_found'])}/{len(g['facts'])} {('빠짐 ' + ', '.join(g['search_missing'])) if g['search_missing'] else ''} |")
    total = sum(len(g["facts"]) for g in golden_rows)
    lines += ["", f"합계: 발췌 {sum(len(g['excerpt_found']) for g in golden_rows)}/{total}, "
                  f"검색 {sum(len(g['search_found']) for g in golden_rows)}/{total}", "",
              "## 2. 공고별 넘기는 글과 인용", "",
              "| 공고 | 발췌 쪽 | 발췌 글자 | 검색 쪽 | 검색 글자 |" + (" 발췌 인용(자격) | 검색 인용(자격) |" if solar else ""),
              "|---|---|---:|---|---:|" + ("---:|---:|" if solar else "")]
    for r in rows:
        line = (f"| {r['notice_id']} | {', '.join(r['excerpt_pages']) or '없음'} | {r['excerpt_chars']} | "
                f"{', '.join(r['search_pages'])} | {r['search_chars']} |")
        if solar:
            line += (f" {len(r['excerpt_quotes'])} ({r['excerpt_eligible']}) | {len(r['search_quotes'])} ({r['search_eligible']}) |")
        lines.append(line)
    if solar:
        lines += ["", "괄호는 검증을 통과한 인용 가운데 자격 낱말(소득·자산·무주택·순위·나이·수급자·세대구성원·자격)이 든 수.", "",
                  "합계: 발췌 인용 {} (자격 {}), 검색 인용 {} (자격 {})".format(
                      sum(len(r["excerpt_quotes"]) for r in rows), sum(r["excerpt_eligible"] for r in rows),
                      sum(len(r["search_quotes"]) for r in rows), sum(r["search_eligible"] for r in rows)),
                  "", "## 3. 인용 원문", ""]
        for r in rows:
            lines.append(f"### {r['notice_id']}")
            for name in ("excerpt", "search"):
                lines.append(f"- {'발췌' if name == 'excerpt' else '검색'}: " + (" / ".join(r[f"{name}_quotes"]) or "없음"))
            lines.append("")
    lines += ["재실행: `uv run python evaluate_quote_source.py`", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--no-solar", action="store_true", help="Solar 인용은 받지 않습니다")
    args = parser.parse_args()
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    SYSTEM_PROMPT = app_prompt()
    from eligibility import excerpt
    from housing import _normalize_pages, _notice_pages
    from notice_rerank import reranked_search
    from notice_store import open_store
    from solar import chat
    store = open_store()
    goldens = json.loads((ROOT / "data" / "goldens" / "notice_goldens.json").read_text(encoding="utf-8"))
    sources = {}
    rows = []
    for pdf in sorted(PDF_DIR.glob("*.pdf")):
        notice_id = pdf.stem[:12]
        pages = _normalize_pages(_notice_pages(pdf.read_bytes()))
        picked = dict(excerpt=excerpt(pages), search=search_source(len(pages), notice_id, store, reranked_search))
        sources[notice_id] = picked
        row = dict(notice_id=notice_id)
        for name, source in picked.items():
            row[f"{name}_pages"] = sorted(source, key=int)
            row[f"{name}_chars"] = sum(len(t) for t in source.values())
            if not args.no_solar:
                quotes = quotes_for(source, SYSTEM_PROMPT, chat)
                row[f"{name}_quotes"] = quotes
                row[f"{name}_eligible"] = sum(bool(ELIGIBILITY_WORDS.search(q)) for q in quotes)
        rows.append(row)
        print(notice_id, {k: v for k, v in row.items() if not k.endswith("quotes")}, flush=True)
    golden_rows = []
    for number, facts in ELIGIBILITY_FACTS.items():
        golden = goldens[number - 1]
        picked = sources.get(golden["notice_id"], {})
        row = dict(number=number, notice_id=golden["notice_id"], facts=facts)
        for name in ("excerpt", "search"):
            row[f"{name}_found"], row[f"{name}_missing"] = fact_coverage(picked.get(name, {}), facts)
        golden_rows.append(row)
        print(number, row, flush=True)
    REPORT.write_text(report(rows, golden_rows, not args.no_solar), encoding="utf-8")
    print(f"저장: {REPORT}")


if __name__ == "__main__":
    main()
