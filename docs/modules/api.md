# Module: `apps/api` (`mandimind.api`)

**Owner:** Hridham Saha

## What it does (M0)

- An app factory, `create_app(settings)`, that wires logging, CORS and a DB engine whose
  lifetime is managed by FastAPI's lifespan.
- **`GET /v1/health`** returns the measured state of the service:
  - **200** when Postgres is reachable *and* PostGIS is installed;
  - **503** otherwise, with the same JSON body describing what is wrong;
  - always `Cache-Control: no-store`.
- OpenAPI is served at `/v1/openapi.json`, with interactive docs at `/docs`.
- **Alembic migrations** live in `apps/api/migrations`. `0001` enables PostGIS. The container
  runs `alembic upgrade head` before starting uvicorn.

## Why it is designed this way

- **App factory instead of a module-level `app`.** Tests can build an app with any settings,
  for example one pointed at a closed port, without monkey-patching globals.
- **503 still carries a body.** Load balancers only need the status code. Humans and the web
  app need to know *which* dependency failed.
- **Versioned routes (`/v1`).** The paper, the dataset card and external users will cite URLs.
  Breaking changes go to `/v2`, never into `/v1`.
- **CORS allows only configured origins and only `GET` for now.** `POST /v1/decision` arrives
  in M6 with its own explicit allowance.

## Likely viva questions

**How do you know the frontend and the API agree on the response shape?**
`make openapi` writes the generated OpenAPI document into the web app. A Vitest contract test
checks that every Zod schema has exactly the same fields, required fields and enum values, and
CI fails if the committed document is stale.

**Why run migrations at container start?**
For a single-instance dev and small-prod deployment it guarantees the schema matches the code.
With several API replicas (M8) we move it to a one-shot task so that replicas don't race.

**What does `--proxy-headers` do?**
It makes uvicorn trust `X-Forwarded-*` from the load balancer, so logged client IPs and
generated URLs are correct behind CloudFront/ALB.
