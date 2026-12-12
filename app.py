# 미니 앱: Streamlit 화면 하나에 Solar 호출을 이은 앱입니다.
# 실행: uv run streamlit run app.py
# "바꿀 자리" 주석 세 곳을 내 주제에 맞게 바꿉니다.
import json
import os

import requests
import streamlit as st
from dotenv import load_dotenv

from solar import chat

# 바꿀 자리: SYSTEM_PROMPT 와 생성 파라미터
SYSTEM_PROMPT = """너는 공공임대주택 공고의 신청 조건을 사용자 프로필과 비교하는 도우미다.
공고 원문에 있는 내용만 근거로 판단한다. 원문에 없는 기준, 수치, 일정, 주소를 만들지 않는다.
각 공고의 조건별 근거는 원문 문장을 짧게 그대로 인용한다. 페이지 정보가 원문에 없으면 페이지를 지어내지 않는다.
소득 기준만으로 신청 가능성을 확정하지 않는다. 무주택 여부, 자산, 우선순위 등 필요한 정보가 프로필에 없거나
공고에서 확인되지 않으면 결과를 '추가 확인 필요'로 표시하고 빠진 정보를 적는다.
최종 자격을 확정하는 것처럼 말하지 않고, 사용자가 공식 공고 원문을 확인해야 한다고 안내한다.
응답은 설명이나 마크다운 없이 다음 JSON 형식만 반환한다.
{
  "recommendations": [
    {
      "title": "공고 제목",
      "status": "조건상 신청 가능성 있음 | 추가 확인 필요 | 입력 조건과 맞지 않음",
      "summary": "판단 요약",
      "checks": [
        {
          "criterion": "확인한 자격 조건",
          "user_value": "사용자가 입력한 값 또는 확인할 정보",
          "announcement_requirement": "공고의 기준",
          "evidence": "공고 원문의 근거 문장"
        }
      ],
      "missing_info": ["판단에 추가로 필요한 정보"],
      "source": "입력된 출처 이름 또는 URL"
    }
  ]
}
recommendations에는 입력된 공고별 결과를 하나씩 넣는다. 입력된 공고가 없으면 빈 배열을 반환한다.
"""
MODEL = "solar-mini-4-5"
TEMPERATURE = 0.3  # 낮을수록 같은 입력에 비슷한 답이 나옵니다
MAX_TOKENS = 3000

KEY_HELP = ".env 파일에 UPSTAGE_API_KEY=키 한 줄을 적고 저장합니다. 배포한 앱은 Streamlit Secrets 에 같은 이름으로 넣습니다."


# 바꿀 자리: 기능 함수 두 자리. 기능 1 은 예시입니다. 기능 2 는 같은 모양으로 이 아래에 만듭니다
def feature_1(profile, announcements):
    user_content = {
        "profile": profile,
        "announcements": announcements,
    }
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps(user_content, ensure_ascii=False)},
    ]
    result = chat(messages, model=MODEL, temperature=TEMPERATURE, max_tokens=MAX_TOKENS)
    content = result["choices"][0]["message"]["content"]
    if content.strip().startswith("```"):
        content = content.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    recommendations = json.loads(content)
    if not isinstance(recommendations, dict) or not isinstance(recommendations.get("recommendations"), list):
        raise ValueError("예상한 JSON 형식이 아닙니다")
    return recommendations["recommendations"]


def render_recommendations(recommendations):
    if not recommendations:
        st.info("공고에서 비교할 조건을 찾지 못했습니다. 공고 원문을 확인해 주세요.")
        return

    st.subheader("조건에 맞는 공고 검토 결과")
    st.caption("이 결과는 입력한 프로필과 공고문을 바탕으로 한 참고 정보입니다. 신청 전 공식 공고 원문과 본인의 세대·자산 조건을 확인해 주세요.")
    for recommendation in recommendations:
        title = recommendation.get("title") or "제목을 확인할 수 없는 공고"
        status = recommendation.get("status") or "추가 확인 필요"
        with st.container(border=True):
            st.markdown(f"### {title}")
            st.markdown(f"**신청 조건 검토: {status}**")
            summary = recommendation.get("summary")
            if summary:
                st.write(summary)

            for check in recommendation.get("checks", []):
                criterion = check.get("criterion") or "확인 항목"
                st.markdown(f"**{criterion}**")
                st.write(f"입력 정보: {check.get('user_value') or '확인 필요'}")
                st.write(f"공고 기준: {check.get('announcement_requirement') or '원문에서 확인 필요'}")
                evidence = check.get("evidence")
                if evidence:
                    st.caption(f"공고 근거: {evidence}")

            missing_info = recommendation.get("missing_info", [])
            if missing_info:
                st.write("추가 확인 정보: " + ", ".join(str(item) for item in missing_info))
            source = recommendation.get("source")
            if source:
                st.caption(f"출처: {source}")


