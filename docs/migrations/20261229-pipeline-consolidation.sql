-- 새 판정 출처를 원문 묶음 버전별로 보존한다. 기존 승인·원문 기록은 변경하지 않는다.
CREATE TABLE IF NOT EXISTS housing_rule_sources (
    provider TEXT NOT NULL,
    source_id TEXT NOT NULL,
    version TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (provider, source_id, version)
);
