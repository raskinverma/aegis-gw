### AegisGW — 30-Day Build Log & Command Reference
A running day-by-day engineering log covering what was built, how each component works under the hood, key concepts, and essential commands.

---

#### Essential Daily Commands Cheat Sheet
* **Start containers in background:** `docker compose up -d`
* **Check container status & health:** `docker compose ps`
* **Stop containers (keep data & containers):** `docker compose stop`
* **Stop & remove containers + volumes (fresh reset):** `docker compose down -v`
* **Open PostgreSQL CLI (`psql`):** `docker exec -it aegis-postgres psql -U aegis -d aegis`
* **Run one-off SQL query:** `docker exec -it aegis-postgres psql -U aegis -d aegis -c "<SQL>"`
* **Open Redis CLI (`redis-cli`):** `docker exec -it aegis-redis redis-cli`
* **Activate Python virtual environment:** `source venv/bin/activate`
* **Run FastAPI dev server:** `uvicorn gateway.main:app --reload --port 8000`
* **Check gateway readiness:** `curl -i http://localhost:8000/health`
* **Lint & format Python code:** `ruff check --fix gateway/ scripts/ && ruff format gateway/ scripts/`

---

#### Day 1 — Docker Compose, Networking & Storage Infrastructure
**Git Commit:** `f888d01` (`Day 1: setup Docker Compose with PostgreSQL 19 and Redis 8.10`)
##### What We Built
1. **Docker Engine & Compose v2 on Ubuntu 24.04:** Installed official `docker-ce` and `docker-compose-plugin`, and added user `raskin` to the `docker` group (`sudo usermod -aG docker $USER`) to run containers without `sudo`.
2. **Project Directory Skeleton (`~/ai-gateway`):** Created modular folders (`gateway/db`, `gateway/core`, `gateway/api`, `dashboard`, `scripts`) and initialized Git.
3. **Secret Hygiene:** Created `.gitignore` (blocking `.env`, `venv/`, `__pycache__/`, `pgdata/`), `.env` (real local credentials), and `.env.example` (safe template).
4. **Container Orchestration (`docker-compose.yml`):** Defined two services (`postgres:19-alpine` and `redis:8.10-alpine`) with `env_file`, host port mappings (`5432:5432` and `6379:6379`), persistent named volumes (`pg_data -> /var/lib/postgresql`, `redis_data -> /data`), and healthchecks (`pg_isready` and `redis-cli ping`).
##### Key Concepts & How It Works
* **Role Split (PostgreSQL vs. Redis):**
  * **Redis** = short-term reflex memory in RAM (<1ms atomic `INCR` counters for rate limiting + `SETEX` / vector cache with TTL). Volatile by design.
  * **PostgreSQL** = permanent disk ledger (`api_keys` auth records + `request_logs` historical telemetry, token counts, cost, and p95 latency analytics).
* **Container Lifecycle:** `docker-compose.yml` is the blueprint; `docker compose up -d` creates and starts the containers inside the Docker daemon (which also makes them appear in desktop Docker monitors polling `/var/run/docker.sock`); `docker exec -it` opens an interactive terminal inside an already-running container.
* **Named Volumes:** Persist database files on host storage managed by Docker so data survives container stops and restarts.

---

#### Day 2 — PostgreSQL Schema (`init.sql`) & API Key Seeding (`create_key.py`)
**Git Commit:** `14d0f1e` (`Day 2: add PostgreSQL schema init.sql and API key generator script`)
##### What We Built
1. **Database Schema (`gateway/db/init.sql`):**
   * `api_keys`: Stores `id` (`SERIAL PRIMARY KEY`), `key_hash` (`VARCHAR(64) UNIQUE NOT NULL`), `owner_name`, `rate_limit_rpm` (default `20`), `is_active` (default `TRUE`), and `created_at` (`TIMESTAMPTZ DEFAULT NOW()`).
   * `request_logs`: Stores `id` (`BIGSERIAL PRIMARY KEY`), foreign key `api_key_id` (`ON DELETE SET NULL`), `request_id` (`UUID`), `prompt_preview`, `selected_model`, `provider`, `cache_hit`, `fallback_triggered`, `prompt_tokens`, `completion_tokens`, `estimated_cost_usd` (`NUMERIC(10, 6)`), `latency_ms`, `status_code`, and `created_at`.
   * **Indexes:** B-tree indexes on `created_at DESC`, `api_key_id`, and `provider` to avoid full table scans on dashboard queries.
