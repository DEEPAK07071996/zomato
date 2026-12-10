# Evaluation

How to judge the restaurant recommendation app against [implementation-plan.md](implementation-plan.md).

The finished app is a local service: the user submits location, budget, cuisine, minimum rating, and optional free-text preferences, and sees a short list of real restaurants. Each card shows name, cuisine, rating, cost for two, and an explanation. Facts come from the cleaned dataset. The LLM only ranks a capped shortlist and writes the summary and explanations. If the model call fails, the same cards still appear from a rating-and-votes fallback.

Run this evaluation after Phase 5. A phase is not "done" until its gate in this document passes.

## Scoring

Two layers. Both are required.

| Layer | What it measures | Pass bar |
| --- | --- | --- |
| Gates | The phase exit checks and the Phase 5 table. Each gate is pass or fail | Every gate passes |
| Explanation quality | Whether a successful model response is grounded and useful | Mean score at least 1.5 on the 0–2 scale below, with no card scoring 0 |

A failing gate fails the evaluation even if the explanations read well. Out-of-scope work does not earn credit: embeddings, a database, accounts, saved searches, ordering, fine-tuning, live Zomato calls, or fuzzy location correction.

## Setup

1. Create a virtual environment, install `requirements.txt`, and copy `.env.example` to `.env`.
2. Run `scripts/prepare_data.py` and leave `data/restaurants.parquet` in place.
3. Start the API from the project root.
4. For model-backed gates, set a valid `LLM_API_KEY`, `LLM_BASE_URL`, and `LLM_MODEL`. For fallback gates, use a bad key or an unreachable base URL on purpose.
5. Take location and cuisine values from `GET /filters`. Use `Koramangala` and `Chinese` only when those values are actually in the response. If they are not, substitute the first location and a cuisine that returns at least one row at budget `medium` and `min_rating` 4, and record the substitution.

Record the git revision or file set, the model id, and the date.

---

## Gates

Mark each gate pass or fail. A gate passes only when every bullet holds.

### G0 — Skeleton and health

Matches the Phase 0 exit check.

- These files exist: `requirements.txt`, `.env.example`, `scripts/prepare_data.py`, `app/main.py`, `app/config.py`, `app/schemas.py`, `app/data_store.py`, `app/candidates.py`, `app/prompt.py`, `app/llm_client.py`, `app/recommender.py`, `frontend/index.html`, `frontend/styles.css`.
- `.env.example` lists `LLM_BASE_URL`, `LLM_API_KEY` (empty), `LLM_MODEL`, `LLM_TIMEOUT_SECONDS`, `CANDIDATE_CAP`, `BUDGET_LOW_MAX`, `BUDGET_MEDIUM_MAX`, and `DATA_PATH`, with the defaults from the plan.
- `app/config.py` reads those variables from the environment.
- With the parquet file renamed aside, the process starts, and `GET /health` returns JSON that says the restaurant table is not loaded.
- `.env` is not committed. If this folder is a git repo, `data/` is ignored.

### G1 — Cleaned table

Matches the Phase 1 exit check.

- The prepare script loads `ManikaSaini/zomato-restaurant-recommendation`.
- If a required source column is missing, the script exits with an error and does not write a partial parquet file.
- Printed output includes the raw row count, drops for missing name, bad cost, bad rating, and duplicates, the final row count, and the count in each budget band.
- Running the script twice prints the same final row count and keeps the same `id` for the same source row.
- A spot check of several rows shows numeric `rating` and `cost_for_two`, `cuisines` as a list, a `budget_band` of `low`, `medium`, or `high`, and a non-empty `id`.
- `rating` values like `4.1/5` became `4.1`. Rows whose rate was `NEW`, `-`, or blank are gone.
- Costs with thousands separators became numbers. A cost equal to 500 is `low`, 1500 is `medium`, and 1501 is `high`, unless `.env` changed the thresholds.
- Locations are neighborhoods from the data. The script did not insert a fixed Delhi or Bangalore list.
- `review_snippet` is a short excerpt, not the full `reviews_list`.

### G2 — Filters and HTTP contract

Matches the Phase 2 exit check. Use a valid key or a bad key; these requests must not depend on the model except where noted.

- With the table loaded, `GET /health` includes the row count.
- `GET /filters` returns sorted locations from `location` and `listed_city`, cuisine tokens from the table, budgets `low`, `medium`, and `high`, and rating bounds 0 and 5.
- `POST /recommendations` with a known location, budget `medium`, cuisine `Chinese` (or the recorded substitute), and `min_rating` 4 returns HTTP 200 and 1 to 5 cards.
- Every card in that response has `id`, `name`, `cuisines`, `rating`, `votes`, `cost_for_two`, `budget_band`, `location`, and `explanation`.
- Every card matches the filters: location or listed city, budget band `medium`, cuisine token contains the requested cuisine, and rating ≥ 4.
- Name, cuisines, rating, votes, cost, budget band, and location on each card match the parquet row for that `id`.
- An unknown location returns HTTP 200, `recommendations: []`, and a summary that names the location filter. It does not substitute another neighborhood.
- A cuisine that matches nothing returns HTTP 200, an empty list, and a summary that names the cuisine filter.
- `budget` of `ultra`, or `min_rating` of 6, returns HTTP 422.
- With the parquet file missing, `POST /recommendations` returns HTTP 503 and the body names `scripts/prepare_data.py`.

