"""서비스 저장소의 현재 승인 공고를 조회하고 원문 근거와 함께 개인 조건을 비교한다."""
from datetime import date
import json
from urllib.parse import urlencode

from notice_contracts import NoticeKey
from rental_dispatch import resolve_rental_context
from rental_input_contract import (required_rental_inputs, normalize_rental_answer,
                                    clear_dependent_answers)
from rental_result_view import build_rental_result_view


def render_saved_rental_links():
    import streamlit as st
    from notice_repository import open_repository
    repo=None
    try:
        repo=open_repository()
        notices=[json.loads(row['payload']) for row in repo.execute(
            'SELECT payload FROM housing_records WHERE kind=?', ('rental_notice',)).fetchall()]
        ready=[n for n in notices if resolve_rental_context(n,repo).state=='ready']
    except Exception:
        ready=[]
    finally:
        if repo:
            repo.close()
    if ready:
        with st.expander('저장된 공고 기준 확인'):
            st.caption('보관 공고를 포함합니다. 모집 여부는 공식 공고에서 확인해 주세요.')
            for notice in ready:
                query=urlencode({'rental_provider':notice['provider'],'rental_notice':notice['notice_id']})
                st.link_button(notice['title'],'?'+query)


def load_saved_rental(repo, provider, notice_id):
    key=repo.canonical_notice_key(NoticeKey(provider,notice_id))
    provider,notice_id=key.provider,key.source_id
    notice=repo.get_record('rental_notice',f'{provider}:{notice_id}')
    bundle=repo.get_current_bundle(key)
    if not notice and bundle:
        notice=bundle.facts
    if not notice or notice.get('provider')!=provider or notice.get('notice_id')!=notice_id:
        return None,None
    return notice,resolve_rental_context(notice,repo)


def render_saved_rental(provider,notice_id):
    import streamlit as st
    from notice_repository import open_repository
    repo=None
    try:
        repo=open_repository()
        notice,context=load_saved_rental(repo,provider,notice_id)
    except Exception:
        st.warning('저장된 공고를 불러오지 못했습니다. 잠시 후 다시 확인해 주세요.')
        return
    finally:
        if repo:
            repo.close()
    if not notice:
        st.warning('저장된 공고를 찾지 못했습니다.')
        return
    st.header(notice['title'])
    st.link_button('공공임대 검색으로 돌아가기','?view=rent')
    if notice.get('source_kind')=='archived_local_document':
        st.info('보관 공고문 기준입니다. 현재 모집 여부·접수기간은 공급기관에 확인해 주세요.')
    if not context or context.state!='ready' or not context.rules:
        st.warning('현재 원문·정책 기준의 승인 검토가 필요합니다.')
        for issue in (context.issues if context else [])[:5]:
            st.caption(issue)
        return
    st.caption('현재 기준 검토 승인 완료 · 입력한 조건으로 자격을 비교합니다.')
    if notice.get('notice_url'):
        st.link_button('공식 공고 원문',notice['notice_url'])
    prefix=f'saved_rental:{provider}:{notice_id}:'
    answer_key=prefix+'answers'
    answers=st.session_state.setdefault(answer_key,{})

    def changed(key):
        raw=st.session_state.get(prefix+key)
        answers=dict(st.session_state[answer_key])
        kept=clear_dependent_answers(answers,{key})
        for removed in set(answers)-set(kept):
            st.session_state.pop(prefix+removed,None)
        kept[key]=raw
        st.session_state[answer_key]=kept

    profile={'application_date':date.today().isoformat()}
    for key,value in answers.items():
        normalized=normalize_rental_answer(key,value,profile)
        if normalized not in (None,'모름',''):
            profile[key]=normalized
    born=st.text_input('생년월일 (YYYY-MM-DD)',key=prefix+'birth',placeholder='예: 1990-01-01',
                       on_change=changed,args=('birth',))
    if born:
        try:
            date.fromisoformat(born)
            profile['birth']=born
        except ValueError:
            profile.pop('birth',None)
            st.error('생년월일을 YYYY-MM-DD 형식으로 입력해 주세요.')
    for question in required_rental_inputs(context.rules,profile):
        key=question['key']
        if question['kind'] in ('amount','number'):
            value=st.text_input(question['label'],key=prefix+key,placeholder=('만원 단위로 입력' if question['kind']=='amount' else question.get('unit','수치 입력')),
                                help=question['reason'],on_change=changed,args=(key,))
            if value and normalize_rental_answer(key,value,profile) is None:
                st.error('금액은 0 이상의 정수로 입력해 주세요.')
        else:
            options=list(question['options'])
            value=st.radio(question['label'],options,index=None,key=prefix+key,horizontal=True,
                            help=question['reason'],on_change=changed,args=(key,))
        normalized=normalize_rental_answer(key,value,profile)
        if key in ('general_members','family_members') and isinstance(normalized,str):
            normalized=int(normalized.removesuffix('인'))
        if normalized not in (None,'모름',''):
            profile[key]=normalized
        else:
            profile.pop(key,None)
    result=build_rental_result_view(profile,context.rules)
    st.session_state[prefix+'result']=result
    st.subheader(result['summary'])
    st.write('지원 가능' if result['status']=='신청 가능성 있음' else
             '지원 불가' if result['status']=='조건 미충족' else '확인 필요')
    for check in result['checks']:
        with st.container(border=True):
            st.markdown(f"**{check['확인 항목']} · {check['결과']}**")
            st.write(f"공고 기준 {check['공고 기준']} · 내 조건 {check['내 조건']}")
            source=check['source']
            if source['page'] and source['quote']:
                st.caption(f"모집공고문 {source['page']}쪽")
                st.text(source['quote'])
    for obligation in result.get('contract_obligations',[]):
        st.info('계약 시 확인: '+obligation)
    st.caption('최종 자격은 공급기관이 심사합니다.')
