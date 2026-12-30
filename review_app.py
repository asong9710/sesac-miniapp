"""검색된 공고의 자동 검증 결과를 로컬에서 살펴보는 화면입니다."""
import streamlit as st

from notice_registry import (DETAIL, PDF, candidate_review, recent_candidates,
                             retry_candidate)


st.set_page_config(page_title="공고 검증 기록", layout="wide")
st.title("검색된 공고 검증 기록")
st.caption("검색 결과에서 발견한 LH 청년매입임대 PDF 버전의 색인과 자동 검사 결과입니다.")

from subscription_view import render_operations
render_operations()

jobs = recent_candidates()
if not jobs:
    st.info("검색 결과에서 새 공고나 변경된 PDF가 발견되면 여기에 표시됩니다.")
    st.stop()

labels = [f"{job['title'] or job['pan_id']} · {job['version_status']} · {job['candidate_status']}"
          for job in jobs]
chosen = st.selectbox("공고 버전", range(len(jobs)), format_func=lambda index: labels[index])
job = jobs[chosen]
pan_id, file_id, digest = job["pan_id"], job["file_id"], job["pdf_sha256"]
st.write(f"공고 ID {pan_id} · PDF 파일 ID {file_id} · SHA-256 {digest}")
st.link_button("LH 공고 상세", f"{DETAIL}?aisTpCd=26&ccrCnntSysDsCd=03&panId={pan_id}&uppAisTpCd=13")
st.link_button("원문 PDF", f"{PDF}?fileid={file_id}")

if job["candidate_status"] == "error":
    st.error("자동 검증에 실패했습니다. 원문과 오류 내용을 확인하세요.")
    st.code(job["error"] or "검사 오류")
if job["version_status"] == "pending" and job["candidate_status"] != "preparing":
    columns = st.selectbox("PDF 배치", [1, 2], index=0 if job["columns"] == 1 else 1)
    if st.button("후보 색인 다시 생성"):
        try:
            retry_candidate(pan_id, file_id, digest, columns=columns)
            st.success("색인 작업을 다시 시작했습니다.")
            st.rerun()
        except (OSError, ValueError) as error:
            st.error(str(error))

if job["candidate_status"] in ("queued", "preparing"):
    st.info("PDF 색인과 기준표 검사가 진행 중입니다.")

try:
    report = candidate_review(pan_id, file_id, digest)
except (OSError, ValueError, KeyError, IndexError) as error:
    st.caption(f"검토할 수 있는 기준표 초안이 아직 없습니다. {error}")
    st.stop()

st.subheader("기준표와 금액 경계 검사")
st.dataframe([{
    "순위": row["rank"], "항목": row["kind"], "검증 인원": row["people"],
    "이전 상한(원)": row["old_ceiling_won"], "현재 상한(원)": row["ceiling_won"],
    "변경": row["change"], "PDF 쪽": row["pdf_page"], "인쇄 쪽": row["printed_page"],
} for row in report["rules"]], hide_index=True, width="stretch")
st.dataframe([{
    "기준": check["rule_id"], "상한": check["at"], "상한+1원": check["over"],
    "통과": check["passed"],
} for check in report["boundary_checks"]], hide_index=True, width="stretch")

for row in report["rules"]:
    label = f"{row['rank']}순위 {row['kind']}" + (f" ({row['people']}인)" if row["people"] else "")
    with st.expander(label):
        st.write(f"합산 대상: {row['subjects'] or '해당 없음'} · 원문 {row['row_label']} × {row['column_label']}")
        st.code(row["cell_text"])
        st.link_button(f"PDF {row['pdf_page']}쪽 원문", row["source_url"])
        for note in row["footnotes"]:
            st.write(f"각주 · PDF {note['pdf_page']}쪽 · 인쇄 {note['printed_page']}쪽: {note['text']}")

st.subheader("PDF 변경 쪽")
if report["previous_sha256"]:
    st.caption(f"이전 공고 {report['previous_pan_id']} · 이전 PDF {report['previous_sha256']}")
    if not report["pdf_changes"]:
        st.write("PDF 본문에서 바뀐 쪽이 없습니다.")
    for change in report["pdf_changes"]:
        with st.expander(f"PDF {change['pdf_page']}쪽 변경 내용"):
            st.code(change["diff"], language="diff")
else:
    st.write("비교할 이전 PDF가 없는 신규 공고입니다.")
