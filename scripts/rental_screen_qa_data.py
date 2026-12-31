"""과거 실제 Solar 승인 자료를 읽기 전용으로 대조하는 화면 QA 자료 로더."""
import json
import sqlite3
from hashlib import sha256
from pathlib import Path

from document_sources import parse_pdf
from notice_conditions import validate_rules
from notice_contracts import Evidence, NoticeKey, Rule, RuleSet, RuleSourceSnapshot
from rental_coverage import build_rental_coverage, RENTAL_POLICY_VERSION

ROOT = Path(__file__).resolve().parents[1]
CASES = {
    '일반 2순위': ('de631baf924f', '일반 2순위 기준 충족'),
    '신혼Ⅱ 2순위': ('a4c7c51976ed', '유자녀 신혼 2순위'),
    '맞벌이': ('a4c7c51976ed', '맞벌이 200% 기준 적용'),
    '자산 완화': ('de631baf924f', '1자녀 자산 완화'),
    '미입력': ('de631baf924f', '자녀 구분 미입력'),
}


def install_model_guard(log_path):
    """전용 QA 프로세스의 최초 렌더와 이후 fragment 콜백을 함께 계측·차단한다."""
    import solar
    import eligibility

    def no_model(*args, **kwargs):
        with Path(log_path).open('a') as log:
            log.write('호출 시도\n')
        raise AssertionError('화면 재비교 중 모델 호출 발생')

    solar.chat = no_model
    eligibility.chat = no_model
    return no_model


def install_repository_guard():
    """앱의 콜백이 저장소를 열 때마다 독립 메모리 DB를 제공한다."""
    import notice_repository
    notice_repository.open_repository = lambda: notice_repository.NoticeRepository(':memory:')


def qa_case(name):
    source_id, case_name = CASES[name]
    gold = json.loads((ROOT / 'data/goldens/rental_full_profiles.json').read_text())[source_id]
    case = next(item for item in gold['cases'] if item['name'] == case_name)
    return source_id, {**gold['base'], **case['changes']}


def load_source(folder, source_id):
    """포인터·검토·원문이 일치하는 과거 승인만 읽는다. 현재 정책 승격은 하지 않는다."""
    from notice_contracts import Attachment, NoticeBundle
    path = Path(folder).resolve() / (source_id + '.sqlite')
    with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) as db:
        db.row_factory = sqlite3.Row
        current = db.execute('SELECT * FROM housing_current WHERE provider=? AND source_id=?',
                             ('공공임대', source_id)).fetchone()
        if not current or current['status'] != 'published':
            raise ValueError('공개 승인된 QA 자료가 없습니다.')
        active = db.execute('SELECT * FROM housing_rule_active WHERE provider=? AND source_id=?',
                            ('공공임대', source_id)).fetchone()
        if not active or active['approval_id'] != current['published'] or active['version'] != current['version']:
            raise ValueError('승인 포인터 불일치')
        raw = db.execute('SELECT payload FROM housing_rule_snapshots WHERE provider=? AND source_id=? AND version=? AND snapshot_id=?',
                         ('공공임대', source_id, active['version'], active['snapshot_id'])).fetchone()
        if not raw:
            raise ValueError('승인 규칙 누락')
        value = json.loads(raw['payload'])
        review = db.execute('SELECT payload FROM housing_records WHERE kind=? AND id=?',
                            ('review', active['approval_id'])).fetchone()
        decision = json.loads(review['payload']) if review else {}
        bundle_row = db.execute('SELECT payload FROM housing_versions WHERE provider=? AND source_id=? AND version=?',
                                ('공공임대', source_id, current['version'])).fetchone()
    if (decision.get('approved') is not True or decision.get('issues')
            or decision.get('analysis_id') != active['approval_id']
            or decision.get('key') != {'provider':'공공임대', 'source_id':source_id}
            or decision.get('bundle_version') != current['version']
            or value.get('approval_id') != active['approval_id']
            or value.get('bundle_version') != current['version']
            or value.get('key') != {'provider':'공공임대', 'source_id':source_id}
            or value.get('approval_kind') != 'agent_review' or value.get('state') != 'ready'):
        raise ValueError('검토 승인 또는 원문 버전 불일치')
    raw_rules = value['rules']
    if (raw_rules['notice_key'] != value['key'] or raw_rules['version'] != value['bundle_version']
            or decision.get('evidence_version') != value['evidence_version']
            or decision.get('policy_version') != value['evaluator_version']):
        raise ValueError('승인 규칙 식별자 또는 정책 불일치')
    if value['evaluator_version'] != RENTAL_POLICY_VERSION:
        raise ValueError('과거 정책 승인 자료입니다. 현재 정책 재승인 필요')
    rules = RuleSet(NoticeKey(**raw_rules['notice_key']), raw_rules['version'],
                    [Rule(**item) for item in raw_rules['rules']],
                    {key: Evidence(**item) for key, item in raw_rules['evidence'].items()})
    value['key'] = NoticeKey(**value['key'])
    value['rules'] = rules
    snapshot = RuleSourceSnapshot(**value)
    bundle_value = json.loads(bundle_row['payload'])
    bundle_value['key'] = NoticeKey(**bundle_value['key'])
    bundle_value['attachments'] = [Attachment(**item) for item in bundle_value['attachments']]
    bundle = NoticeBundle(**bundle_value)
    spec = next(item for item in json.loads((ROOT / 'data/goldens/rental_asset_scope_expansion.json').read_text())['documents']
                if item['pdf_sha256'].startswith(source_id))
    data = (ROOT / 'data/notice_sources' / (spec['pdf_sha256'] + '.pdf')).read_bytes()
    if sha256(data).hexdigest() != spec['pdf_sha256'] or not any(a.sha256 == spec['pdf_sha256'] for a in bundle.attachments):
        raise ValueError('원문 해시 불일치')
    document = parse_pdf(data, spec['pdf_sha256'])
    validation = validate_rules(rules, [document])
    coverage = build_rental_coverage(bundle, [document], rules)
    if not validation.passed or not coverage['publishable']:
        raise ValueError('현재 원문 검증 또는 커버리지 검사 실패')
    return snapshot, document['pages'], spec['title'], {
        'policy': snapshot.evaluator_version, 'rule_count': len(rules.rules),
        'source_verified': validation.passed, 'coverage': coverage,
        'pdf_sha256': spec['pdf_sha256'], 'approval_id': snapshot.approval_id,
    }