2. **Auto-Initialization Mount (`docker-compose.yml`):** Mounted `./gateway/db/init.sql:/docker-entrypoint-initdb.d/init.sql:ro`. Postgres automatically runs `.sql` scripts in that folder whenever booting against an empty volume. Reset with `docker compose down -v && docker compose up -d` to verify.
3. **Python Virtual Environment & Key Generator (`scripts/create_key.py`):**
   * Set up `venv` and installed `asyncpg` and `python-dotenv`.
   * Generated cryptographically random keys (`sk-gw-` + `secrets.token_urlsafe(32)`), hashed them one-way with `hashlib.sha256`, and inserted only `key_hash` into `api_keys` using parameterized SQL (`$1, $2, $3`) with `RETURNING id, created_at`.
   * Seeded first dev key (`ID: 1`, `Owner: raskin-dev`, `rate_limit_rpm: 20`).
##### Key Concepts & How It Works
* **Never Store Raw Keys:** Storing only SHA-256 hashes means a database leak never exposes usable API keys; the raw key is shown once at creation time.
* **Exact Decimal Money (`NUMERIC(10, 6)`):** Prevents binary floating-point rounding errors when summing micro-cent LLM token costs.
* **`ON DELETE SET NULL`:** Deleting an API key preserves historical cost and latency rows in `request_logs` instead of cascading deletions.
* **Parameterized Queries (`$1, $2, $3`):** Separates SQL code from user-supplied values in `asyncpg` to eliminate SQL injection vulnerabilities.

---

#### Day 3 — FastAPI Lifespan, Connection Pools & Readiness Healthcheck
##### What We Built
1. **Dependencies (`gateway/requirements.txt`):** Installed `fastapi[standard]`, `uvicorn`, `httpx`, `pydantic-settings`, and `redis` inside `venv`.
2. **Typed Configuration (`gateway/config.py`):** Used `pydantic_settings.BaseSettings` with `SettingsConfigDict(env_file=".env", extra="ignore")` to validate environment variables at boot and assemble `postgresql://{user}:{password}@{host}:{port}/{db}`.
3. **Async Connection Pools (`gateway/db/connection.py`):**
   * `init_db_pool()` initializes `asyncpg.create_pool(min_size=2, max_size=10, command_timeout=10.0)`.
   * `redis.asyncio.from_url(..., decode_responses=True)` initializes the async Redis client.
4. **FastAPI Lifespan & `GET /health` (`gateway/main.py`):**
   * `@asynccontextmanager async def lifespan(app)` opens `app.state.db_pool` and `app.state.redis` before `yield`, and cleanly closes both on shutdown.
   * `GET /health` actively executes `SELECT 1` on Postgres and `PING` on Redis, returning `200 OK` (`{"status":"healthy","postgres":"ok","redis":"ok"}`) or `503 Service Unavailable` if either dependency fails.

---

#### Day 4 — Pydantic Contracts & Local Ollama Proxy
##### What We Built
1. **Local Inference Runtime:** Installed Ollama on Ubuntu and pulled `gemma4:e2b` listening on `http://localhost:11434/v1/chat/completions`.
2. **OpenAI-Compatible Schemas (`gateway/schemas.py`):** Built Pydantic v2 request/response models (`ChatMessage`, `ChatCompletionRequest`, `UsageStats`, `ChoiceMessage`, `ChatChoice`, `ChatCompletionResponse`) so any OpenAI-compatible client can talk to the gateway.
3. **Upstream Proxy (`gateway/core/proxy.py`):** Implemented `call_ollama()` using a shared `httpx.AsyncClient` stored on `app.state.http_client` to forward prompts to Ollama and normalize the response JSON.
4. **Completions Endpoint (`gateway/api/completions.py`):** Mounted `POST /v1/chat/completions` on an `APIRouter`, validating payloads and returning standardized `ChatCompletionResponse` JSON (with `501` for streaming until Day 20 and `502` on upstream errors).

