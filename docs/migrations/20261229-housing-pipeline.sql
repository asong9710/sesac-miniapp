-- 공고 원문·분석·검토 저장용 추가 테이블. 기존 테이블을 변경하지 않습니다.

CREATE TABLE IF NOT EXISTS housing_versions (provider TEXT, source_id TEXT, version TEXT, payload TEXT NOT NULL, PRIMARY KEY(provider,source_id,version));
CREATE TABLE IF NOT EXISTS housing_current (provider TEXT, source_id TEXT, version TEXT NOT NULL, evidence_version TEXT, published TEXT, status TEXT NOT NULL, PRIMARY KEY(provider,source_id));
CREATE TABLE IF NOT EXISTS housing_records (kind TEXT, id TEXT, payload TEXT NOT NULL, PRIMARY KEY(kind,id));
CREATE TABLE IF NOT EXISTS housing_revisions (identity TEXT PRIMARY KEY, count INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS housing_jobs (id TEXT PRIMARY KEY, payload TEXT NOT NULL, state TEXT NOT NULL, lease_until DOUBLE PRECISION NOT NULL, error TEXT);