def error_text(error):
    # 호출 실패를 상태 코드별 한글 안내로 바꿉니다
    if isinstance(error, requests.HTTPError):
        code = error.response.status_code
        if code == 401:
            return "키가 맞지 않습니다(401). .env 의 UPSTAGE_API_KEY 를 확인합니다. 배포한 앱은 Streamlit Secrets 를 확인합니다."
        if code == 403:
            return "이 키로는 호출할 수 없습니다(403). Upstage Console 에서 크레딧을 확인합니다."
        if code == 429:
            return "요청이 많아 잠시 막혔습니다(429). 잠시 뒤 다시 누릅니다."
        return f"Solar 가 답하지 못했습니다(상태 코드 {code}). 잠시 뒤 다시 누릅니다."
    return "Solar 에 연결하지 못했습니다. 인터넷 연결을 확인하고 다시 누릅니다."


def run_feature(feature, *inputs):
    # 키를 확인하고 기능 함수를 호출합니다. 실패하면 한글 안내를 보이고 None 을 돌려줍니다
    # inputs 에는 기능 함수에 넘길 입력이 차례로 들어갑니다(예: run_feature(feature_1, text))
    if not os.getenv("UPSTAGE_API_KEY"):
        st.warning("API 키가 없어 호출하지 않았습니다. " + KEY_HELP)
        return None
    try:
        with st.spinner("Solar 가 답을 쓰고 있습니다"):
            return feature(*inputs)
    except (KeyError, IndexError, ValueError):  # 답이 예상과 다른 모양일 때
        st.error("Solar 가 예상과 다른 응답을 돌려줬습니다. 잠시 뒤 다시 누릅니다.")
    except requests.RequestException as error:
        st.error(error_text(error))
    return None


load_dotenv(".env", override=True)  # 화면을 다시 그릴 때마다 .env 를 다시 읽습니다

# 바꿀 자리: 화면 글(탭 제목, 제목, 설명, 입력 칸 이름, 버튼 글자, 안내 문장)
st.set_page_config(page_title="살펴집 | 공공임대 공고 추천")
st.title("살펴집")
st.write("신청 조건과 공식 공고문을 비교해 확인할 공공임대주택 공고를 정리합니다.")
if not os.getenv("UPSTAGE_API_KEY"):
    st.warning("API 키가 없습니다. " + KEY_HELP)

st.subheader("신청 조건")
region = st.selectbox("거주 희망 지역", ["선택하세요", "서울", "경기"])
household_size = st.text_input("가구원 수", placeholder="예: 1")
age = st.text_input("나이", placeholder="예: 27")
income = st.text_input("연소득(만원)", placeholder="예: 2400")

st.subheader("비교할 공식 공고문")
st.caption("LH·SH·GH 등 공식 사이트에서 공고 내용을 복사해 넣어 주세요. 공고는 최대 3개까지 비교할 수 있습니다.")
announcements = []
for index in range(1, 4):
    with st.expander(f"공고 {index}", expanded=index == 1):
        title = st.text_input(f"공고 제목 {index}", key=f"announcement_title_{index}")
        source = st.text_input(f"공고 출처 또는 URL {index}", key=f"announcement_source_{index}")
        text = st.text_area(f"공고문 내용 {index}", key=f"announcement_text_{index}", height=180)
        if text.strip():
            announcements.append({"title": title.strip(), "source": source.strip(), "text": text.strip()})

if st.button("공고 추천하기", type="primary"):
    missing_fields = []
    if region == "선택하세요":
        missing_fields.append("거주 희망 지역")
    if not household_size.strip():
        missing_fields.append("가구원 수")
    if not age.strip():
        missing_fields.append("나이")
    if not income.strip():
        missing_fields.append("연소득")
    if not announcements:
        missing_fields.append("공고문 내용")
    for index, announcement in enumerate(announcements, start=1):
        if not announcement["title"]:
            missing_fields.append(f"공고 {index} 제목")
        if not announcement["source"]:
            missing_fields.append(f"공고 {index} 출처 또는 URL")

    if missing_fields:
        st.info("입력이 필요합니다: " + ", ".join(missing_fields) + ". 입력한 뒤 다시 눌러 주세요.")
    else:
        try:
            household_number = int(household_size)
            age_number = int(age)
            income_number = int(income)
            if household_number < 1 or age_number < 1 or income_number < 0:
                raise ValueError
        except ValueError:
            st.info("가구원 수와 나이는 1 이상의 정수, 연소득은 0 이상의 정수로 입력해 주세요.")
        else:
            profile = {
                "거주 희망 지역": region,
                "가구원 수": household_number,
                "나이": age_number,
                "연소득(만원)": income_number,
            }
            recommendations = run_feature(feature_1, profile, announcements)
            if recommendations is not None:
                render_recommendations(recommendations)
