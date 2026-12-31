"""가산 자녀 수의 정의가 기준일 이후 자녀만으로 축소되지 않도록 한다."""
from rental_birth_contract import validate_birth_question_scopes


def fixture():
    docs=[{'sha256':'sha','pages':[{'pdf_page':1,'text':'2023.3.28. 이후 출생한 자녀가 있는 경우 기준일 이전 기존 미성년 자녀도 포함합니다. 같은 세대별 주민등록표에 등재된 자녀에 적용합니다.'}]}]
    c={'questions':[{'id':'birth','kind':'number','label':'2023.3.28 이후 출생한 자녀 수','reason':'기준일 이후 출생자녀 수입니다.'}],
       'calculations':[{'op':'lookup','question':'birth','unit':'원'}]}
    return c,docs


def test_literal_after_cutoff_count_does_not_replace_qualified_children():
    c,d=fixture()
    assert validate_birth_question_scopes(c,d)


def test_scope_definition_in_label_and_help_preserves_older_children_and_household():
    c,d=fixture();c['questions'][0].update(label='공고상 출산자녀 가산 적용 인원',reason='기준일 이후 출생 자녀가 있으면 기준일 이전 기존 미성년 자녀도 합산합니다. 같은 세대별 주민등록표 등재 기준입니다.')
    assert not validate_birth_question_scopes(c,d)


def test_no_unrelated_birth_scope_is_added_without_source():
    c,d=fixture();d[0]['pages'][0]['text']='일반 신청서 제출 안내'
    assert not validate_birth_question_scopes(c,d)
