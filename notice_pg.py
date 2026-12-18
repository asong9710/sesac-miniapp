"""공고 청크를 Supabase(Postgres + pgvector)에 저장하고 찾습니다. 앱이 쓰는 저장소입니다.

Chroma(notice_store.open_store)와 같은 부분만 같은 모양으로 맞춰, notice_keyword.hybrid_search 와
quote_source 가 저장소 종류를 몰라도 되게 합니다.
- get(ids=, where=, limit=, include=) → dict(ids, documents, metadatas)
- add_documents(documents, ids=), delete(ids=), count(where=)
- similarity_search_with_score(query, k, filter) → [(Document, 코사인 거리)]
where·filter 는 Chroma 모양({"키": 값}, {"키": {"$ne"|"$lt"|"$gt": 값}}, {"$and": [...]})만 받습니다.

연결: .env 또는 Streamlit Secrets 의 SUPABASE_DB_URL (Session pooler 주소). 주소와 비밀번호는 코드에 적지 않습니다.
임베딩: notice_store.embeddings()(bekko, 384차원, 정규화)를 그대로 써서 Chroma 와 같은 벡터를 저장합니다.
"""
import json
import os
from contextlib import contextmanager

from langchain_core.documents import Document

TABLE = "notice_chunks"
DIMENSIONS = 384
SCHEMA = f"""
create extension if not exists vector;
create table if not exists {TABLE} (
    id text primary key,
    notice_id text not null,
    content text not null,
    metadata jsonb not null default '{{}}'::jsonb,
    embedding vector({DIMENSIONS}) not null,
    created_at timestamptz not null default now()
);
create index if not exists {TABLE}_notice_idx on {TABLE} (notice_id);
create index if not exists {TABLE}_app_notice_idx on {TABLE} ((metadata->>'app_notice_id'));
create table if not exists notice_sync (
    name text primary key,
    last_day date,
    running_since timestamptz,
    last_result jsonb
);
"""
OPERATORS = {"$ne": "<>", "$lt": "<", "$gt": ">", "$lte": "<=", "$gte": ">="}


