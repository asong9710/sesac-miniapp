-- 활성 판정 출처는 승인 이력과 별도로 현재 공고 버전을 가리킨다.
CREATE TABLE IF NOT EXISTS housing_rule_snapshots (
    provider TEXT NOT NULL,
    source_id TEXT NOT NULL,
    version TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (provider, source_id, version, snapshot_id)
);
CREATE TABLE IF NOT EXISTS housing_rule_active (
    provider TEXT NOT NULL,
    source_id TEXT NOT NULL,
    version TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    approval_id TEXT NOT NULL,
    approval_kind TEXT NOT NULL,
    PRIMARY KEY (provider, source_id)
);