---

#### Day 5 — API Key Authentication (`Depends`)
##### What We Built
1. **Bearer Auth Dependency (`gateway/core/auth.py`):**
   * Used `HTTPBearer(auto_error=False)` to extract `Authorization: Bearer <token>` and return `401 Unauthorized` when missing or malformed.
   * Hashed incoming tokens with `hashlib.sha256` and queried PostgreSQL `api_keys` (`WHERE key_hash = $1`) via `app.state.db_pool`, checking `is_active = TRUE`.
   * Returned a typed `@dataclass(frozen=True)` `AuthenticatedKey(id, owner_name, rate_limit_rpm)` to downstream route handlers.
2. **Route Protection (`gateway/api/completions.py`):** Added `api_key: AuthenticatedKey = Depends(verify_api_key)` to `POST /v1/chat/completions` while keeping `GET /health` public.

---

#### Day 6 — Background Telemetry Logging (`db/logs.py`)
##### What We Built
1. **Non-Blocking DB Logger (`gateway/db/logs.py`):** Created `insert_request_log()` acquiring a pooled `asyncpg` connection to write `api_key_id`, `request_id` (`UUID`), `prompt_preview`, `selected_model`, `provider`, `cache_hit`, `fallback_triggered`, token counts, `estimated_cost_usd` (`Decimal`), `latency_ms`, and `status_code` into `request_logs`, wrapped in `try/except` so telemetry failures never crash background tasks.
2. **Monotonic Timing & `BackgroundTasks` (`gateway/api/completions.py`):** Measured end-to-end duration using `time.perf_counter()` and queued `insert_request_log` via FastAPI `BackgroundTasks` on both `200 OK` responses and `502 Bad Gateway` upstream failures.

---

#### Day 7 — Error Sanitization, Structured Logging, Ruff Linting & Week 1 Push
##### What We Built
1. **Error Response Sanitization & Structured Server Logging:**
   * Replaced raw exception interpolation (`{exc}`) in client-facing HTTP error responses with static messages so internal hostnames and ports (`localhost:11434`, database details) never leak to callers:
     * `gateway/api/completions.py`: Logs full stack traces server-side via `logger.exception("Upstream Ollama request failed (request_id=%s)", request_id)` and returns `502 Bad Gateway` with `{"detail": "Upstream model provider error"}`.
     * `gateway/main.py`: Logs dependency failures via `logger.exception("Health check dependency failure")` and returns a static `503` message.
     * `gateway/db/logs.py`: Replaced `print()` inside background telemetry error handling with `logger.exception("Failed to insert request log (request_id=%s)", request_id)`.
2. **Linting & Formatting with Ruff:** Installed `ruff` and ran `ruff check --fix gateway/ scripts/` and `ruff format gateway/ scripts/` to enforce consistent formatting, import ordering, and clean code across the entire Week 1 codebase.
3. **End-to-End Verification & GitHub Push:** Verified sanitized `502` responses via `curl` without exposing upstream URLs and pushed the completed Week 1 milestone to GitHub.

---

### Week 1 Complete Review & Architecture Reference

#### 1. The Big Picture: What AegisGW Does
Instead of letting applications talk directly to an LLM (where every app has to manage its own keys, error handling, and logging), **AegisGW** acts as a centralized reverse proxy and control plane running on `http://localhost:8000`:
* **`GET /health` (Public):** Actively probes PostgreSQL (`SELECT 1`) and Redis (`PING`), returning `200 OK` when both are alive or `503 Service Unavailable` if either dependency goes down.
* **`POST /v1/chat/completions` (Protected):** Accepts standard OpenAI-formatted chat requests, verifies SHA-256 Bearer API keys against PostgreSQL, proxies prompts to local Ollama (`gemma4:e2b`), normalizes the response, and records telemetry in PostgreSQL in the background.

