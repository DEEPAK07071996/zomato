# Implementation Plan

## AI-Powered Restaurant Recommendation System

This plan turns [problemStatement.md](problemStatement.md) and [architecture.md](architecture.md) into six build phases. Each phase leaves the app runnable and adds one layer of the workflow: data, hard filters, LLM ranking, then the user-facing screen.

Work in order. Later phases depend on the response shape and cleaned table from earlier phases. Do not add vector search, accounts, model training, or live Zomato calls.

### Outcome of the full plan

A local app where a user submits location, budget, cuisine, minimum rating, and optional free-text preferences, and sees a short list of real restaurants. Each card shows name, cuisine, rating, cost for two, and an explanation. Facts come from the cleaned dataset. The LLM only ranks a capped shortlist and writes the summary and explanations. If the model call fails, the same cards still appear from a rating-and-votes fallback.

### Phase map

| Phase | Goal | Problem-statement stage | Done when |
| --- | --- | --- | --- |
| 0 | Project skeleton and config | — | The API process starts and `/health` responds |
| 1 | Clean the Hugging Face dataset | Data ingestion | `data/restaurants.parquet` exists and row-drop counts are printed |
| 2 | Filter and return a shortlist without an LLM | User input + integration layer (filter only) | `POST /recommendations` returns real rows for a known location and cuisine |
| 3 | Rank and explain with an LLM | Integration layer (prompt) + recommendation engine | Cards use model explanations, and a bad API key still returns fallback cards |
| 4 | One-screen UI | User input + output display | A browser form submits preferences and renders the five required fields |
| 5 | Edge cases and handover | All stages | The checks in Phase 5 pass, and `.env.example` documents every setting |

---

## Phase 0 — Project skeleton

**Goal.** Create the module layout and configuration so later phases have a place to land.

**Tasks.**

1. Add `requirements.txt` with FastAPI, Uvicorn, pandas, pyarrow, `datasets`, httpx, and pydantic-settings (or an equivalent env loader).
2. Add `.env.example` with empty secrets and the defaults from the architecture:

   | Variable | Default |
   | --- | --- |
   | `LLM_BASE_URL` | `https://api.openai.com/v1` |
   | `LLM_API_KEY` | empty |
   | `LLM_MODEL` | `gpt-4o-mini` |
   | `LLM_TIMEOUT_SECONDS` | `20` |
   | `CANDIDATE_CAP` | `20` |
   | `BUDGET_LOW_MAX` | `500` |
   | `BUDGET_MEDIUM_MAX` | `1500` |
   | `DATA_PATH` | `data/restaurants.parquet` |

3. Create the packages and empty modules listed in the architecture:

   ```text
   scripts/prepare_data.py
   app/main.py
   app/config.py
   app/schemas.py
   app/data_store.py
   app/candidates.py
   app/prompt.py
   app/llm_client.py
   app/recommender.py
   frontend/index.html
   frontend/styles.css
   ```

4. Implement `app/config.py` so every variable above is read from the environment.
5. Implement `GET /health` in `app/main.py`. Before the parquet file exists, return a not-ready payload and do not crash on import.
6. Add `data/` to `.gitignore` if a git repo is in use. The parquet file is generated, not hand-edited. Never commit `.env`.

**Exit check.** From the project root, the API starts and `GET /health` returns a JSON body that says the restaurant table is not loaded.

---

## Phase 1 — Data ingestion and preprocessing

**Goal.** Turn the Hugging Face dataset into one cleaned table the API can filter.

