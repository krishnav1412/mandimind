# Module: `mandimind.common`

**Owner:** all (maintained by whoever touches it; every PR touching it needs a second reviewer)

## What it does

Three things every service needs, written once:

1. **`config.Settings`** is typed configuration from `MM_*` environment variables and `.env`.
2. **`logging.configure_logging`** emits one JSON object per log line. It covers our own
   `structlog` loggers and third-party stdlib loggers such as uvicorn and SQLAlchemy.
3. **`db.create_engine` / `db.check_database`** provide an async SQLAlchemy engine and a probe
   that measures what the database actually is: version, extensions, schema revision, latency.

## Why it is designed this way

- **Validated config, not `os.environ`.** A typo such as `MM_LOG_LEVL` or a wrong driver fails
  at start-up with a clear message, not hours later. The database URL is a `SecretStr`, so it
  cannot leak into logs.
- **JSON logs.** In containers, logs are queried by machines (CloudWatch in M8). A key-value
  line such as `{"event": "ingest_finished", "rows": 42}` can be filtered. A sentence cannot.
- **The probe reports and never raises.** A health check that throws an exception tells you
  nothing. One that returns `reachable=false, error="TimeoutError"` tells you what broke. It
  returns only the exception *class*, so a DSN with a password can never end up in an HTTP
  response.

## Key behaviour

- Latency is measured with `time.perf_counter()` around the probe queries. It reports
  milliseconds rounded to 0.1.
- The schema revision comes from Alembic's `alembic_version` table, read only if
  `to_regclass('public.alembic_version')` shows the table exists.

## Likely viva questions

**Why async SQLAlchemy?**
FastAPI handlers are async. A sync driver would block the event loop while waiting on Postgres,
so one slow query would stall every other request. `asyncpg` is also the fastest Postgres driver
for Python.

**What stops someone deploying with the dev password?**
`Settings` refuses `MM_ENV=prod` with the dev URL. The test `test_prod_refuses_dev_credentials`
proves it.

**Why is the error only a class name?**
Exception messages from drivers often include the connection string. Returning
`type(exc).__name__` is enough to diagnose (`TimeoutError` versus `InvalidPasswordError`)
without leaking secrets. `test_unreachable_database_is_reported_not_raised` checks that the
password does not appear.

**Why `lru_cache` on `get_settings`?**
Settings are read once per process, which is consistent and cheap. Tests bypass the cache by
constructing `Settings(_env_file=None, ...)` directly.
