# 공고 동기화에서 입지 한 줄 평가를 미리 만들기

공고 동기화(`notice_sync.py`)는 주소가 있는 공고마다 주변 시설·대기질을 조회하고 한 줄 평가를 만들어
Supabase `notice_areas` 표에 저장해요. 검색 화면은 이 값을 읽어 카드 요약에 처음부터 "AI 입지" 한 줄을 보여 줘요.

예약 실행(GitHub Actions)이 이 일을 하려면 키 두 개가 더 필요해요. 키가 없으면 입지 만들기만 건너뛰고 공고 동기화는 그대로 돌아요.

| 키 | 쓰는 곳 | 없으면 |
| --- | --- | --- |
| `KAKAO_MAP_REST_API_KEY` | 주소 위치와 주변 시설 조회 | 입지를 만들지 않아요(결과에 `areas: 카카오 키 없음`) |
| `UPSTAGE_API_KEY` | Solar 한 줄 평가 | 규칙으로 만든 평가를 넣고 카드에 "입지"로 보여요 |

## 옮길 내용

1. 저장소 Settings → Secrets and variables → Actions 에 위 키를 앱 `.env` 와 같은 이름으로 넣어요.
2. `.github/workflows/notice-sync-workflow.yml` 의 동기화 실행 단계(`uv run python notice_sync.py`) `env:` 에 줄을 더해요.

```yaml
        env:
          MYHOME_API_KEY: ${{ secrets.MYHOME_API_KEY }}
          SUPABASE_DB_URL: ${{ secrets.SUPABASE_DB_URL }}
          KAKAO_MAP_REST_API_KEY: ${{ secrets.KAKAO_MAP_REST_API_KEY }}
          UPSTAGE_API_KEY: ${{ secrets.UPSTAGE_API_KEY }}
```

대기질은 키 없이 Open-Meteo 에서 받아요.

## 비용과 시간

- 같은 주소는 30일 안에는 다시 조회하지 않아요(`notice_areas.FRESH_DAYS`).
- 지금 공고에서 빠진 주소는 표에서 지워요.
- 처음 한 번은 주소 수만큼 카카오 조회와 Solar 호출이 생기고, 그 뒤로는 새 주소만 생겨요.