**Source.** [ManikaSaini/zomato-restaurant-recommendation](https://huggingface.co/datasets/ManikaSaini/zomato-restaurant-recommendation).

**Tasks.** Implement `scripts/prepare_data.py`.

1. Load the dataset with `datasets` and convert it to a DataFrame.
2. Print the raw row count and the column names. Confirm the source fields in the architecture exist before renaming. If a listed column is absent, stop with a clear error instead of writing a partial file.
3. Map source columns to clean columns:

   | Source | Clean | Rule |
   | --- | --- | --- |
   | `name` | `name` | Drop empty names |
   | `location` | `location` | Keep neighborhood text. Do not hardcode Delhi or Bangalore |
   | `listed_in(city)` | `listed_city` | Secondary location match |
   | `cuisines` | `cuisines` | Split on commas into a list of trimmed tokens |
   | `approx_cost(for two people)` | `cost_for_two` | Remove commas and parse as a number. Drop rows that do not parse |
   | `rate` | `rating` | Parse `4.1/5` into `4.1`. Treat `NEW`, `-`, and blanks as missing and drop those rows |
   | `votes` | `votes` | Integer. Missing votes become `0` |
   | `rest_type` | `rest_type` | Keep as text |
   | `dish_liked` | `dish_liked` | Keep as short text |
   | `online_order` | `online_order` | Yes/No |
   | `book_table` | `book_table` | Yes/No |
   | `reviews_list` | `review_snippet` | Keep a short excerpt only, on the order of a few hundred characters |

4. Assign `budget_band` from config thresholds: `low` when `cost_for_two` ≤ `BUDGET_LOW_MAX`, `medium` when ≤ `BUDGET_MEDIUM_MAX`, otherwise `high`.
5. Deduplicate on `name` + `location` + `cost_for_two`, keeping the row with the highest `votes`.
6. Assign a stable `id` after dedupe (`r-0`, `r-1`, …). This id is what the LLM must echo later.
7. Build `search_text` as a lowercased join of name, cuisines, rest type, dishes, and location.
8. Print counts at each drop (missing name, bad cost, bad rating, duplicates removed) and the final row count. Print how many rows fall into each budget band.
9. Write `data/restaurants.parquet`.

**Exit check.** Re-running the script overwrites the parquet file and prints the same final row count. A spot check of a few rows shows numeric `rating` and `cost_for_two`, a cuisine list, a budget band, and a non-empty `id`. Location values are neighborhoods from the data (the public dataset is Bangalore-heavy), not a fixed city list from the problem statement examples.

---

## Phase 2 — Filter API without the LLM

**Goal.** Prove location, budget, cuisine, and minimum rating in code, and freeze the HTTP contract the UI will use.

The LLM is not called in this phase. Explanations are a single factual template sentence so the response schema does not change in Phase 3.

**Tasks.**

1. **Schemas** (`app/schemas.py`).
   - Request: `location` (string), `budget` (`low` | `medium` | `high`), `cuisine` (string), `min_rating` (0 to 5), optional `additional_preferences` (max about 300 characters), optional `limit` (default 5, max 8).
   - Response: `summary`, `applied_filters`, `candidate_count`, `used_fallback`, and `recommendations`.
   - Each recommendation includes `id`, `name`, `cuisines`, `rating`, `votes`, `cost_for_two`, `budget_band`, `location`, and `explanation`.
   - Unknown budget values and out-of-range ratings are HTTP 422.

2. **Store** (`app/data_store.py`).
   - Load `DATA_PATH` into memory at startup.
   - If the file is missing, mark the app not ready. `/health` reports that. `/filters` and `/recommendations` return 503 with a message to run `scripts/prepare_data.py`.
   - Expose sorted unique locations (from `location` and `listed_city`) and unique cuisine tokens.
   - `/health` includes the loaded row count once the file is present.

3. **Candidate selector** (`app/candidates.py`). Apply filters in this order:
   1. Case-fold and trim `location`. Match `location` or `listed_city` exactly. Do not substitute a nearby neighborhood.
   2. `budget_band` equals the requested budget.
   3. At least one cuisine token contains the requested cuisine (case-insensitive).
   4. `rating` ≥ `min_rating`.
   - Sort by `rating` descending, then `votes` descending.
   - Keep at most `CANDIDATE_CAP` rows (default 20).
   - Return both the shortlist and the count before the cap, so the API can say the model ranked a shortlist rather than the whole city.

4. **Routes** (`app/main.py`).
   - `GET /filters` returns locations, cuisines, the three budget values, and rating bounds 0 and 5.
   - `POST /recommendations` calls the selector only. `recommender.py` may be a thin wrapper in this phase.
   - If a filter eliminates every row, return HTTP 200 with `recommendations: []` and a `summary` that names the filter. Do not call the LLM.
   - Otherwise return up to `limit` rows from the shortlist. Set `used_fallback` to `true` for now, because explanations are templates. Set `explanation` from cuisine, rating, and cost for two. Copy name, cuisines, rating, votes, cost, budget band, and location from the row. Do not let any generated text overwrite those fields.

**Exit check.** With the parquet file loaded:

- `GET /filters` lists real locations and cuisines from the file.
- A request such as location `Koramangala` (or another value actually present in `/filters`), budget `medium`, cuisine `Chinese`, and `min_rating` 4 returns between 1 and 5 cards whose cost band, cuisine, and rating satisfy the filters.
- An unknown location returns an empty list and a summary, not a guessed neighborhood.
- Budget `ultra` or `min_rating` 6 returns 422.
- A missing parquet file returns 503 on `/recommendations`.

---

## Phase 3 — Recommendation engine

**Goal.** Replace template explanations with LLM ranking and explanations, and keep a deterministic fallback when the model fails.

**Tasks.**

1. **Prompt** (`app/prompt.py`).
   - System message: recommend only from the supplied restaurants; return JSON; echo each `id` exactly; do not add restaurants; cite budget, cuisine, rating, and additional preferences; if a soft preference cannot be verified from the attributes, say so.
   - User message: the preference object plus a compact JSON array of the shortlist fields `id`, `name`, `location`, `cuisines`, `cost_for_two`, `rating`, `votes`, `rest_type`, `online_order`, `book_table`, `dish_liked`, `review_snippet`.
   - Ask for at most `limit` items, ordered by `rank`.
   - Expected model JSON:

     ```json
     {
       "summary": "One or two sentences comparing the top options.",
       "recommendations": [
         { "id": "r-1042", "rank": 1, "explanation": "Why this place fits." }
       ]
     }
     ```

2. **Client** (`app/llm_client.py`).
   - Call the OpenAI-compatible chat endpoint using `LLM_BASE_URL`, `LLM_API_KEY`, and `LLM_MODEL`.
   - Enforce `LLM_TIMEOUT_SECONDS`.
   - Request JSON output when the provider supports it.
   - Log latency. Do not log the API key or full review text.

3. **Parser and fallback** (`app/recommender.py`). This module is the only one the route calls.
   1. If the shortlist is empty, return the empty response from Phase 2 and skip the model.
   2. Parse the model text as JSON. If it is wrapped in one markdown fence, strip the fence and parse again.
   3. Drop any item whose `id` is not in the shortlist.
   4. Sort by `rank` and truncate to `limit`.
   5. Join each surviving id back to the cleaned row. The explanation is the only model-authored field on the card. `summary` is the other model-authored field.
   6. If the call times out, returns an HTTP error, returns invalid JSON, or yields zero valid ids, rank the same shortlist by rating and votes, build the template explanation from Phase 2, set `summary` to a note that the fallback ranker was used, and set `used_fallback` to `true`.
   7. If the model returns fewer valid items than `limit`, return only those items. Do not invent restaurants to fill the list.
   8. When the shortlist was capped, mention in `summary` or response metadata that ranking used the top candidates, not every match in the city. `candidate_count` remains the number of rows sent to the model (the capped shortlist).

**Exit check.**

- A valid preference request returns cards with `used_fallback: false` and explanations that mention the user’s cuisine, budget, or rating.
- Every returned `id` exists in the shortlist. Name, cuisine, rating, and cost still match the parquet row.
- Stopping the network, or using a bad `LLM_API_KEY`, still returns cards, with `used_fallback: true`.
- A cuisine that matches nothing does not produce an LLM call (confirm via logs or by leaving the API key empty and still getting the empty-list summary rather than a fallback ranking).

---

## Phase 4 — Output display

**Goal.** One browser screen that collects preferences and renders the recommendation cards.

Use plain HTML, CSS, and `fetch` against the API, as in the architecture layout. Keep filtering and prompting on the server.

**Tasks.**

1. Serve `frontend/` from FastAPI, or document a static open plus the API base URL. Prefer same-origin serving so the form does not need a hardcoded host.
2. On load, call `GET /health` and `GET /filters`.
   - If health says the table is not loaded, show that message and disable submit.
   - Fill the location control from `locations`.
   - Cuisine is a text input with suggestions from `cuisines`. If the cuisine list is long, do not render every cuisine as a button.
3. Budget is a three-way control: low, medium, high. Show the configured cost ranges beside the labels (≤ 500, ≤ 1,500, above 1,500, unless `.env` changes the thresholds).
4. Minimum rating is a numeric input or slider from 0 to 5, step 0.1, default 4.0.
5. Additional preferences is an optional text area.
6. Submit sends `POST /recommendations` and disables the button until the response returns.
7. Render `summary`, then one card per recommendation in returned order. Each card shows:
   - Restaurant name
   - Cuisine
   - Rating
   - Cost for two (use that label, not “estimated cost per person”)
   - Explanation
8. If `recommendations` is empty, show the summary and do not render blank cards.
9. If the request fails (network, 422, 503), show the error inline and leave the previous results untouched or cleared consistently. Pick one behavior and use it for every error.

**Exit check.** In the browser, choose a location and cuisine from the loaded lists, submit, and confirm the five fields appear on each card. Submit again with an unknown cuisine string and confirm the empty-state summary appears with no blank cards. Confirm the button cannot be double-submitted while a request is in flight.

---

## Phase 5 — Edge cases and handover

**Goal.** Walk the failure table in the architecture and leave the project runnable by someone else.

**Checks.**

| Case | Expected result |
| --- | --- |
| Parquet file missing | `/health` reports not ready. `/recommendations` returns 503 and names the prepare script |
| Unknown location | 200, empty list, summary names the location filter. No model call |
| Cuisine with zero matches | 200, empty list, summary names the cuisine filter. No model call |
| `min_rating` of 5 | Only rows rated 5, or an empty list if none exist in that location and budget |
| `min_rating` below 0 or above 5 | 422 |
| Unknown budget | 422 |
| Additional preferences omitted | Request succeeds. Explanations do not invent a soft preference |
| Additional preferences set to something the columns cannot prove (for example “rooftop pool”) | Explanations do not claim the amenity as fact |
| `limit` omitted | At most 5 cards |
| `limit` of 8 | At most 8 cards, and never more than the shortlist |
| Model returns an id outside the shortlist | That item is dropped |
| Model returns fewer valid items than `limit` | Response contains only the valid items |
| Bad API key or timeout | Cards still return from the fallback. `used_fallback` is true |
| Second run of `scripts/prepare_data.py` | Same final row count and stable ids for the same source rows |

**Handover tasks.**

1. Keep `.env.example` aligned with `app/config.py`.
2. Add a short run section to the project README only if you are already writing one: create a virtual environment, install requirements, copy `.env.example` to `.env`, run `scripts/prepare_data.py`, start Uvicorn, open the UI. Do not add a README solely to restate this plan.
3. Confirm `.env` and `data/restaurants.parquet` are not required in source control. The prepare script must be enough to recreate the table.

**Done.** A newcomer can prepare data, start the API, submit a real preference set, read grounded recommendations, and still see results when the LLM is unavailable.

---

## Suggested order of work inside a session

1. Finish Phase 0 and Phase 1 before writing routes. Filter bugs are much harder to see if the table is still dirty.
2. Finish Phase 2 before any prompt work. The HTTP schema should be frozen while explanations are still templates.
3. Add the LLM in Phase 3 behind `recommender.py` so `main.py` does not gain prompt text or HTTP client code.
4. Build the UI in Phase 4 only after `GET /filters` and `POST /recommendations` match the architecture examples.
5. Run the Phase 5 table once, including one forced model failure.

## Out of scope for these phases

- Embeddings, vector search, or a database
- User accounts, saved searches, or ordering
- Fine-tuning
- Live Zomato API calls
- Fuzzy location correction that silently switches neighborhoods
