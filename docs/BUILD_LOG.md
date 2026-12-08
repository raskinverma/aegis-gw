# AegisGW — 30-Day Build Log & Command Reference

A running day-by-day engineering log covering what was built, how each component works under the hood, key concepts, and essential commands.

---

## Essential Daily Commands Cheat Sheet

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

---

## Day 1 — Docker Compose, Networking & Storage Infrastructure
**Git Commit:** `f888d01` (`Day 1: setup Docker Compose with PostgreSQL 19 and Redis 8.10`)

### What We Built
1. **Docker Engine & Compose v2 on Ubuntu 24.04:** Installed official `docker-ce` and `docker-compose-plugin`, and added user `raskin` to the `docker` group (`sudo usermod -aG docker $USER`) to run containers without `sudo`.
2. **Project Directory Skeleton (`~/ai-gateway`):** Created modular folders (`gateway/db`, `gateway/core`, `gateway/api`, `dashboard`, `scripts`) and initialized Git.
3. **Secret Hygiene:** Created `.gitignore` (blocking `.env`, `venv/`, `__pycache__/`, `pgdata/`), `.env` (real local credentials), and `.env.example` (safe template).
4. **Container Orchestration (`docker-compose.yml`):** Defined two services (`postgres:19-alpine` and `redis:8.10-alpine`) with `env_file`, host port mappings (`5432:5432` and `6379:6379`), persistent named volumes (`pg_data` -> `/var/lib/postgresql`, `redis_data` -> `/data`), and healthchecks (`pg_isready` and `redis-cli ping`).

### Key Concepts & How It Works
* **Role Split (PostgreSQL vs. Redis):**
  * **Redis** = short-term reflex memory in RAM (`<1ms` atomic `INCR` counters for rate limiting + `SETEX` / vector cache with TTL). Volatile by design.
  * **PostgreSQL** = permanent disk ledger (`api_keys` auth records + `request_logs` historical telemetry, token counts, cost, and p95 latency analytics).
* **Container Lifecycle:** `docker-compose.yml` is the blueprint; `docker compose up -d` creates and starts the containers inside the Docker daemon (which also makes them appear in desktop Docker monitors polling `/var/run/docker.sock`); `docker exec -it` opens an interactive terminal inside an already-running container.
* **Named Volumes:** Persist database files on host storage managed by Docker so data survives container stops and restarts.

---

## Day 2 — PostgreSQL Schema (`init.sql`) & API Key Seeding (`create_key.py`)
**Git Commit:** `14d0f1e` (`Day 2: add PostgreSQL schema init.sql and API key generator script`)

### What We Built
1. **Database Schema (`gateway/db/init.sql`):**
   * `api_keys`: Stores `id` (`SERIAL PRIMARY KEY`), `key_hash` (`VARCHAR(64) UNIQUE NOT NULL`), `owner_name`, `rate_limit_rpm` (default `20`), `is_active` (default `TRUE`), and `created_at` (`TIMESTAMPTZ DEFAULT NOW()`).
   * `request_logs`: Stores `id` (`BIGSERIAL PRIMARY KEY`), foreign key `api_key_id` (`ON DELETE SET NULL`), `request_id` (`UUID`), `prompt_preview`, `selected_model`, `provider`, `cache_hit`, `fallback_triggered`, `prompt_tokens`, `completion_tokens`, `estimated_cost_usd` (`NUMERIC(10, 6)`), `latency_ms`, `status_code`, and `created_at`.
   * **Indexes:** B-tree indexes on `created_at DESC`, `api_key_id`, and `provider` to avoid full table scans on dashboard queries.
2. **Auto-Initialization Mount (`docker-compose.yml`):** Mounted `./gateway/db/init.sql:/docker-entrypoint-initdb.d/init.sql:ro`. Postgres automatically runs `.sql` scripts in that folder whenever booting against an empty volume. Reset with `docker compose down -v && docker compose up -d` to verify.
3. **Python Virtual Environment & Key Generator (`scripts/create_key.py`):**
   * Set up `venv` and installed `asyncpg` and `python-dotenv`.
   * Generated cryptographically random keys (`sk-gw-` + `secrets.token_urlsafe(32)`), hashed them one-way with `hashlib.sha256`, and inserted only `key_hash` into `api_keys` using parameterized SQL (`$1, $2, $3`) with `RETURNING id, created_at`.
   * Seeded first dev key (`ID: 1`, `Owner: raskin-dev`, `rate_limit_rpm: 20`).

### Key Concepts & How It Works
* **Never Store Raw Keys:** Storing only SHA-256 hashes means a database leak never exposes usable API keys; the raw key is shown once at creation time.
* **Exact Decimal Money (`NUMERIC(10, 6)`):** Prevents binary floating-point rounding errors when summing micro-cent LLM token costs.
* **`ON DELETE SET NULL`:** Deleting an API key preserves historical cost and latency rows in `request_logs` instead of cascading deletions.
* **Parameterized Queries (`$1, $2, $3`):** Separates SQL code from user-supplied values in `asyncpg` to eliminate SQL injection vulnerabilities.

---

## Day 3 — FastAPI Lifespan, Connection Pools & Readiness Healthcheck

### What We Built
1. **Dependencies (`gateway/requirements.txt`):** Installed `fastapi[standard]`, `uvicorn`, `httpx`, `pydantic-settings`, and `redis` inside `venv`.
2. **Typed Configuration (`gateway/config.py`):** Used `pydantic_settings.BaseSettings` with `SettingsConfigDict(env_file=".env", extra="ignore")` to validate environment variables at boot and assemble `postgresql://{user}:{password}@{host}:{port}/{db}`.
3. **Async Connection Pools (`gateway/db/connection.py`):**
   * `create_db_pool()` initializes `asyncpg.create_pool(min_size=2, max_size=10, command_timeout=10.0)`.
   * `create_redis_client()` initializes `redis.asyncio.from_url(..., decode_responses=True)` and verifies connectivity with `await client.ping()`.
4. **FastAPI Lifespan & `GET /health` (`gateway/main.py`):**
   * `@asynccontextmanager async def lifespan(app)` opens `app.state.db_pool` and `app.state.redis` before `yield`, and cleanly closes both on shutdown.
   * `GET /health` actively executes `SELECT 1` on Postgres and `PING` on Redis, returning `200 OK` (`{"status":"healthy","postgres":"ok","redis":"ok"}`) or `503 Service Unavailable` if either dependency fails.
