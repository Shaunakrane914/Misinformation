# Operations

## Local configuration

Use Python 3.11 or later and install `requirements.txt`. Copy `.env.example` to
an untracked `.env`. The example lists supported settings; placeholder values are
not valid credentials. Local SQLite operation is available without a Supabase account.

```bash
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

`ENVIRONMENT`, `PORT`, `ALLOWED_ORIGIN` and `ADMIN_API_TOKEN` control deployment
behavior. Restrict production origins and protect administrative operations.
Never configure `AEGIS_MOCK_LLM=true` in production. Offline fixtures are for tests.

Configure model keys only for providers you intend to call. Advisory features
have explicit enable flags and policy budgets; do not rotate credentials or reset
ledgers to evade quotas. A failed provider is not permission to fabricate evidence.

Set `AEGIS_CLAIM_RAG_MODE=lexical` to rank captured claim-research passages with
BM25 before the research agent's Gemini synthesis. For hybrid ranking, install
`python -m pip install -e ".[rag]"`, pre-cache the
[MiniLM model](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2)
under the service account, then set `AEGIS_CLAIM_RAG_MODE=hybrid`.
To pre-cache it, run:

```bash
python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('sentence-transformers/all-MiniLM-L6-v2', device='cpu', model_kwargs={'use_safetensors': True})"
```

Hybrid mode combines BM25 and dense ranks using reciprocal rank fusion. The
request path loads weights from the local cache and falls back to BM25 if the
encoder is unavailable. Only exact, model-approved passages enter this context,
with one passage per source and original citation IDs and offsets. The research
agent records the ranking method and selected IDs in `context_retrieval`. If
there is no eligible context, this synthesis step uses its deterministic fallback.
The default mode is `off`.

Set `AEGIS_CLAIM_RAG_MODE=cascade` for deeper publisher capture and a second
ranking stage. This mode uses the bounded DEEP profile and can retain up to
48,000 characters per readable page. The existing request ceilings and
publisher access checks apply. The claim acquisition plan excludes Reddit
and X. Pre-cache the embedding model above and the
[MS MARCO MiniLM cross-encoder](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2):

```bash
python -c "from sentence_transformers import CrossEncoder; CrossEncoder('cross-encoder/ms-marco-MiniLM-L6-v2', device='cpu', model_kwargs={'use_safetensors': True})"
```

Cascade reads across qualifying captures and ranks up to 128 exact text windows
with local embeddings. The cross-encoder reranks up to 24 windows, including room
for exact keyword matches. If the reranker is unavailable, the trace records
the fallback ranking. Model permission, passage offsets, and the prompt context
budget are checked before selected windows reach Gemini.

SEC public data does not require an API key. Its route requires a real approved
`SEC_USER_AGENT` contact. Source-specific credentials, review records and approval
flags remain necessary where the source requires them. Empty credentials and
unreviewed publishers must remain unavailable.

## Deployment

- `Dockerfile` builds the FastAPI application; `render.yaml` describes Render setup.
- The static `frontend/` can be served by FastAPI or uploaded to Cloudflare Pages.
- The current Cloudflare project uses direct uploads. A Git push alone does not
  establish that its frontend matches the backend release.
- Check `/api/healthz`, `/api/readyz` and `/api/system/deployment-status`; record
  actual revision and readiness observations before calling a release verified.

Provider timeouts, denied access and empty research outcomes need separate diagnosis.
Inspect candidate, read, body, qualified-source and passage counts rather than only
HTTP status or total text length. Do not bypass a 401/403/429 using another reader.

## PostgreSQL migrations, Redis Streams and Compose stack

`docker-compose.yml` wires `aegis-api` to `pgvector/pgvector:pg16` and `redis:7-alpine`
with health checks, named volumes (`pgdata`, `redisdata`), and environment-driven
credentials (`POSTGRES_PASSWORD` defaults to `aegis_local_dev` for local dev only).

```bash
docker compose up -d postgres redis
export AEGIS_POSTGRES_DSN="postgresql://aegis:aegis_local_dev@127.0.0.1:5432/aegis"
alembic upgrade head
alembic current
```

- **Alembic schema (`migrations/versions/0001_initial_pgvector.py`):** manages all 9
  PostgreSQL tables (`claims`, `evidence`, `claim_research`, `investigation_reports`,
  `active_signals`, `verified_threats`, `deployed_measures`, `passage_embeddings` with
  `vector(384)` + `idx_passage_embeddings_hnsw`, and `claim_job_leases`). Credentials
  are never stored in `alembic.ini`; `migrations/env.py` resolves `AEGIS_POSTGRES_DSN`,
  `DATABASE_URL`, or `AEGIS_PGVECTOR_DSN`.
- **Redis rate limiting (`backend/infrastructure/redis_backend.py`):** strictly opt-in
  via `AEGIS_REDIS_URL` (SQLite/in-memory defaults stay unchanged when unset). Uses an
  atomic Lua sorted-set sliding window (`RedisSlidingWindowRateLimiter`) with Redis
  server `TIME` for cross-replica consistency; falls back to bounded local memory if
  Redis errors and `AEGIS_RATE_LIMIT_FAIL_OPEN=true`.
- **Redis Streams claim queue (`RedisClaimStreamQueue`):** durable consumer-group queue
  (`XADD` with idempotent `SET NX EX` dedup, `XREADGROUP`, `XACK`, and `XAUTOCLAIM`
  stale-job recovery for crashed workers). Run `docker compose up --build` to start the
  full local stack.

## Validation and data

```bash
python scripts/validate_release_candidate_smoke.py
python scripts/validate_rollback_compatibility.py
```

These validators use isolated offline storage. They do not prove live provider
health or deployed rollback. Back up local SQLite/dossiers separately and inspect
historical archive integrity explicitly. Keep runtime records, generated reports
and screenshots outside tracked source. See [testing](TESTING.md).