#### 2. End-to-End Request Flow (6 Stages)
```text
Client (curl / OpenAI SDK)
  │  POST /v1/chat/completions + Authorization: Bearer sk-gw-...
  ▼
[1] Uvicorn (ASGI Server on :8000)
  │  Parses HTTP bytes and hands request to FastAPI
  ▼
[2] Auth Dependency (gateway/core/auth.py)
  │  Hashes Bearer token (SHA-256) ─► Queries PostgreSQL `api_keys` via B-tree index
  │  (Missing/invalid/inactive key ─► immediate 401 Unauthorized)
  ▼
[3] Request Validation (gateway/schemas.py)
  │  Pydantic v2 validates JSON body (`messages`, `temperature`, defaults `model`)
  │  (Malformed JSON ─► automatic 422 Unprocessable Entity)
  ▼
[4] Upstream Proxy (gateway/core/proxy.py)
  │  Borrows persistent TCP socket from `app.state.http_client` (`httpx`)
  │  Forwards prompt to Ollama (`localhost:11434/v1/chat/completions`)
  │  (Ollama failure ─► logs full traceback server-side, returns sanitized 502)
  ▼
[5] Response Normalization & Return
  │  Validates output against `ChatCompletionResponse` ─► sends 200 OK JSON to client
  ▼
[6] Background Telemetry (gateway/db/logs.py)
     FastAPI `BackgroundTasks` runs AFTER response is sent ─►
     Inserts latency (`perf_counter`), tokens, model & status into PostgreSQL `request_logs`
```

#### 3. Tech Stack Breakdown: What We Used & Why
* **Docker & Compose v2 (`docker-compose.yml`):** Runs PostgreSQL and Redis in isolated Linux containers on a private virtual network. Avoids cluttering Ubuntu with database binaries, keeps services reproducible via YAML, and isolates storage in named volumes (`pg_data`, `redis_data`).
* **PostgreSQL 19 (`postgres:19-alpine`):** Permanent disk-backed relational ledger storing `api_keys` and `request_logs`. Enforces strict schemas (`NOT NULL`, `UNIQUE`, foreign keys), supports exact decimal currency (`NUMERIC(10, 6)`), and provides fast B-tree index lookups.
* **`asyncpg`:** Raw asynchronous PostgreSQL driver used by FastAPI and `create_key.py`. Built directly on PostgreSQL's binary wire protocol for high async throughput, and forces writing real parameterized SQL (`$1, $2`) instead of hiding behind ORM magic.
* **Redis 8.10 (`redis:8.10-alpine`):** High-speed in-memory key-value store (wired into lifespan and `/health` in Week 1). Lives in RAM for sub-millisecond reads/writes and native key expiration (TTL)—essential for Week 2's rate-limit counters and response caching.
* **`redis.asyncio`:** Non-blocking Python client for Redis. Prevents Redis network calls from freezing FastAPI's single-threaded event loop while other requests are in flight.
* **FastAPI + Uvicorn:** Async web framework and ASGI HTTP server. Native `async/await` support, automatic OpenAPI docs, `Depends()` dependency injection for auth, and `BackgroundTasks` for post-response DB writes.
* **Pydantic v2 & `pydantic-settings`:** HTTP boundary validation (`schemas.py`) and `.env` configuration (`config.py`). Rejects invalid payloads before business logic runs and validates environment variables (host, ports, passwords) once at server startup.
* **`httpx.AsyncClient`:** Async HTTP client forwarding requests to Ollama. Unlike the synchronous `requests` library, `httpx` supports `async/await` and shares a persistent connection pool across requests (`app.state.http_client`).
* **Ollama (`gemma4:e2b`):** Local LLM inference engine listening on `localhost:11434`. Exposes an OpenAI-compatible `/v1/chat/completions` endpoint locally on your machine at $0.00 cost.
* **Ruff:** Rust-based Python linter and code formatter. Catches unused imports, style drift, and subtle bugs in milliseconds before every Git push.

