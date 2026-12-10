# AI-Powered Restaurant Recommendation System

A course project that recommends restaurants from a cleaned Zomato catalog. The user chooses a location, budget, cuisine, and minimum rating, and may add a short free-text preference. The API filters the catalog in code, sends a short list of real restaurants to a Groq chat model, and returns ranked cards with explanations. Restaurant names, cuisines, ratings, costs, votes, budget bands, and locations always come from the cleaned table. The model is asked only for a summary, ranks, and explanations.

This README describes the application as it is implemented in this repository. Design notes in `architecture.md`, `implementation-plan.md`, `edge-case.md`, `eval.md`, and `deployment-plan.md` are cited where they match the code. Where a course requirement is not present in the code or those documents, it is listed under [Missing submission requirements](#missing-submission-requirements). No evaluation scores are recorded here: `eval.md` leaves its result table blank, and this document does not invent test results.

## 1. Project overview and objectives

Food catalogs are large enough that filters alone do not explain which restaurant fits a person. This project, described in `problemStatement.md`, builds a recommendation service inspired by Zomato.

The objectives implemented by the app are:

- Accept location, budget (`low`, `medium`, or `high`), cuisine, a minimum rating from 0 to 5, an optional preference note of at most 300 characters, and a result limit.
- Load the public Hugging Face dataset `ManikaSaini/zomato-restaurant-recommendation`, clean it, and serve recommendations from `data/restaurants.parquet`.
- Apply location, budget, cuisine, and rating in Python before any model call.
- Ask a large language model to rank that shortlist and explain each pick.
- Show the summary and cards in a single-page browser UI: name, cuisine, rating, cost for two, and explanation.
- If the model call fails, return the same shortlist ranked by rating and votes, with a factual template explanation, and set `used_fallback` to `true`.

### Dataset size

The download is the Hugging Face dataset `ManikaSaini/zomato-restaurant-recommendation`, split `train`: **51,717** rows. That is the full public file, about 51,000 restaurant listings.

`scripts/prepare_data.py` writes `data/restaurants.parquet` with **9,569** rows. `GET /health` reports that number as `row_count` when the table is loaded. Ids in the file run from `r-0` through `r-9568`.

The raw file repeats the same restaurant for each area it is listed in, so 51,717 rows contain 8,792 distinct names. After cleaning, 6,627 distinct names remain. The app recommends from the 9,569 cleaned rows, because each row is one name, neighborhood, and cost.

Rows removed from the 51,717 download, with the default budget ceilings of 500 and 1,500:

| Step | Rows removed | Rows left |
| --- | --- | --- |
| Starting download (`train`) | — | 51,717 |
| Missing name | 0 | 51,717 |
| Cost missing or not a whole number | 346 | 51,371 |
| Rating missing, `NEW`, `-`, or outside 0 to 5 | 9,953 | 41,418 |
| Duplicate name + location + cost for two (the copy with the most votes is kept) | 31,849 | 9,569 |

Budget bands stored in the parquet file:

| Band | Rule | Rows |
| --- | --- | --- |
| `low` | cost for two ≤ 500 | 6,377 |
| `medium` | cost for two from 501 through 1,500 | 2,904 |
| `high` | cost for two above 1,500 | 288 |
| **Total** | | **9,569** |

The running service is one Python process. FastAPI serves the JSON API and the static UI. There is no database, user account, ordering flow, embedding index, or live Zomato API.

Two extra behaviors are implemented beyond the original problem-statement examples:

- Location `all` (the UI label is “All locations”) searches every area for the requested budget, cuisine, and rating, and each card can name the neighborhood.
- `GET /cuisines/top` returns the highest-rated matches for one cuisine across the table, ranked in code. It does not call the model. The sidebar uses this with `limit=10`.

## 2. System prompt

The only system prompt in the project is the string `_SYSTEM_MESSAGE` in `app/prompt.py`. The module docstring describes it as a compact ranking prompt sized for an 8,000 token-per-minute budget. `build_messages` sends this system message plus one user message. `app/main.py` does not contain prompt text. `app/recommender.py` is the module that calls `build_messages` and `llm_client.complete`.

### Purpose

The prompt tells the model to rank only the restaurants in the user message, return one JSON object, and write a short explanation for each id. It also tells the model how to treat two optional signals the user message may include: `place` (the neighborhood, sent for citywide results) and `alt` (an extra restaurant in the same location that does not match every filter). Soft preferences may be mentioned only when a supplied attribute supports them.

### Instructions

This is the full system message:

```text
Return one JSON object and no markdown.
{"summary":"1-2 short sentences","recommendations":[{"id":"r-0","rank":1,"explanation":"one short sentence"}]}
Rules:
- Use only the supplied restaurants. Echo id exactly. Do not add any.
- Return every supplied restaurant, ranks starting at 1. Exact matches before alt.
- Each explanation must mention that restaurant's cuisine, cost, and rating.
- If place is present, name that place so the reader knows where to go.
- alt=1 is an extra nearby option. Say that, and cite its own cuisine. Do not claim the requested cuisine unless it is listed.
- If prefs is set, mention it only when type, dishes, order, book, or review supports it. If not, say the catalog cannot confirm it.
- If prefs is absent, invent no amenity.
```

The word “nearby” in the `alt=1` rule is the prompt’s wording. The selector that sets `alt` does not switch neighborhoods. It adds other restaurants from the same matched location. See [Scope and limits](#5-scope-and-limits).

### User message built around that prompt

`build_messages` does not send the whole catalog. It sends the first `request.limit` rows of the already filtered shortlist (the page size, not `CANDIDATE_CAP`).

The user message is three parts:

1. `Return {n}.` where `{n}` is how many restaurants are included.
2. A `Preferences:` JSON object.
3. A `Restaurants:` JSON array.

Preference fields:

| Field | Type | When it is included |
| --- | --- | --- |
| `location` | string | Always. Canonical location from the table, or `All locations`. |
| `budget` | string | Always. `low`, `medium`, or `high`. |
| `cost_for_two` | string | Always. A range derived from `BUDGET_LOW_MAX` and `BUDGET_MEDIUM_MAX`, such as `501-1500` for medium with the default thresholds. |
| `cuisine` | string | Always. The requested cuisine. |
| `min_rating` | number | Always. |
| `limit` | integer | Always. Equal to the number of restaurants in the array. |
| `prefs` | string | Only when `additional_preferences` is non-empty after trimming. |

Each restaurant object always includes:

| Field | Type | Source |
| --- | --- | --- |
| `id` | string | Cleaned row, for example `r-0`. |
| `name` | string | Clipped to 64 characters. |
| `cuisines` | string | Cuisine tokens joined with commas, clipped to 80 characters. |
| `cost` | integer | `cost_for_two`. |
| `rating` | number | Parsed rating. |

Optional restaurant fields:

| Field | Type | When it is included |
| --- | --- | --- |
| `place` | string | The row is marked citywide (`All locations` or `/cuisines/top` paths that set `citywide`). Clipped to 40 characters. The form’s single-neighborhood search does not set this. |
| `type` | string | `additional_preferences` is set and `rest_type` is non-empty. Clipped to 40 characters. |
| `order` | string | Preferences are set and `online_order` is non-empty. Clipped to 8 characters. |
| `book` | string | Preferences are set and `book_table` is non-empty. Clipped to 8 characters. |
| `dishes` | string | Preferences are set and `dish_liked` is non-empty. Clipped to 48 characters, preferring a window that contains the preference text. |
| `review` | string | Preferences are set and `review_snippet` is non-empty. Clipped to 96 characters, with the same preference window. |
| `alt` | integer `1` | The row’s `match_kind` is `alternative`. |

`votes` are not sent to the model. Review text and liked dishes are omitted unless the user supplied additional preferences. Stored review excerpts are already capped at 400 characters by `scripts/prepare_data.py` before this clip.

`llm_client.complete` sends these messages to `{LLM_BASE_URL}/chat/completions` with `temperature` 0.5, `response_format` `{"type": "json_object"}`, and `max_completion_tokens` computed in code (see [Scope and limits](#5-scope-and-limits)). For model ids containing `gpt-oss`, the body also includes `reasoning_effort` from `LLM_REASONING_EFFORT` (default `low`).

## 3. LLM response schema

The model is instructed to return one JSON object. `app/recommender.py` parses that object. This is the model schema, separate from the HTTP response in [API response assembled after the model](#api-response-assembled-after-the-model).

| Field | Type | Required by the parser | Meaning |
| --- | --- | --- | --- |
| `summary` | string | Optional. A missing or blank summary is replaced with `These restaurants were ranked from the supplied shortlist.` | One or two short sentences, as the prompt requests. |
| `recommendations` | array of objects | Required. A missing or non-array value produces no cards and triggers the fallback ranker. | Ranked picks. |
| `recommendations[].id` | string | Required. Must equal a shortlist id after trimming. Any other id is dropped. | Restaurant id from the user message. |
| `recommendations[].rank` | number | Optional. Non-numeric ranks sort after numeric ranks, keeping input order among themselves. | Sort key. Rank 1 comes before rank 2. |
| `recommendations[].explanation` | string | Required and non-empty after trimming. | The only model-written field copied onto a card before grounding. |

Duplicate ids are kept once, at the first occurrence after rank sorting. The list is truncated to `limit`. If every id is unknown, the explanation is empty, or the body is not a JSON object, the fallback ranker runs. One surrounding markdown fence is stripped before a second parse. The prompt itself says to return JSON with no markdown.

The parser does not trust a model-written name, rating, or cost. After a valid id is accepted, the card’s factual fields are copied from the cleaned row. Explanations and the summary then pass through `_ground_text`, which can delete or rewrite sentences that state an unsupported amenity. Liked dishes from the table are appended when the explanation does not already contain them.

### Example model response

The system prompt includes this shape:

```json
{
  "summary": "1-2 short sentences",
  "recommendations": [
    {
      "id": "r-0",
      "rank": 1,
      "explanation": "one short sentence"
    }
  ]
}
```

That object is the contract embedded in `_SYSTEM_MESSAGE`. It is not a captured response from Groq. A live completion is not stored in this repository.

### API response assembled after the model

`POST /recommendations` and `GET /cuisines/top` both return `RecommendationResponse` from `app/schemas.py`. Factual card fields are dataset fields. `explanation` and `summary` come from the model, from the grounding step, or from the template ranker.

| Field | Type | Notes |
| --- | --- | --- |
| `summary` | string | Comparison text, empty-result text, or a sentence that says the fallback ranker was used. |
| `applied_filters.location` | string | Canonical location, the request text if the location matched nothing, or `All locations`. |
| `applied_filters.budget` | `low`, `medium`, `high`, or null | Null on `GET /cuisines/top`, which does not filter by budget. |
| `applied_filters.cuisine` | string | Requested cuisine. |
| `applied_filters.min_rating` | number | Requested minimum, or `0` for `/cuisines/top`. |
| `candidate_count` | integer | On a recommendation that called the ranker, this is the shortlist length (after the candidate cap), including any alternative rows. On an empty filter result it is `0`. On `/cuisines/top` it is the number of cuisine matches before the limit. |
| `used_fallback` | boolean | `false` only when the model returned at least one valid id. Empty filter results and `/cuisines/top` set it to `true` because they do not use the model. |
| `recommendations` | array | May be empty. |
| `recommendations[].id` | string | Dataset id. |
| `recommendations[].name` | string | Dataset name. |
| `recommendations[].cuisines` | array of strings | Dataset cuisine tokens. |
| `recommendations[].rating` | number | Dataset rating. |
| `recommendations[].votes` | integer | Dataset votes. |
| `recommendations[].cost_for_two` | integer | Dataset cost for two people, in the dataset’s currency units. |
| `recommendations[].budget_band` | `low`, `medium`, or `high` | Stored band from data preparation. |
| `recommendations[].location` | string | Dataset neighborhood. |
| `recommendations[].explanation` | string | Model text after grounding, or the template sentence. |
| `recommendations[].matches_filters` | boolean | `false` when the row was added as an alternative in the same location. Default `true`. |

Shape illustration only, using the field types above. These names and numbers are not a recorded API call:

```json
{
  "summary": "One or two sentences about the shortlist.",
  "applied_filters": {
    "location": "Koramangala 5th Block",
    "budget": "medium",
    "cuisine": "Chinese",
    "min_rating": 4.0
  },
  "candidate_count": 5,
  "used_fallback": false,
  "recommendations": [
    {
      "id": "r-0",
      "name": "Restaurant name from the table",
      "cuisines": ["Chinese"],
      "rating": 4.2,
      "votes": 100,
      "cost_for_two": 800,
      "budget_band": "medium",
      "location": "Koramangala 5th Block",
      "explanation": "Explanation text that cites cuisine, cost, and rating.",
      "matches_filters": true
    }
  ]
}
```

`GET /health` returns `status` (`ok` or `not_ready`), `table_loaded`, `row_count` (null when the table is missing), `detail`, `budget_low_max`, and `budget_medium_max`. HTTP status stays 200 when the parquet file is missing.

`GET /filters` returns sorted `locations`, sorted `cuisines`, `budgets` of `low`, `medium`, and `high`, `rating_min` 0, and `rating_max` 5.

## 4. Prompt version history

The repository does not contain a prompt version history.

What is present:

- One system prompt, `_SYSTEM_MESSAGE` in `app/prompt.py`, with no version id, date, or changelog.
- Git history for that file is a single introduction. `app/prompt.py` was added in commit `7de90e1` and was not modified in commit `8bc31c5`.
- `architecture.md` and `implementation-plan.md` describe a longer prompt and a user payload that always includes `id`, `name`, `location`, `cuisines`, `cost_for_two`, `rating`, `votes`, `rest_type`, `online_order`, `book_table`, `dish_liked`, and `review_snippet`. Those documents are design notes. They are not labeled as earlier prompt versions, and they do not record why the implemented prompt differs or what the change did to answers.

Because no earlier prompt text is stored, this README cannot state what changed across versions, why those changes were made, or their measured impact. See [Missing submission requirements](#missing-submission-requirements).

## 5. Scope and limits

Scope is enforced by the request shape, the hard filters, the prompt, the id check, and a grounding pass. A separate “unrelated question” detector is not implemented.

### What a user can ask

There is no chat endpoint. A recommendation request is JSON:

| Field | Rule |
| --- | --- |
| `location` | Required non-empty string. Matched, after trim and case-folding, to `location` or `listed_city` in the table. `all` and `all locations` search every area. Unknown locations are not replaced with a nearby neighborhood. |
| `budget` | Required. Only `low`, `medium`, or `high`. Anything else is HTTP 422. |
| `cuisine` | Required non-empty string, at most 80 characters in the browser field. A row matches when any cuisine token contains this string, case-insensitively. `Indian` therefore matches `North Indian`. |
| `min_rating` | Required number from 0 through 5, inclusive. |
| `additional_preferences` | Optional. Trimmed. Empty becomes omitted. Longer than 300 characters is HTTP 422. |
| `limit` | Optional integer from 1 through 8. Default 5. The form always sends 5. |
| `expand_results` | Optional boolean, default `false`. The form always sends `true`. Extra JSON fields are ignored. |

`GET /cuisines/top` accepts `cuisine` (1 to 80 characters after the query parser) and `limit` from 1 to 10, default 10. The sidebar requests 10. That route ranks by rating, then votes, then id. It never calls the model.

The browser rewrites the sidebar label `Traditional South Indian Breakfast` to the cuisine string `South Indian` before either request.

### Hard filters, in order

For a specific location:

1. Location equals `location` or `listed_city`.
2. `budget_band` equals the requested budget.
3. At least one cuisine token contains the requested cuisine.
4. `rating` is greater than or equal to `min_rating`.

Rows are ordered by rating descending, votes descending, then `id` ascending. At most `CANDIDATE_CAP` rows (default 20) are kept. The prompt then receives only the first `limit` of those rows.

If a stage removes every remaining row, the API returns HTTP 200 with `recommendations: []`, `candidate_count: 0`, and a summary that names the first failing filter (`location`, `budget`, `cuisine`, or `minimum rating`). The model is not called.

`All locations` uses the same budget, cuisine, and rating filters across the whole table. It then spreads the capped shortlist so the first results come from different neighborhoods when it can. It does not add alternative rows that fail the filters.

### When exact matches are fewer than the page

With `expand_results` false, a filter that eliminates every row returns the empty response above. The model is not used to invent substitutes.

With `expand_results` true, and only when at least one exact match exists but fewer than `limit`, the shortlist is filled up to the candidate cap with other restaurants in that same location. Fill order is:

1. Same cuisine and budget, any rating.
2. Same budget and rating, any cuisine.
3. Same cuisine and rating, any budget.
4. Same budget.
5. Rating at or above the minimum.
6. Any other row in that location.

Those extra rows are marked `match_kind: alternative`. Cards set `matches_filters` to `false`. The UI prints “Additional option in this location”. The prompt sets `alt` to 1. If there are zero exact matches, expand does not run, and the empty-filter response is returned.

If `expand_results` is true and the model returns fewer valid ids than `limit`, `_fill_from_shortlist` appends remaining shortlist rows using the template explanation until the list reaches `limit` or the shortlist runs out. Those rows already passed the selector. They are not new restaurants. With the API default `expand_results: false`, a short model list is returned as-is.

### How text outside the catalog is handled

`additional_preferences` is the only free-text input. The API does not classify it as on-topic or off-topic, and it does not return an “unrelated request” refusal.

What the code does with that string:

- The prompt says to mention `prefs` only when `type`, `dishes`, `order`, `book`, or `review` supports it, and otherwise to say the catalog cannot confirm it. If `prefs` is absent, the prompt says to invent no amenity.
- After the model responds, `_ground_text` splits the preference on commas and semicolons. If a sentence states one of those phrases as fact and the restaurant attributes do not contain it, that sentence is replaced with `The catalog cannot confirm {phrase}.` A fixed list of amenity phrases (including family, rooftop, pool, quick service, pet-friendly, and parking) is stripped when the user did not ask for them and the attributes do not mention them.
- This grounding is phrase matching. It is not a general refusal for questions such as homework, weather, or code. Those strings, if they fit in 300 characters, are still sent to the model as `prefs`.

Unknown model ids are dropped. If none remain, the fallback ranker is used. The fallback summary says the fallback ranker was used and that ordering is by rating and votes. Each fallback explanation is built from cuisine, rating, and cost for two. Citywide rows add `Go to {location}.` Alternative rows start with `Additional option in this location.`

### Numeric limits

| Limit | Value in code | Effect |
| --- | --- | --- |
| Recommendation `limit` | Default 5, minimum 1, maximum 8 | Cards returned by `POST /recommendations`. The form sends 5. |
| `CANDIDATE_CAP` | Default 20 | Maximum rows in the filtered shortlist before the prompt slices to `limit`. |
| Rows in the prompt | `limit` | `build_messages` sends `rows[:request.limit]`. |
| Cuisine-top `limit` | Default 10, minimum 1, maximum 10 | `GET /cuisines/top`. The sidebar requests 10. |
| Preference length | 300 characters | HTTP 422 above that. The textarea uses `maxlength="300"`. |
| Cuisine query length | 80 characters | Browser input and `/cuisines/top`. |
| Completion tokens | `min(256 + 32 × restaurant count, LLM_MAX_COMPLETION_TOKENS)` | Default ceiling 512. Restaurant count is capped at 8 in the token estimate. |
| Reasoning effort | `low` when the model id contains `gpt-oss` | Omitted for other model ids, because the client comment says those models reject the field. |
| Model timeout | `LLM_TIMEOUT_SECONDS`, default 20 | Timeout, network error, HTTP error, empty body, or missing API key uses the fallback. |
| Stored review excerpt | 400 characters | `scripts/prepare_data.py`. |
| Prompt clips | Name 64, cuisines 80, type and place 40, dishes 48, review 96, order and book 8 | Applied when building the user message. |

`search_text` is written into the parquet file as a lowercased join of name, cuisines, rest type, dishes, and location. The API does not load or query that column.

Budget bands are fixed when the parquet file is written:

- `low`: `cost_for_two` less than or equal to `BUDGET_LOW_MAX` (default 500).
- `medium`: greater than the low ceiling and less than or equal to `BUDGET_MEDIUM_MAX` (default 1500).
- `high`: greater than the medium ceiling.

Changing the environment variables after the file is written changes the labels the prompt and `/health` show. It does not rewrite `budget_band`. Prepare the data again after changing the ceilings. `BUDGET_LOW_MAX` must be less than `BUDGET_MEDIUM_MAX` or `scripts/prepare_data.py` exits without writing the file.

## 6. Tech stack

| Layer | What the project uses |
| --- | --- |
| Frontend | One page, `frontend/index.html`, with `frontend/styles.css` and browser JavaScript. No React, Vue, or Streamlit. Fonts are DM Sans and EB Garamond from Google Fonts. `frontend/images/` holds 78 photographs. `frontend/videos/` holds `cooking-intro.mp4` and `cooking-poster.jpg` for the opening clip. |
| Backend | Python. FastAPI, Uvicorn, Pydantic (through FastAPI), and pydantic-settings. HTTP client is httpx. The table is read with PyArrow. |
| Data preparation | `datasets` (Hugging Face), pandas, and PyArrow, used by `scripts/prepare_data.py`. |
| LLM provider | Groq, through an OpenAI-compatible `POST /chat/completions` endpoint. Default base URL `https://api.groq.com/openai/v1`. |
| Model | Default `openai/gpt-oss-20b`, from `app/config.py` and `.env.example`. The id is the `LLM_MODEL` environment variable. |
| Dataset | Hugging Face `ManikaSaini/zomato-restaurant-recommendation`, `train` split, 51,717 rows. Bangalore neighborhood listings. The cleaner does not insert a Delhi or Bangalore city list. |
| Runtime store | `data/restaurants.parquet`, 9,569 cleaned rows, loaded into memory at startup. No database. |
| Tests | `tests/test_phase5.py`, Python `unittest`, including FastAPI `TestClient`. |
| Container | `Dockerfile`, `python:3.12-slim`. `deployment-plan.md` says development used Python 3.12.10. |
| Deployment targets in the repo | The deployment plan’s first target is a Docker web service on Render, with Railway and Fly.io named as hosts that can run the same image. The UI that is checked in calls `https://zomato-production-58bcc328.up.railway.app` when the page host ends with `.vercel.app`. CORS allows `https://zomato-frontend-taupe.vercel.app` and other `https://*.vercel.app` origins. |

Python packages in `requirements.txt`, as minimum versions:

- `fastapi>=0.115.0`
- `uvicorn>=0.32.0`
- `pandas>=2.2.0`
- `pyarrow>=17.0.0`
- `datasets>=3.0.0`
- `httpx>=0.27.0`
- `pydantic-settings>=2.6.0`

`Untitled` is a tracked text file with an environment-style snippet whose `LLM_MODEL` is `llama-3.3-70b-versatile`. The application does not load that file. Settings come from the process environment and `.env`.

`stitch_ai_restaurant_recommendation_app/` is a design export (`DESIGN.md`, `code.html`, `screen.png`) plus a zip of that export. FastAPI does not serve it. The UI that runs is `frontend/`.

## 7. Architecture and data flow

```text
Browser (frontend/index.html)
    |  GET /health, GET /filters
    |  POST /recommendations
    |  GET /cuisines/top
    v
FastAPI (app/main.py)
    |
    +-- RestaurantStore (app/data_store.py)  <-- data/restaurants.parquet
    |
    +-- recommend() (app/recommender.py)
            |
            +-- select_candidates() (app/candidates.py)
            |
            +-- build_messages() (app/prompt.py)     # skipped when the shortlist is empty
            |
            +-- complete() (app/llm_client.py)       # Groq chat completions
            |
            +-- parse JSON, drop unknown ids, ground text, or fallback rank
```

Data preparation is offline, or it runs once during `docker build`:

```text
Hugging Face dataset
    -> scripts/prepare_data.py
    -> data/restaurants.parquet
    -> loaded into memory on process start
```

Request path for the form:

1. The page calls `/health`. If `table_loaded` is false, submit stays disabled.
2. It calls `/filters` and fills the location list, including an `All locations` option the page adds itself. Cuisine is a text field with suggestions from the cuisine list.
3. Submit sends `POST /recommendations` with `limit: 5` and `expand_results: true`, and disables the button until the response returns.
4. The selector filters and caps rows.
5. An empty exact set returns a summary and no cards, without a model call.
6. Otherwise the prompt is built and Groq is called.
7. Valid ids are joined back to dataset rows. The summary notes a capped shortlist when the match count is greater than the shortlist and the summary does not already say so. Alternative rows are noted in the summary.
8. The page shows the summary, then one card per recommendation. A failed request clears previous cards and shows the error on the results screen.

The sidebar path calls `GET /cuisines/top` and renders the same card layout. Explanations on that path are the template sentences, including `Go to {neighborhood}` and, when the row has liked dishes, a `Dishes liked by people:` line.

Logs from `app.llm_client` and `app.recommender` record model id, HTTP status, latency, token counts, fallback flag, candidate count, and reason. They are written so the API key and the prompt or review text are not included.

## 8. Folder structure

```text
MILESTONE-1-ZOMATO/
  README.md
  PROBLEMSTATEMENT.TXT
  problemStatement.md
  architecture.md
  implementation-plan.md
  edge-case.md
  eval.md
  deployment-plan.md
  requirements.txt
  .env.example
  .gitignore
  .dockerignore
  Dockerfile
  Untitled
  app/
    __init__.py
    main.py            HTTP routes, CORS, static files
    config.py          environment settings
    schemas.py         request and response models
    data_store.py      parquet load and lookups
    candidates.py      hard filters and shortlist
    prompt.py          system prompt and user message
    llm_client.py      Groq chat call
    recommender.py     rank, parse, ground, fallback
  scripts/
    prepare_data.py    download, clean, write parquet
  frontend/
    index.html
    styles.css
    images/            78 cuisine photographs
    videos/            cooking-intro.mp4, cooking-poster.jpg
  tests/
    test_phase5.py
  data/                gitignored; restaurants.parquet after preparation
  stitch_ai_restaurant_recommendation_app/
    DESIGN.md
    code.html
    screen.png
  stitch_ai_restaurant_recommendation_app.zip
```

`.env` is gitignored. `data/` is gitignored. The Docker build creates the parquet file inside the image because the build runs `scripts/prepare_data.py`.

## 9. Local installation and execution

The Dockerfile and deployment plan use Python 3.12. From the project root:

**Windows (PowerShell)**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
python scripts/prepare_data.py
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

**macOS or Linux**

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python scripts/prepare_data.py
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

`scripts/prepare_data.py` needs outbound HTTPS to Hugging Face. The dataset is public. On this dataset the script prints `Raw rows: 51717` and `Final rows: 9569`, then the drops and budget bands in [Dataset size](#dataset-size). It writes `data/restaurants.parquet` by replacing a temporary file, so a failed write does not replace a good file with an empty one. A second run on the same source prints the same final count.

Open `http://127.0.0.1:8000/`. On a host that is not `*.vercel.app`, the page calls the same origin. Confirm `http://127.0.0.1:8000/health` shows `"table_loaded": true` before expecting recommendations.

Leave `LLM_API_KEY` empty to use the rating-and-votes fallback for every non-empty shortlist. Set a Groq key in `.env` to use the model. Restart Uvicorn after changing `.env`, because settings are read when the process starts.

Tests, from the project root with the virtual environment active and the parquet file present:

```bash
python -m unittest tests.test_phase5
```

This README does not report a pass or fail for that command.

## 10. Environment variables

Copy `.env.example` to `.env`. Put secrets only in `.env` or in the host’s secret store. `.env` is listed in `.gitignore` and `.dockerignore`. Do not commit a real key.

Names and defaults below match `app/config.py` and `.env.example`. Values shown are not secret.

| Variable | Default | Purpose |
| --- | --- | --- |
| `LLM_BASE_URL` | `https://api.groq.com/openai/v1` | OpenAI-compatible chat endpoint. The client posts to `{LLM_BASE_URL}/chat/completions`. |
| `LLM_API_KEY` | empty | Bearer token. An empty value is valid: the client logs `missing_api_key` and the ranker falls back. Never commit a real key. |
| `LLM_MODEL` | `openai/gpt-oss-20b` | Model id sent in the chat body. |
| `LLM_TIMEOUT_SECONDS` | `20` | httpx timeout. On expiry the fallback ranker runs. |
| `LLM_REASONING_EFFORT` | `low` | Sent only when the model id contains `gpt-oss`. |
| `LLM_MAX_COMPLETION_TOKENS` | `512` | Ceiling for one completion, including reasoning tokens. The client asks for less when the restaurant count is small. |
| `CANDIDATE_CAP` | `20` | Maximum filtered rows kept before the prompt slices to `limit`. |
| `BUDGET_LOW_MAX` | `500` | Inclusive cost-for-two ceiling for `low`. Must match the value used to build the parquet file. |
| `BUDGET_MEDIUM_MAX` | `1500` | Inclusive cost-for-two ceiling for `medium`. Must be greater than `BUDGET_LOW_MAX` and must match the parquet build. |
| `DATA_PATH` | `data/restaurants.parquet` | Cleaned table, resolved from the project root when the path is relative. |

`.env.example` also notes the Groq free-tier figures it was written against for this model: 30 requests per minute, 1,000 requests per day, 8,000 tokens per minute, and 200,000 tokens per day. One recommendation is one chat completion. Those figures are comments in the example file, not a quota check inside the app.

`PORT` is not a setting in `app/config.py`. The Docker command binds Uvicorn to `${PORT:-8000}` because hosts such as Render and Railway set `PORT`.

`architecture.md` and `implementation-plan.md` still show an OpenAI example base URL and `gpt-4o-mini`. The running defaults are the Groq URL and `openai/gpt-oss-20b` in `app/config.py`.

## 11. Deployment

`deployment-plan.md` is the deployment write-up. The image definition that is actually in the repo is `Dockerfile`.

### Container

The image is multi-stage, both stages `python:3.12-slim`.

1. The build stage installs `requirements.txt`, copies `app/` and `scripts/`, and runs `python scripts/prepare_data.py`. That step needs network access to Hugging Face. Build arguments `BUDGET_LOW_MAX` and `BUDGET_MEDIUM_MAX` default to 500 and 1500. The runtime budget variables must stay the same as the values used for that build.
2. The runtime stage installs the same requirements, copies `app/` and `frontend/`, and copies `data/restaurants.parquet` from the build stage.
3. The process is one Uvicorn worker:

```bash
uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}
```

`.dockerignore` excludes `.venv`, `__pycache__`, bytecode, `.env`, `.git`, `tests`, and the stitch design folder and zip. The parquet file is produced in the build stage, so it does not need to be in git.

Local image check, from the project root, after `.env` exists:

```bash
docker build -t restaurant-recommendation .
docker run --rm -p 8000:8000 --env-file .env restaurant-recommendation
```

Then open `http://127.0.0.1:8000/health` and confirm `"status": "ok"` and `"table_loaded": true`.

### Render, as written in the deployment plan

1. Create a Web Service using the Docker runtime and `./Dockerfile`.
2. Use one instance. The plan says extra workers would each load a copy of the table and share one Groq quota.
3. Set every variable in the table above in the host environment. Mark `LLM_API_KEY` as a secret. Set `BUDGET_LOW_MAX=500` and `BUDGET_MEDIUM_MAX=1500` unless the image was built with other ceilings.
4. Health check path: `/health`. The plan notes that this route returns HTTP 200 even when the table failed to load, so a green check means the process is listening. Read the JSON and confirm `table_loaded` is true.
5. Keep the platform proxy timeout at or above 30 seconds so a 20-second model call can finish or fall back inside the request.

The same image can be run on Railway or Fly.io by setting the same variables and binding the public HTTP port to `PORT`. The plan’s Fly.io note uses internal port 8000.

### Wiring already in the frontend and CORS

`frontend/index.html` sets `API_ORIGIN` to `https://zomato-production-58bcc328.up.railway.app`. Requests from a `*.vercel.app` host go to that origin. Any other host, including local Uvicorn, uses relative URLs.

`app/main.py` allows credential-less CORS from `https://zomato-frontend-taupe.vercel.app` and from origins matching `https://*.vercel.app`, for `GET`, `POST`, and `OPTIONS`, with the `Content-Type` header.

Commit `8bc31c5` records that this Vercel-to-Railway connection was added so the hosted page can load recommendations. This README does not assert that those URLs are up at the time of reading.

### Smoke checks from the deployment plan

Replace `BASE` with the service URL:

```bash
curl -sS "$BASE/health"
curl -sS "$BASE/filters"
curl -sS -X POST "$BASE/recommendations" \
  -H "Content-Type: application/json" \
  -d "{\"location\":\"Banashankari\",\"budget\":\"medium\",\"cuisine\":\"North Indian\",\"min_rating\":3.5,\"limit\":5}"
curl -sS -o /dev/null -w "%{http_code}\n" "$BASE/"
```

The plan’s pass criteria are: `/health` has `table_loaded` true and a positive `row_count`; `/filters` has locations, cuisines, and the three budgets; `/recommendations` returns HTTP 200 and between 1 and 5 cards when that location and cuisine exist; `/` returns HTTP 200. `used_fallback` is false when Groq answers, and true when the key is empty. `GET /cuisines/top?cuisine=Chinese&limit=10` is also listed as an HTTP 200 check.

Use a location and cuisine that `GET /filters` actually returns if `Banashankari` or `North Indian` is absent.

### Operating constraints from the deployment plan

- Rebuild the image when the cleaner or the budget ceilings change. Runtime edits do not rewrite `budget_band`.
- The process does not write data after startup.
- Rotate `LLM_API_KEY` in the Groq console, update the host secret, and restart. The key is read at process start.
- A public URL can spend the Groq quota. The plan says a class demo can leave the URL unlisted, or leave the key empty so every request uses the fallback ranker.
- Rollback is redeploying the previous image and the previous env values. There is no database migration.

## Missing submission requirements

These items were requested for the course README and are not satisfied by the repository. They are omitted above rather than filled in with invented material.

1. **Prompt version history.** There is no versioned prompt, no changelog, and no recorded explanation of what changed, why, or what impact the change had. Git contains one revision of `app/prompt.py`. Design documents describe a different prompt, but they are not a version history.

2. **A defined handler for unrelated user requests.** Recommendation count limits, filter rules, id checks, and soft-preference grounding are implemented and described in [Scope and limits](#5-scope-and-limits). The app does not detect an unrelated request (for example a question that is not about choosing a restaurant) and does not return a refusal for it. Off-topic text is only possible inside `additional_preferences`, and that field is forwarded to the model when it is non-empty and within 300 characters.

`eval.md` also leaves its gate scores and explanation-quality scores blank. This README does not fill that table.
