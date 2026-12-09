# GSRE - 운영 지표 NL2SQL AI 채팅

자연어 질문 → SQL → 질문자 승인(HITL) → 실행 → 답변. 좋아요를 받은 SQL 은 검증 SQL(RAG)로 쌓여 다음부터 승인 없이 재사용.

| 폴더 | 내용 | 포트 (local) |
|---|---|---|
| `infra/` | docker compose : MySQL 8.4 · Elasticsearch 8.17(nori) · Redis Stack | 13306 · 19200 · 16379 |
| `ai-chat/` | FastAPI + LangGraph + Claude (Python) | 18000 |
| `mcp/` | MCP 서버 (Claude Code·Desktop 에서 같은 DB 조회) - ai-chat `/internal` 경유 | stdio |
| `front/` | Vue 3 + Vite 채팅 화면 | 5173 |

## 처음 실행 (local)

```bash
# 1) 인프라
cd infra && cp .env.example .env.local   # 비밀번호 바꾸기
docker compose --env-file .env.local up -d --build

# 2) ai-chat
cd ../ai-chat && python -m venv .venv && .venv/Scripts/pip install -e ".[dev]"   # (mac/linux: .venv/bin)
cp .env.example .env.local               # APP_DB_URL / OPS_DB_URL 비밀번호를 infra/.env.local 과 같게
APP_ENV=local .venv/Scripts/python scripts/init_es.py      # ES 인덱스 + 컬럼 카탈로그 + 초기 검증 SQL
APP_ENV=local .venv/Scripts/python -m uvicorn app.main:app --port 18000

# 3) 화면
cd ../front && npm install && npm run dev  # http://localhost:5173

# 4) (선택) MCP 서버를 Claude Code 에 등록
cd ../mcp && python -m venv .venv && .venv/Scripts/pip install -e . && cp .env.example .env.local
claude mcp add gsre -e APP_ENV=local -- <절대경로>/mcp/.venv/Scripts/python -m gsre_mcp.server
```

## Claude 인증

앱은 **Claude API** 로 호출한다 (Claude.ai 구독(Pro/Max) 사용량은 직접 만든 서비스에서 쓸 수 없음).
SDK 기본 순서로 인증을 찾는다 : `ANTHROPIC_API_KEY` → `ANTHROPIC_AUTH_TOKEN` → `ant auth login` 프로필.

- 개발 PC : `ant auth login` (Claude Console 조직 계정) 또는 `ANTHROPIC_API_KEY` 환경변수
- dev/prod 서버 : `ANTHROPIC_API_KEY` 를 시크릿으로 주입 (또는 Workload Identity Federation)
- 인증 전에는 `LLM_PROVIDER=fake` (local 전용) 로 화면·흐름을 확인할 수 있다. 준비되면 `anthropic` 으로 바꾼다

## 환경 분리 (local / dev / prod)

`APP_ENV` 환경변수로 고르고, 설정은 `.env` → `.env.{APP_ENV}` → 실제 환경변수 순으로 덮어쓴다.

| | local | dev | prod |
|---|---|---|---|
| 설정 파일 | `.env.local` | `.env.dev` (`.env.dev.example` 복사) | 시크릿 매니저·배포 환경변수 권장 (`.env.prod.example` 참고) |
| 인프라 | `infra/` docker compose | 관리형 MySQL·ES·Redis | 관리형 (TLS) |
| 사용자 식별 | `X-User-Id` 헤더 | `X-User-Id` 헤더 | `AUTH_MODE=sso` 필수 (게이트웨이 헤더만 신뢰) |
| ES 인덱스 | `gsre-local-*` | `gsre-dev-*` | `gsre-prod-*` |
| 화면 빌드 | `npm run dev` | `npm run build:dev` | `npm run build:prod` |

prod 는 `CORS_ORIGINS='*'`, `AUTH_MODE=header`, `LLM_PROVIDER=fake`, `CHECKPOINTER=memory` 면 **기동을 거부**한다.
실제 값 파일(`.env.local/.env.dev/.env.prod`)은 저장소에 올리지 않는다 (`.gitignore`).

## 흐름 (ai-chat/app/graph/nodes.py)

```
질문 → 맥락(Redis 최근 3턴 + 누적 요약) → 질문 보완(짧은·후속 질문 완성, 용어집) → ES 검색(검증 SQL·컬럼)
     → 판단 ─ 모호 → [추천 질문 제시] ─ 고르면 진행
            ├ 검증 SQL 과 같은 질문 → 그대로 재사용 (승인 생략)
            └ 생성 → SQL 검사(SELECT 만·허용 테이블·시계열 기간 조건·LIMIT) + EXPLAIN
                   → [질문자 승인 : 실행 / 직접 수정 / 의견 주고 다시 만들기] → 실행(읽기 전용 계정) → 답변
     → 저장 : MySQL 전체 대화·실행 이력, Redis 최근 3턴, 밀려난 턴은 누적 요약에 합침(백그라운드)
좋아요 → 검증 SQL(ES) 적재 (값만 다른 SQL 은 하나로 합침), 싫어요가 쌓이면 검색에서 제외
```

- 대상 스키마 설명은 `ai-chat/catalog/schema_catalog.yaml` (정확도에 가장 큰 영향). 실제 스키마로 바꾸면 `init_es.py` 다시 실행
- `infra/mysql/init/02_ops_schema.sql` 은 **샘플** 8개 테이블과 최근 24시간 데이터

## 테스트

```bash
cd ai-chat && .venv/Scripts/python -m pytest      # SQL 검사기, Claude 요청 모양(구조화 출력·effort·fallback·캐시), prod 설정 차단
cd front && npm run type-check
```