#### 4. File-by-File Repository Map (Week 1)
* **Infrastructure & Secrets**
  * `docker-compose.yml`: Defines `aegis-postgres` and `aegis-redis`, port mappings (`5432`, `6379`), named volumes, healthchecks (`pg_isready`, `redis-cli ping`), and read-only `:ro` auto-initialization of `init.sql`.
  * `.env` / `.env.example` / `.gitignore`: Separates real local credentials (`POSTGRES_PASSWORD`, `TEST_API_KEY`) from Git while documenting required config keys in `.env.example`.
* **Database & Admin Scripts**
  * `gateway/db/init.sql`: Creates `api_keys` and `request_logs` (with `ON DELETE SET NULL` so revoking a key preserves historical logs) plus three B-tree indexes for fast dashboard queries.
  * `gateway/db/connection.py`: Opens and closes the shared `asyncpg` connection pool (`min_size=2, max_size=10`) and `redis.asyncio` client.
  * `gateway/db/logs.py`: Houses `insert_request_log()`, safely writing telemetry rows inside a `try/except` block with `logger.exception` so logging errors never crash background workers.
  * `scripts/create_key.py`: Standalone CLI tool that generates cryptographically random `sk-gw-...` tokens (`secrets.token_urlsafe(32)`) and stores only their one-way SHA-256 hashes.
* **Core Application & Security**
  * `gateway/config.py`: `Settings(BaseSettings)` class loading `.env` and assembling `postgres_dsn`.
  * `gateway/main.py`: Initializes FastAPI with `@asynccontextmanager lifespan` (attaching `db_pool`, `redis`, and `http_client` to `app.state`), registers routers, and serves `GET /health`.
  * `gateway/schemas.py`: OpenAI-compatible Pydantic v2 models (`ChatMessage`, `ChatCompletionRequest`, `ChatCompletionResponse`, `UsageStats`).
  * `gateway/core/auth.py`: `verify_api_key` FastAPI dependency using `HTTPBearer`, SHA-256 hashing, and `AuthenticatedKey` dataclasses.
  * `gateway/core/proxy.py`: `call_ollama()` async function forwarding normalized requests to Ollama and formatting responses.
  * `gateway/api/completions.py`: Defines `POST /v1/chat/completions`, measures monotonic latency with `time.perf_counter()`, schedules `BackgroundTasks`, and returns sanitized `502` errors on upstream failure.

#### 5. Five Core Backend Engineering Habits Mastered in Week 1
1. **Connection Pooling Over Per-Request Sockets:** Opening a new database or HTTP TCP connection per request adds ~15–30ms of handshake overhead. Initializing pools once in `lifespan` and borrowing them via `app.state` keeps latency low.
2. **One-Way Key Hashing + Parameterized SQL:** Never storing raw API keys protects users if your database leaks, while `$1, $2` placeholders prevent SQL injection.
3. **Non-Blocking Off-Path Work (`BackgroundTasks`):** Telemetry writes happen *after* the user receives their HTTP response, keeping database disk I/O off the critical latency path.
4. **Monotonic Clocks (`time.perf_counter()`):** Measuring durations with `perf_counter()` instead of wall-clock `time.time()` prevents NTP clock adjustments from corrupting latency metrics.
5. **Defense in Depth on Errors:** Logging full stack traces server-side (`logger.exception`) while returning static messages (`"Upstream model provider error"`) prevents leaking internal URLs and ports to callers.

#### Day 8 — Sliding-Window Rate Limiter (Redis ZSET)
**Git Commit:** `734c7ee` (`Part-8: sliding-window rate limiter on Redis ZSET`)
##### What We Built
1. **Limiter (`gateway/core/rate_limiter.py`):** `check_rate_limit()` tracks each key's requests in a sorted set, `ratelimit:key:{api_key_id}`, and returns a `RateLimitResult` dataclass.
2. **Terminal Tests:** Sequential requests, concurrent requests and window expiry all passed.
##### Key Concepts & How It Works
* **Sorted set as a timeline:** Each request is stored with its timestamp as the score, so old ones can be removed and the rest counted.
* **Sliding vs. fixed window:** A fixed window allows a double burst around the reset. A sliding window always looks at the last 60 seconds.
 
