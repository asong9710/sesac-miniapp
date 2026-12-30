-- 작업 임대의 현재 소유자를 만료/재획득 때 교체한다.
CREATE TABLE IF NOT EXISTS housing_job_owners (
    job_id TEXT PRIMARY KEY,
    owner_token TEXT NOT NULL
);
