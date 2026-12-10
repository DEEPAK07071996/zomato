# Deployment plan

Restaurant Recommendation API: one Python process serves the web UI and the API. The restaurant table lives in memory, loaded from `data/restaurants.parquet` at startup. Ranking calls Groq when `LLM_API_KEY` is set, and falls back to rating and votes when the key is missing or the model call fails.

Target for the first deploy: a single Docker container on [Render](https://render.com) (Web Service). The same image runs on Railway or Fly.io with only the port and secret wiring changed.

## What has to be true in production

- Python **3.12**. The app is developed on 3.12.10.
- Process command:

  ```bash
  uvicorn app.main:app --host 0.0.0.0 --port $PORT
  ```

  One worker. Extra workers each load their own copy of the table and share one Groq quota, so they do not add useful capacity.
- Working directory is the project root. `DATA_PATH=data/restaurants.parquet` is resolved from that directory (`app/data_store.py`).
- `data/restaurants.parquet` exists before the process starts. `GET /health` still returns HTTP 200 when the file is missing; the body then has `"status": "not_ready"` and `"table_loaded": false`. The UI stays disabled until `table_loaded` is true.
- `BUDGET_LOW_MAX` and `BUDGET_MEDIUM_MAX` match the values used when the parquet was written. Filters compare the stored `budget_band` column. Changing the env vars later updates the labels on `/health` and in the prompt, and leaves the stored bands unchanged. Rebuild the parquet to change bands.
- Outbound HTTPS to `https://api.groq.com` (or whatever `LLM_BASE_URL` is). The platform request timeout must be at least 30 seconds. The model call itself gives up after `LLM_TIMEOUT_SECONDS` (default 20) and the ranker falls back.
- No database, no sessions, no login. Any instance can serve any request. The public URL can call `/recommendations` and spend the Groq free-tier quota. For a class demo, keep the URL unlisted, or leave `LLM_API_KEY` empty so every request uses the fallback ranker.

`data/` and `.env` are gitignored. A host that builds only from git will not see the parquet or the key unless the build creates the parquet and the key is set in the host’s secret store.

## Runtime vs build dependencies

The running server imports FastAPI, Uvicorn, PyArrow, httpx, and pydantic-settings.

`pandas` and `datasets` are used only by `scripts/prepare_data.py`, which downloads `ManikaSaini/zomato-restaurant-recommendation` from Hugging Face and writes the parquet. Do not run that script on every boot. Run it once, then ship the file.

Current local artifact: `data/restaurants.parquet` is about 2.1 MB. The `frontend/` tree is about 38 MB, mostly JPEGs plus `frontend/videos/cooking-intro.mp4` (about 11 MB). Expect an image around 200–400 MB once Python and PyArrow are included.

## Environment

Copy names from `.env.example`. Set them in the host’s environment. Do not bake `.env` into the image.

| Variable | Production value | Notes |
| --- | --- | --- |
| `LLM_BASE_URL` | `https://api.groq.com/openai/v1` | OpenAI-compatible chat endpoint |
| `LLM_API_KEY` | Groq secret | Empty string is valid: ranking uses rating and votes |
| `LLM_MODEL` | `openai/gpt-oss-20b` | |
| `LLM_TIMEOUT_SECONDS` | `20` | |
| `LLM_REASONING_EFFORT` | `low` | Keeps hidden reasoning tokens small on the free tier |
| `LLM_MAX_COMPLETION_TOKENS` | `512` | |
| `CANDIDATE_CAP` | `20` | Restaurants sent to the model after hard filters |
| `BUDGET_LOW_MAX` | `500` | Must match the parquet build |
| `BUDGET_MEDIUM_MAX` | `1500` | Must be greater than `BUDGET_LOW_MAX` |
| `DATA_PATH` | `data/restaurants.parquet` | |
| `PORT` | Set by the host | Bind address is `0.0.0.0` |

Groq free tier for this model, from `.env.example`: 30 requests/minute, 1,000 requests/day, 8,000 tokens/minute, 200,000 tokens/day. One recommendation is one chat completion.

## Files to add before the first image build

`.dockerignore` at the repo root:

```
.venv
__pycache__
*.py[cod]
.env
.git
tests
stitch_ai_restaurant_recommendation_app
stitch_ai_restaurant_recommendation_app.zip
```

Leave `data/restaurants.parquet` out of `.dockerignore`. Docker build context includes gitignored files, so the local parquet is available even though git will not upload it.

`Dockerfile` at the repo root. `data/` is gitignored, so the image build runs `scripts/prepare_data.py` and copies the parquet into the runtime stage. The build needs outbound access to Hugging Face. The dataset is public, so no Hugging Face token is required. Pass the same budget thresholds the runtime will use. Rebuild the image whenever the cleaner or the budget thresholds change.

```dockerfile
FROM python:3.12-slim AS build

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY scripts ./scripts

ARG BUDGET_LOW_MAX=500
ARG BUDGET_MEDIUM_MAX=1500
ENV BUDGET_LOW_MAX=$BUDGET_LOW_MAX \
    BUDGET_MEDIUM_MAX=$BUDGET_MEDIUM_MAX \
    DATA_PATH=data/restaurants.parquet

RUN python scripts/prepare_data.py

FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY frontend ./frontend
COPY --from=build /app/data/restaurants.parquet ./data/restaurants.parquet

EXPOSE 8000

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
```

Build it from the project root:

```bash
docker build -t restaurant-recommendation .
docker run --rm -p 8000:8000 --env-file .env restaurant-recommendation
```

Open `http://127.0.0.1:8000/health` and confirm `"table_loaded": true` before pushing the image anywhere.

On a machine that already has `data/restaurants.parquet`, a single-stage image can `COPY data/restaurants.parquet` and skip the Hugging Face download. Docker build context includes gitignored files, so that copy works locally even though git will not upload the parquet.

## Deploy on Render

1. Create a Render account and a **Web Service**.
2. Connect the git repo, or deploy the image built locally (`restaurant-recommendation`).
3. Runtime: **Docker**. Dockerfile path: `./Dockerfile`.
4. Instance: one instance is enough. Free instances sleep when idle; the first request after sleep pays container start plus the parquet load (a few seconds).
5. Environment variables: every row in the table above. Mark `LLM_API_KEY` as secret. Set `BUDGET_LOW_MAX=500` and `BUDGET_MEDIUM_MAX=1500` to match the shipped parquet.
6. Health check path: `/health`. Render treats HTTP 200 as healthy. That path returns 200 even when the table failed to load, so a green check only means the process is listening. After the first deploy, read the JSON (next section).
7. Deploy. Render assigns `PORT` and an `https://…onrender.com` URL.

Render’s proxy timeout should stay at or above 30 seconds so a 20-second Groq call can finish and fall back inside the request.

### Same image on another host

- **Railway:** new service from the Dockerfile, set the same env vars, public HTTP on `$PORT`.
- **Fly.io:** `fly launch` with the Dockerfile, `fly secrets set LLM_API_KEY=…`, internal port 8000, `force_https` on. Set `[http_service] internal_port = 8000`.

## Smoke test

Replace `BASE` with the public URL. Run these after every deploy.

```bash
curl -sS "$BASE/health"
curl -sS "$BASE/filters"
curl -sS -X POST "$BASE/recommendations" \
  -H "Content-Type: application/json" \
  -d "{\"location\":\"Banashankari\",\"budget\":\"medium\",\"cuisine\":\"North Indian\",\"min_rating\":3.5,\"limit\":5}"
curl -sS -o /dev/null -w "%{http_code}\n" "$BASE/"
```

Pass criteria:

- `/health`: HTTP 200, `"status": "ok"`, `"table_loaded": true`, `row_count` greater than 0, `budget_low_max` 500, `budget_medium_max` 1500.
- `/filters`: HTTP 200, non-empty `locations` and `cuisines`, `budgets` equal to `["low","medium","high"]`.
- `/recommendations`: HTTP 200, `recommendations` length between 1 and 5. With a key, `used_fallback` is false on a normal Groq response. Without a key, `used_fallback` is true and names still come back.
- `/` returns HTTP 200 and the page can load a location list. Submit one search in the browser and confirm cards render.
- `GET /cuisines/top?cuisine=Chinese&limit=10` returns HTTP 200.

If `/health` says `not_ready`, the parquet never landed in the image. Rebuild with `data/restaurants.parquet` present, or switch to the Hugging Face build stage.

If recommendations return 200 with `used_fallback: true` while a key is set, read the service logs for `llm_call`. Status `timeout`, `network_error`, or an HTTP error from Groq means the fallback ranker ran. Fix the key, the base URL, or outbound HTTPS. The app is still serving results.

## Rollback

Render keeps previous deploys. Roll back to the last image whose `/health` reported `table_loaded: true`. Because the table is read-only and there is no database migration, rollback is “redeploy the previous image and the previous env values.” If a bad deploy changed `BUDGET_LOW_MAX` or `BUDGET_MEDIUM_MAX` without a new parquet, restore both the image and those two variables together.

## Operating notes

- Logs already omit the API key and the prompt text. They record model, HTTP status, latency, and token counts (`llm_call` lines). Use those to see fallback rate and quota pressure.
- Rebuild the parquet, then the image, when the Hugging Face source or the budget thresholds change. Runtime env edits do not rewrite `budget_band`.
- Disk: nothing is written after startup. The process only reads the parquet and the static files.
- Scale-out: add instances only if request volume exceeds one process. Each instance needs the same image and the same env. There is no shared cache to warm.
- Secrets: rotate `LLM_API_KEY` in the Groq console, update the host secret, redeploy or restart. The key is read at process start via pydantic-settings.

## Go-live checklist

- [ ] `python scripts/prepare_data.py` has been run once and `data/restaurants.parquet` exists (or the image build runs that script).
- [ ] `BUDGET_LOW_MAX` / `BUDGET_MEDIUM_MAX` on the host match the values used to write that file.
- [ ] `.dockerignore` excludes `.env` and `.venv`.
- [ ] `LLM_API_KEY` is set only in the host secret store.
- [ ] Local `docker run` returns `table_loaded: true`.
- [ ] Public `/health` JSON shows `status: ok`.
- [ ] One browser search returns restaurant cards.
- [ ] Logs show `llm_call` with a success status, or `used_fallback: true` is an accepted demo mode.