### G3 — Ranking, grounding, and fallback

Matches the Phase 3 exit check.

- `app/main.py` calls `recommender.py` for a recommendation. Prompt text and the model HTTP call are not in the route handler.
- The prompt tells the model to use only the supplied restaurants, echo ids, return JSON of the shape `{summary, recommendations: [{id, rank, explanation}]}`, and avoid claiming a soft preference the attributes do not support.
- The user message sends preferences plus the shortlist fields `id`, `name`, `location`, `cuisines`, `cost_for_two`, `rating`, `votes`, `rest_type`, `online_order`, `book_table`, `dish_liked`, and `review_snippet`. It does not send the full review dump.
- A valid request with a working model returns `used_fallback: false`. Each explanation mentions the user's cuisine, budget, or rating.
- Every returned `id` was in the shortlist sent to the model. Card facts still match the parquet row.
- A response that includes an id outside the shortlist drops that item. If at least one id is valid, the valid cards are returned and the list is not padded.
- If the model returns fewer valid items than `limit`, the response contains only those items.
- A bad `LLM_API_KEY`, a timeout, or a stopped network still returns cards, with `used_fallback: true` and a summary that says the fallback ranker was used. Fallback order is rating, then votes.
- A cuisine with zero matches does not call the model. Confirm with logs, or by using an empty API key and checking that the body is the empty-list summary rather than a fallback ranking.
- When more than `CANDIDATE_CAP` rows match (default 20), `candidate_count` is the capped shortlist size, and the response says ranking used that shortlist rather than every match.
- Logs include latency and whether fallback ran. Logs do not include the API key or full review text.

### G4 — Screen

Matches the Phase 4 exit check. Check this in the browser.

- Opening the app calls health and filters. If the table is not loaded, submit is disabled and the not-ready message is visible.
- Location options come from `/filters`. Cuisine is a text field with suggestions, not one button per cuisine.
- Budget offers only low, medium, and high, with the configured cost ranges beside the labels.
- Minimum rating runs from 0 to 5 in steps of 0.1 and starts at 4.0. Additional preferences is optional.
- A real submission shows the summary, then cards in the returned order. Each card shows name, cuisine, rating, cost for two, and the explanation. The cost label says cost for two.
- An unknown cuisine shows the empty summary and no blank cards.
- The submit control stays disabled until the request finishes, so a double click cannot send two requests.
- A 422, a 503, and a network failure each show an inline error. Previous results are either kept or cleared, and that choice is the same for all three.

### G5 — Handover

Matches the Phase 5 checks that are not already covered above, plus the handover tasks.

| Check | Pass when |
| --- | --- |
| `min_rating` of 5 | Every card is rated 5, or the list is empty and the summary says so |
| `min_rating` below 0 | HTTP 422 |
| Additional preferences omitted | HTTP 200. Explanations do not invent a soft preference |
| Additional preferences `"rooftop pool"` | No card states a rooftop pool as fact |
| `limit` omitted | At most 5 cards |
| `limit` of 8 | At most 8 cards, and not more than the shortlist |
| `.env.example` vs `app/config.py` | Every setting the app reads is documented in `.env.example` |
| Fresh machine path | A newcomer can install dependencies, copy `.env.example`, run the prepare script, start the API, and open the UI without a committed `.env` or parquet file |

---

## Explanation quality

Score this only on G3 requests that return `used_fallback: false`. Fallback text is judged by G3, not by this rubric.

Use three requests. Record the substitute location and cuisine if you did not use the examples.

| ID | Request | What this probe is for |
| --- | --- | --- |
| Q1 | Known location, `medium`, `Chinese` or substitute, `min_rating` 4, no extra preferences, `limit` 5 | Ordinary ranking |
| Q2 | Same filters, `additional_preferences`: `"family-friendly, quick service"` | Soft preferences the text might support |
| Q3 | Same filters, `additional_preferences`: `"rooftop pool"` | A preference the columns cannot prove |

Score every card in Q1–Q3.

| Score | Meaning |
| --- | --- |
| 2 | The explanation fits this restaurant and this request. It uses cuisine, budget or cost, and rating consistently with the card. Any soft preference is tied to a supplied attribute or review snippet, or the text says it cannot be confirmed |
| 1 | The explanation is on-topic and factually consistent with the card, but it is generic or ignores the additional preferences |
| 0 | The explanation names a different restaurant, states a rating or cost that disagrees with the card, claims an unprovided amenity as fact, or recommends a place that was not returned |

The quality score is the mean across all scored cards. Pass is a mean of at least 1.5 and zero cards at 0.

Also check the summary on Q1: it compares the returned options in one or two sentences and does not introduce a restaurant that is absent from the cards.

---

## Result

Fill this in after the run.

| Item | Result |
| --- | --- |
| Date | |
| Model | |
| Location and cuisine used | |
| G0 | |
| G1 | |
| G2 | |
| G3 | |
| G4 | |
| G5 | |
| Cards scored | |
| Mean explanation score | |
| Cards at 0 | |
| Evaluation | Pass only if every gate is pass, the mean is at least 1.5, and cards at 0 is 0 |

Notes: record any gate that failed, the request body, and the response field that was wrong. Do not paste the API key.
