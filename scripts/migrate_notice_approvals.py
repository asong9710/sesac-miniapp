"""기존 LH 검증 승인을 버전별 규칙 출처로 미리 보기/이관한다. 기본 동작은 dry-run이다."""
import argparse
import json
import sqlite3
from pathlib import Path

from notice_contracts import NoticeKey, RuleSourceSnapshot
from notice_repository import fingerprint


def migrate_legacy_approvals(registry_path, repo, *, apply=False):
    connection = sqlite3.connect(registry_path)
    connection.row_factory = sqlite3.Row
    try:
        rows = connection.execute("SELECT * FROM notice_versions WHERE status='approved'").fetchall()
    finally:
        connection.close()
    result = {'read': len(rows), 'mappable': 0, 'held': 0, 'already_migrated': 0, 'applied': 0,
              'held_reasons': {}}
    for row in rows:
        key = repo.canonical_notice_key(NoticeKey('LH', str(row['pan_id'])))
        bundle = repo.get_current_bundle(key)
        digest = row['pdf_sha256']
        reason = None
        if bundle is None:
            reason = '현재 공고 묶음 없음'
        elif digest != bundle.metadata.get('main_sha256'):
            reason = '현재 본문 해시 불일치'
        elif repo.read_bytes(digest) is None:
            reason = '원문 바이트 없음'
        if reason:
            result['held'] += 1
            result['held_reasons'][reason] = result['held_reasons'].get(reason, 0) + 1
            continue
        source = {'status': 'approved', 'pdf_sha256': digest, 'file_id': row['file_id'],
                  'notice_id': row['pan_id'], 'title': row['title'],
                  'verification_scope': '기존 LH 검증 이력',
                  'rules_json': json.loads(row['rules_json']) if row['rules_json'] else None}
        snapshot = RuleSourceSnapshot(key, bundle.version, 'legacy', 'ready', fingerprint(source),
                                      'legacy-registry-v1', legacy_source=source)
        migrated = any(item.get('engine') == 'legacy' and
                       item.get('bundle_version') == bundle.version and
                       item.get('evidence_version') == snapshot.evidence_version
                       for item in repo.rule_source_history(key))
        if migrated:
            result['already_migrated'] += 1
        else:
            result['mappable'] += 1
            if apply:
                repo.save_rule_source(snapshot)
                result['applied'] += 1
    return result


def main():
    parser = argparse.ArgumentParser(description='기존 LH 승인 이력 이관 미리보기')
    parser.add_argument('--registry', type=Path, default=Path('data/notice_registry.sqlite'))
    parser.add_argument('--apply', action='store_true', help='검토 후 승인 가능한 항목을 저장')
    args = parser.parse_args()
    from notice_repository import open_repository
    repo = open_repository()
    try:
        print(json.dumps(migrate_legacy_approvals(args.registry, repo, apply=args.apply), ensure_ascii=False))
    finally:
        repo.close()


if __name__ == '__main__':
    main()