---
 
#### Day 9 — Enforcing the Limit (HTTP 429)
**Git Commit:** `d509280` (`Part-9: enforce rate limit in completions`)
##### What We Built
1. **Endpoint Wiring (`gateway/api/completions.py`):** The limiter runs after the `501` streaming check. Blocked requests get `429` with `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `Retry-After` and `X-Request-ID`.
2. **Logging:** The `429` row (`provider = rate_limiter`) is awaited before raising.
3. **Key Script (`scripts/create_key.py`):** Optional second argument sets the requests-per-minute limit.
##### Key Concepts & How It Works
* **Why await here:** Background tasks attached to the request do not run when the handler raises `HTTPException`.
 
---
 
#### Day 10 — Exact-Match Response Cache
**Git Commit:** `78c274c` (`Part-10: Exact-match response cache in redis`)
##### What We Built
1. **Cache Module (`gateway/core/cache.py`):** SHA-256 key over model, temperature, max_tokens and messages, stored with `SETEX` for 1 hour.
2. **Endpoint Wiring:** Lookup runs after the rate limit check, with an `X-Cache: HIT / MISS` header.
##### Key Concepts & How It Works
* **Best-effort cache:** Redis or parsing errors in the cache count as a miss.
* **Empty answers are not cached.**
* **Cache hits still count toward the rate limit.**
##### Known Limitation
* The exact cache key does not include `api_key_id`, so identical requests from different API keys share an answer.
 
---
 
#### Day 11 — Local Embeddings
**Git Commit:** `e953526` (`Part-11: embeddings module(MiniLM, cosine)`)
##### What We Built
1. **Embeddings Module (`gateway/core/embeddings.py`):** Lazy-loaded `all-MiniLM-L6-v2` (384 dimensions), `embed_text`, `cosine_similarity` and float32 byte helpers.
2. **Dependencies:** CPU-only torch, numpy and sentence-transformers.
##### Key Concepts & How It Works
* **Embedding:** Text becomes a vector; similar text tends to get vectors pointing in similar directions.
* **Cosine similarity:** Compares direction; closer to 1 means more alike.
##### Findings
| Pair | Score |
|---|---|
| Legitimate paraphrase | 0.949 |
| Enable vs. disable dark mode | 0.927 |
| "One sentence" vs. "one paragraph" | 0.957 |
| Python vs. C++ word-order swap | 0.985 |
 
* No threshold separates right matches from wrong ones in these examples.
* Text beyond about 256 tokens is ignored.
 
---
 
#### Day 12 — Opt-In Semantic Cache
**Git Commit:** `74bdf3b` (`Part-12: Opt-in Semantic cache with eligibility guard`)
##### What We Built
1. **Settings:** `semantic_cache_enabled=False`, `semantic_similarity_threshold=0.95`, `semantic_max_prompt_bytes=250`.
2. **Eligibility Guard:** Exactly one non-system message, from the user, within the byte limit.
3. **Scope Key:** Hash of API key ID, model, temperature, max_tokens and system prompt.
4. **Storage:** Redis list per scope, newest 100 entries, Base64 vectors, per-entry timestamp.
5. **Wiring:** Exact cache first, `Cache-Control: no-cache` bypass, `SEMANTIC-HIT` and `X-Cache-Score` headers, similarity logged.
6. **Startup (`gateway/main.py`):** Model warm-up when enabled, plus `logging.basicConfig`.
##### Key Concepts & How It Works
* **`asyncio.to_thread`:** Keeps CPU-bound embedding off the event loop.
* **Base64:** Lets vector bytes pass through a `decode_responses=True` client.
* **Semantic hits are not copied into the exact cache.**
##### Bug Found
* `modek_validate` instead of `model_validate`. A broad `except` hid it and every lookup missed; logging the exception exposed it.
##### Verification (threshold lowered to 0.94 for this test only)
| Request | Result | Time |
|---|---|---|
| First ask | MISS | 4.07 s |
| Exact repeat | HIT | 0.004 s |
| Paraphrase (twice) | SEMANTIC-HIT, 0.9494 | about 0.02 s |
| Paraphrase with no-cache | MISS | 6.99 s |
| Unrelated question | MISS | 38.2 s |
 
With default settings both test prompts missed.
##### Known Limitations & Open Items
* Wrong hits are still possible above 0.95, so the feature stays off by default.
* Test that `verify_api_key` rejects inactive keys.
* Decide rate limiter behavior when Redis is down (fail open or closed).

#### Day 13 - Backup

#### Day 14 - Switch to Arch Linux

#### Day 15 - Gemini provider via OpenAI-compatible endpoint
**Git Commit:** `d52bcac`
#### What we built
1. **.env**: Added `GEMINI_API_KEY`, also added placeholders in **.env.example**
2. **Settings**: added `gemini_api_key`, `gemini_base_url`, and `default_cloud_model` in config.py
3. **gateway/core/proxy.py**: added call_gemini() 
#### How it works
* first we check if api key is empty, if so raise RuntimeError
* then we set target_model which can either be the given model or the default
* then created the request body(model, message, stream) and added maxtokens and temperature separately if they are not empty
* then we created a request containing path, header(authorization with key), and then the request body, which all came back as response
* then we raised for status to check for errors
* then converted the response to json and saved as data
* then returned the response via model_validate
#### Why so
* we did key check early cause even without it the post request will be with empty header(Bearer with no key), and from google's endpoint we'll get 400 Bad Request or 401 Unauthorized, in short we're failing fast with that check.
* we got 503 while testing which mean that Google's endpoint is up and running and reachable, but temporarily overloaded and is unable to process the request.
* timeout case - Google's server takes too long to reply. http_client.post() gives up waiting and immediately raises an httpx.TimeoutException, because post raise an exception, there is no response to check so raise_for_status() is skipped
* Both a 503 (after raise_for_status()) and a timeout (from post) raise subclasses of httpx.HTTPError, so one except can catch both.
#### missing
* router to gemini
* route doesn't catch RuntimeError yet (would be a 500)

#### Day 16 - heuristic router and cost estimator
**Git commit:** `20bdedc`
#### WHat we built
1. **dataclass**: Created a RoutingDecision dataclass containing provider, model, reason
2. **Keywords & Threshold**: Added a list of complexity keywords and a long prompt threshold
3. **Router**: Created a router that routes requests to either the local model or the cloud model based on the keywords and threshold
4. **Cost Estimator**: Created a cost estimator that estimates the cost of the request
#### How it works
* first in route_request, we check if payload has a model provided, if it is there, then we check if is gemini one using startswtih, and if so we return the dataclass with provider gemini
* if a model is given but doesn't start with gemini, it goes to ollama, and if no model is given, length and keyword become the decider
* then we check via the message length and keywords, we join on " ", and then lower it
* we check if length >= threshold and if so it goes to gemini
* we check if any keyword is present, if so it goes to gemini
* otherwise stays in ollama
* then we have a dictionary, containing intpu_cost and output_cost based on model
* then for cost estimation we calculate the cost of the request based on the model and the number of tokens
* cost is calculated by : (prompt_tokens * input_rate + completion_tokens * output_rate) / Decimal("1_000_000")
* and finally then return as 6 place quantized
#### Why so?
* we used decimal instead of float, because float stores in base-2 while costs are in base-10 so for exact calculations we use decimal, in short protecting from binary rounding errors
* explicit model beats automatic as client intent always overrides the automatic guess
#### limitation
* nothing calles the router yet
* keyword routing is a guess work and can misroute
* Prices are hardcoded, and an unlisted model is costed as zero, so spend can be under-reported without any warning.