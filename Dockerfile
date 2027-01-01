# 청약 전용 실행 의존성만 빌드 단계에서 설치합니다.
FROM python:3.12-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /bin/
ENV UV_NO_CACHE=1 UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --only-group api

# 로컬 모델·GPU 패키지·화면·평가 도구·uv 실행 파일을 최종 이미지에 넣지 않습니다.
FROM python:3.12-slim
ENV PATH="/app/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /app/data \
    && chown appuser:appuser /app/data
COPY --from=builder /app/.venv /app/.venv
COPY --chown=10001:10001 *.py ./
COPY --chown=10001:10001 data/ ./data/
USER appuser
EXPOSE 8000
# 단일 작업자에서 요청 제한을 공유합니다. URL에 남을 수 있는 개인정보 로그도 끕니다.
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log"]
