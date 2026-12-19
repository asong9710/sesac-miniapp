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
LISTINGS = "notice_listings"  # 검색 화면이 읽는 공고·주택별 행(동기화가 채움)
AREAS = "notice_areas"  # 공고 주소별 입지 분석과 한 줄 평가(동기화가 채움)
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
alter table notice_sync add column if not exists finished_at timestamptz;
create table if not exists {LISTINGS} (
    notice_id text primary key,
    source_hash text not null,
    notice jsonb not null,
    pages jsonb,
    synced_at timestamptz not null default now()
);
create table if not exists {AREAS} (
    address text primary key,
    area jsonb not null,
    made_at timestamptz not null default now()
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
        self._embedding = embedding
        self._connect = connect

    @property
    def embedding(self):
        """임베딩 모델은 청크를 넣거나 찾을 때 처음 불러옵니다. 공고 목록만 읽을 때는 불러오지 않습니다."""
        if self._embedding is None:
            from notice_store import embeddings
            self._embedding = embeddings()
        return self._embedding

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
            conn.execute("insert into notice_sync (name, last_day, finished_at, last_result) "
                         "values (%s, case when %s then %s::date end, case when %s then now() end, %s::jsonb) "
                         "on conflict (name) do update set running_since = null, "
                         "last_day = coalesce(excluded.last_day, notice_sync.last_day), "
                         "finished_at = coalesce(excluded.finished_at, notice_sync.finished_at), "
                         "last_result = excluded.last_result",
                         [name, done, day, done, json.dumps(result, ensure_ascii=False)])

    def last_finished(self, name):
        """동기화가 마지막으로 끝까지 돈 시각(timestamptz). 한 번도 없으면 None."""
        with self.connection() as conn:
            row = conn.execute("select finished_at from notice_sync where name = %s", [name]).fetchone()
        return row[0] if row else None

    # 검색 화면이 마이홈을 직접 부르지 않고 읽는 공고 목록입니다. 동기화가 채우고 지웁니다.
    def listing_hashes(self):
        """{공고 ID: (원본 해시, 저장 시각)}. 바뀌지 않은 공고를 다시 받지 않는 데 씁니다."""
        with self.connection() as conn:
            rows = conn.execute(f"select notice_id, source_hash, synced_at from {LISTINGS}").fetchall()
        return {r[0]: (r[1], r[2]) for r in rows}

    def save_listing(self, notice_id, source_hash, notice, pages):
        with self.connection() as conn:
            conn.execute(
                f"insert into {LISTINGS} (notice_id, source_hash, notice, pages, synced_at) "
                "values (%s, %s, %s::jsonb, %s::jsonb, now()) on conflict (notice_id) do update set "
                "source_hash = excluded.source_hash, notice = excluded.notice, pages = excluded.pages, "
                "synced_at = excluded.synced_at",
                [notice_id, source_hash, json.dumps(clean(notice), ensure_ascii=False),
                 None if pages is None else json.dumps(clean(pages), ensure_ascii=False)])

    def keep_listings(self, notice_ids):
        """이번에 받은 공고만 남기고 나머지(마감 후 2주 지남·목록에서 빠짐)를 지운 뒤 지운 수를 돌려줍니다."""
        with self.connection() as conn:
            return conn.execute(f"delete from {LISTINGS} where not (notice_id = any(%s))",
                                [list(notice_ids)]).rowcount

    def load_listings(self):
        """저장된 공고(원문 쪽 글은 빼고)를 모두 읽습니다."""
        with self.connection() as conn:
            rows = conn.execute(f"select notice from {LISTINGS} order by notice_id").fetchall()
        return [r[0] for r in rows]

    def load_pages(self, notice_ids):
        """{공고 ID: 원문 쪽 글 목록}. 저장된 원문이 없는 공고는 빠집니다."""
        if not notice_ids:
            return {}
        with self.connection() as conn:
            rows = conn.execute(f"select notice_id, pages from {LISTINGS} where notice_id = any(%s) "
                                "and pages is not null", [list(notice_ids)]).fetchall()
        return {r[0]: r[1] for r in rows}


    # 공고 주소별 입지 분석입니다. 동기화가 만들고, 검색 화면이 카드 요약의 입지 한 줄로 읽습니다.
    def area_times(self):
        """{주소: 만든 시각}."""
        with self.connection() as conn:
            rows = conn.execute(f"select address, made_at from {AREAS}").fetchall()
        return {r[0]: r[1] for r in rows}

    def save_area(self, address, area):
        with self.connection() as conn:
            conn.execute(f"insert into {AREAS} (address, area, made_at) values (%s, %s::jsonb, now()) "
                         "on conflict (address) do update set area = excluded.area, made_at = excluded.made_at",
                         [address, json.dumps(clean(area), ensure_ascii=False)])

    def keep_areas(self, addresses):
        with self.connection() as conn:
            return conn.execute(f"delete from {AREAS} where not (address = any(%s))", [list(addresses)]).rowcount

    def load_areas(self):
        """{주소: 입지 결과}."""
        with self.connection() as conn:
            rows = conn.execute(f"select address, area from {AREAS}").fetchall()
        return {r[0]: r[1] for r in rows}


def open_app_store():
    """앱이 쓰는 저장소: SUPABASE_DB_URL 이 있으면 Supabase, 없으면 로컬 Chroma."""
    if database_url():
        return PgStore()
    from notice_store import open_store
    return open_store()