def clean(value):
    """글·dict·list 안의 NUL(\x00) 글자를 지웁니다."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [clean(v) for v in value]
    return value


def database_url():
    return os.getenv("SUPABASE_DB_URL")


def where_sql(where):
    """Chroma 모양 조건 → (SQL 조건, 값 목록). 숫자 비교는 numeric 으로, 같음·다름은 글자로 견줍니다."""
    if not where:
        return "true", []
    if "$and" in where:
        parts = [where_sql(part) for part in where["$and"]]
        return " and ".join(f"({sql})" for sql, _ in parts), [v for _, values in parts for v in values]
    (key, value), = where.items()
    column = "notice_id" if key == "notice_id" else None
    if isinstance(value, dict):
        (op, operand), = value.items()
        if op not in OPERATORS:
            raise ValueError(f"지원하지 않는 조건: {op}")
        if isinstance(operand, (int, float)) and not isinstance(operand, bool) and op != "$ne":
            return f"(metadata->>%s)::numeric {OPERATORS[op]} %s", [key, operand]
        target = column or "metadata->>%s"
        return f"{target} {OPERATORS[op]} %s", ([] if column else [key]) + [str(operand)]
    if column:
        return "notice_id = %s", [str(value)]
    return "metadata->>%s = %s", [key, str(value)]


class PgStore:
    def __init__(self, url=None, embedding=None, connect=None):
        self.url = url or database_url()
        if embedding is None:
            from notice_store import embeddings
            embedding = embeddings()
        self.embedding = embedding
        self._connect = connect

    @contextmanager
    def connection(self):
        if self._connect is not None:
            with self._connect() as conn:
                yield conn
            return
        import psycopg
        from pgvector.psycopg import register_vector
        # Session pooler 는 준비된 문장(prepared statement)을 연결 사이에 나누지 않으므로 끕니다.
        with psycopg.connect(self.url, prepare_threshold=None, connect_timeout=10) as conn:
            register_vector(conn)
            yield conn

    def ensure_schema(self):
        with self.connection() as conn:
            conn.execute(SCHEMA)

    def count(self, where=None):
        sql, values = where_sql(where)
        with self.connection() as conn:
            return conn.execute(f"select count(*) from {TABLE} where {sql}", values).fetchone()[0]

    def get(self, ids=None, where=None, limit=None, include=("documents", "metadatas")):
        sql, values = where_sql(where)
        if ids is not None:
            if not ids:
                return dict(ids=[], documents=[], metadatas=[])
            sql, values = f"({sql}) and id = any(%s)", values + [list(ids)]
        query = f"select id, content, metadata from {TABLE} where {sql} order by notice_id, id"
        if limit:
            query, values = query + " limit %s", values + [int(limit)]
        with self.connection() as conn:
            rows = conn.execute(query, values).fetchall()
        return dict(ids=[r[0] for r in rows], documents=[r[1] for r in rows], metadatas=[r[2] for r in rows])

    def delete(self, ids):
        if ids:
            with self.connection() as conn:
                conn.execute(f"delete from {TABLE} where id = any(%s)", [list(ids)])

    def add_documents(self, documents, ids=None):
        import numpy as np
        documents = list(documents)
        if not documents:
            return []
        ids = list(ids or [d.id for d in documents])
        # PDF 에서 뽑은 글에 NUL(\x00) 글자가 섞이면 Postgres 가 거절하므로 지웁니다(실제 공고 3건에서 생김).
        documents = [Document(page_content=clean(d.page_content), metadata=clean(d.metadata), id=d.id) for d in documents]
        vectors = self.embedding.embed_documents([d.page_content for d in documents])
        rows = [(i, str(d.metadata.get("notice_id") or ""), d.page_content, json.dumps(d.metadata, ensure_ascii=False),
                 np.asarray(v, dtype=np.float32)) for i, d, v in zip(ids, documents, vectors)]
        with self.connection() as conn:
            with conn.cursor() as cursor:
                cursor.executemany(
                    f"insert into {TABLE} (id, notice_id, content, metadata, embedding) values (%s, %s, %s, %s::jsonb, %s) "
                    "on conflict (id) do update set content = excluded.content, metadata = excluded.metadata, "
                    "embedding = excluded.embedding", rows)
        return ids

    def similarity_search_with_score(self, query, k=4, filter=None):
        import numpy as np
        vector = np.asarray(self.embedding.embed_query(query), dtype=np.float32)
        sql, values = where_sql(filter)
        with self.connection() as conn:
            rows = conn.execute(
                f"select id, content, metadata, embedding <=> %s as distance from {TABLE} where {sql} "
                "order by distance limit %s", [vector] + values + [int(k)]).fetchall()
        return [(Document(page_content=r[1], metadata=r[2], id=r[0]), float(r[3])) for r in rows]

    # 하루 한 번 동기화를 여러 앱 프로세스 가운데 한 곳만 돌리게 하는 기록입니다.
    def claim_sync(self, name, day, stale_minutes=30):
        """오늘(day) 아직 끝나지 않았고 다른 곳이 돌리고 있지 않으면 '진행 중'으로 표시하고 True."""
        with self.connection() as conn:
            conn.execute("insert into notice_sync (name) values (%s) on conflict (name) do nothing", [name])
            row = conn.execute(
                "update notice_sync set running_since = now() where name = %s "
                "and (last_day is distinct from %s) "
                "and (running_since is null or running_since < now() - make_interval(mins => %s)) returning name",
                [name, day, stale_minutes]).fetchone()
        return row is not None

    def finish_sync(self, name, day, result, done=True):
        with self.connection() as conn:
            conn.execute("insert into notice_sync (name, last_day, last_result) values (%s, case when %s then %s::date end, %s::jsonb) "
                         "on conflict (name) do update set running_since = null, "
                         "last_day = case when %s then excluded.last_day else notice_sync.last_day end, "
                         "last_result = excluded.last_result",
                         [name, done, day, json.dumps(result, ensure_ascii=False), done])


def open_app_store():
    """앱이 쓰는 저장소: SUPABASE_DB_URL 이 있으면 Supabase, 없으면 로컬 Chroma."""
    if database_url():
        return PgStore()
    from notice_store import open_store
    return open_store()
