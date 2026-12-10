# Edge Cases

Corner cases for the restaurant recommendation service. Expected behavior comes from [architecture.md](architecture.md) and [implementation-plan.md](implementation-plan.md).

Use this as the checklist for Phase 5. A case passes only when the observable result matches the expected behavior below. Facts on a card (name, cuisine, rating, cost for two, location, budget band, votes) always come from the cleaned table. The model may supply only `summary` and `explanation`.

---

## 1. Data preparation

Source: `ManikaSaini/zomato-restaurant-recommendation`, written to `data/restaurants.parquet` by `scripts/prepare_data.py`.

| ID | Scenario | Expected behavior |
| --- | --- | --- |
| D1 | A source column listed in the architecture is missing | Stop with a clear error. Do not write a partial parquet file |
| D2 | Dataset download fails | Stop with a clear error. Do not replace an existing good parquet file with an empty one |
| D3 | `name` is empty or whitespace | Drop the row. Count it in the "missing name" drop total |
| D4 | `approx_cost(for two people)` is `1,200` | Store `cost_for_two` as `1200` |
| D5 | Cost is blank or not numeric after commas are removed | Drop the row. Count it as a bad cost |
| D6 | `rate` is `4.1/5` | Store `rating` as `4.1` |
| D7 | `rate` is `NEW`, `-`, or blank | Drop the row. Count it as a bad rating |
| D8 | `votes` is missing | Store `0`. Keep the row if name, cost, and rating are valid |
| D9 | `cuisines` is `"Chinese, North Indian"` | Store `["Chinese", "North Indian"]` with surrounding spaces removed |
| D10 | `reviews_list` is very long | Store only a short `review_snippet` (a few hundred characters). The full review dump never enters the prompt or the logs |
| D11 | Two rows share `name`, `location`, and `cost_for_two` | Keep the row with more `votes`. Count the removed row as a duplicate |
| D12 | Those two rows also tie on `votes` | Keep one row. The choice must be stable across reruns |
| D13 | Cost equals `BUDGET_LOW_MAX` (default 500) | `budget_band` is `low` (inclusive bound) |
| D14 | Cost is one above `BUDGET_LOW_MAX` (default 501) | `budget_band` is `medium` |
| D15 | Cost equals `BUDGET_MEDIUM_MAX` (default 1500) | `budget_band` is `medium` (inclusive bound) |
| D16 | Cost is one above `BUDGET_MEDIUM_MAX` (default 1501) | `budget_band` is `high` |
| D17 | Script is run a second time on the same source data | Final row count matches the first run. The same source row keeps the same `id` |
| D18 | Location values | Stored as neighborhoods from the data. The problem-statement examples "Delhi" and "Bangalore" are not inserted as locations if they are not in the dataset |
| D19 | Drop reporting | The script prints raw count, drops for missing name, bad cost, bad rating, and duplicates, then the final count and the count per budget band |

---

## 2. Startup, health, and configuration

| ID | Scenario | Expected behavior |
| --- | --- | --- |
| S1 | Process starts before `data/restaurants.parquet` exists | The process stays up. `GET /health` reports the table is not loaded. Import does not crash |
| S2 | `GET /filters` or `POST /recommendations` while the file is missing | HTTP 503. The body tells the operator to run `scripts/prepare_data.py` |
| S3 | Parquet file is present at startup | `GET /health` reports ready and includes the loaded row count |
| S4 | `DATA_PATH` points at a missing path | Same as S1 and S2 |
| S5 | `LLM_API_KEY` is empty at startup | The API still starts. The key is required only when a non-empty shortlist is sent to the model |
| S6 | `.env` is absent and defaults apply | Budget caps, candidate cap, timeout, and data path match `.env.example` |
| S7 | `BUDGET_LOW_MAX` is greater than or equal to `BUDGET_MEDIUM_MAX` | Bands would overlap. Refuse to start, or refuse to prepare data, with a message that names both settings |
| S8 | Secrets | `.env` is never committed. Logs never include `LLM_API_KEY` or the full review text |

---

## 3. Request validation

`POST /recommendations` fields: `location`, `budget`, `cuisine`, `min_rating`, optional `additional_preferences`, optional `limit`.

| ID | Scenario | Expected behavior |
| --- | --- | --- |
| V1 | `budget` is not `low`, `medium`, or `high` (for example `ultra`) | HTTP 422. No filter pass and no model call |
| V2 | `min_rating` is below 0 or above 5 (for example `-0.1` or `6`) | HTTP 422 |
| V3 | `min_rating` is exactly `0` or exactly `5` | Accepted. `5` returns only rows rated 5, or an empty list if none survive the other filters |
| V4 | `min_rating` is missing, or `location` / `cuisine` / `budget` is missing | HTTP 422 |
| V5 | `location` or `cuisine` is empty or whitespace | HTTP 422. An empty cuisine must not be treated as a substring of every cuisine token |
| V6 | `additional_preferences` is omitted or an empty string | HTTP 200 when the other fields are valid. Explanations must not invent a soft preference |
| V7 | `additional_preferences` is longer than 300 characters | HTTP 422 |
| V8 | `limit` is omitted | Treat as 5. Return at most 5 cards |
| V9 | `limit` is `8` | Return at most 8 cards, and never more than the shortlist |
| V10 | `limit` is `0`, negative, or greater than 8 | HTTP 422 |
| V11 | Extra JSON fields | Ignore them. They must not change filters or be trusted as restaurant facts |

---

## 4. Filtering and the shortlist

Filters run in this order: location, budget band, cuisine, then minimum rating. Location and cuisine are trimmed and case-folded. Cuisine uses substring match against tokens.

| ID | Scenario | Expected behavior |
| --- | --- | --- |
| F1 | Location matches a neighborhood regardless of case, including surrounding spaces (`" koramangala "`) | The match is that neighborhood. `applied_filters.location` is the canonical value from the table |
| F2 | Location matches `listed_city` but not the neighborhood column | Rows in that listed city pass the location filter |
| F3 | Location is a near miss (`Banashankala` vs `Banashankari`) or a different neighborhood | HTTP 200, `recommendations: []`. Summary names the location filter. No nearby neighborhood is substituted. No model call |
| F4 | Location is a city name from the problem statement that is not in the table (for example `Delhi` when the data has only Bangalore neighborhoods) | Same as F3 |
| F5 | Cuisine matches a token regardless of case (`chinese` vs `Chinese`) | The row passes the cuisine filter |
| F6 | Cuisine is a substring of a longer token (`Indian` inside `North Indian`) | The row passes. This is the specified substring rule, so the result can be broader than one exact cuisine label |
| F7 | Cuisine matches no token | HTTP 200, empty list. Summary names the cuisine filter. No model call, even if `LLM_API_KEY` is empty or invalid |
| F8 | A restaurant has several cuisines and one token matches | The row is eligible. The card lists the cuisines from the table, not only the matched token |
| F9 | Budget band does not match | The row is excluded. If every row dies at this filter, the empty summary names the budget filter |
| F10 | `rating` equals `min_rating` | The row is kept (inclusive bound) |
| F11 | `rating` is below `min_rating` | The row is excluded. `min_rating` of 5 keeps only 5.0 |
| F12 | Several filters would fail | Summary names the first filter in the pipeline that removed every remaining row |
| F13 | Matches are fewer than `limit` and fewer than `CANDIDATE_CAP` | Return every match. Do not pad the list |
| F14 | Matches are more than `CANDIDATE_CAP` (default 20) | Sort by `rating` descending, then `votes` descending, and send only the cap to the model. The response must say this is a shortlist, not every match in the city. `candidate_count` is the capped size actually ranked |
| F15 | Two candidates tie on rating | The one with more votes ranks higher before the cap is applied |
| F16 | Two candidates tie on rating and votes | Order is stable from run to run |
| F17 | `limit` is smaller than the shortlist | Return `limit` cards, chosen from the ranked shortlist |
| F18 | A valid request such as a real location, `medium`, `Chinese`, and `min_rating` 4 | HTTP 200. Every card satisfies location, budget band, cuisine, and rating. Card count is between 1 and `limit` when matches exist |

---

## 5. LLM ranking, parsing, and fallback

The model sees only the capped shortlist. `recommender.py` is the only module the route calls.

| ID | Scenario | Expected behavior |
| --- | --- | --- |
| L1 | Shortlist is empty | Return the empty HTTP 200 from F3 or F7. Do not call the model |
| L2 | Model returns the expected JSON and every `id` is in the shortlist | `used_fallback` is `false`. Cards follow model `rank`, truncated to `limit`. Explanations mention the user's cuisine, budget, or rating |
| L3 | Model output is wrapped in one markdown fence | Strip that fence, parse the JSON, and continue as L2 |
| L4 | Model output is not JSON, even after stripping one fence | Fallback. `used_fallback` is `true`. Summary says the fallback ranker was used |
| L5 | Call exceeds `LLM_TIMEOUT_SECONDS`, the provider returns an HTTP error, the network is down, or the API key is wrong | Same fallback as L4. Cards still return, ranked by rating then votes |
| L6 | Every returned `id` is outside the shortlist, or the recommendations array is empty | Same fallback as L4. Zero valid ids is a failed ranking |
| L7 | Some ids are valid and some are not | Drop the unknown ids. Keep the valid ones. Do not fall back if at least one valid id remains |
| L8 | Valid items are fewer than `limit` | Return only those items. Do not invent restaurants to fill `limit` |
| L9 | Model returns more items than `limit` | Truncate to `limit` after sorting by `rank` |
| L10 | The same `id` appears twice | Keep one card for that id |
| L11 | Model writes a different name, rating, or cost inside the explanation | The card's factual fields still come from the joined row. Explanation text cannot overwrite them |
| L12 | `additional_preferences` asks for something the columns cannot show (for example "rooftop pool") | The explanation must not state that amenity as fact. It may say the catalog cannot confirm it |
| L13 | `additional_preferences` is omitted | Ranking still works. Explanations do not invent a soft preference |
| L14 | Shortlist was capped | Metadata or summary says ranking used the top candidates, not the whole city |
| L15 | Fallback explanation text | A factual sentence built from cuisine, rating, and cost for two. `used_fallback` is `true` |
| L16 | Logging | Log model latency and whether fallback ran. Do not log the API key or the full review text |

Fallback ordering is the same sort as the shortlist: rating descending, then votes descending, then the stable tie break from F16.

---

## 6. UI

One screen. The browser displays the API result. It does not filter or call the model itself.

| ID | Scenario | Expected behavior |
| --- | --- | --- |
| U1 | `GET /health` says the table is not loaded | Show that message and disable submit |
| U2 | Page load with a loaded table | Location options come from `GET /filters`. They are not a hardcoded Delhi/Bangalore list |
| U3 | Cuisine list is long | Cuisine stays a text input with suggestions. The page does not render one button per cuisine |
| U4 | Budget control | Only low, medium, and high. Labels show the configured ranges (default ≤ 500, ≤ 1,500, above 1,500) |
| U5 | Minimum rating control | Range 0 to 5, step 0.1, default 4.0. The user cannot submit a value outside 0 to 5 |
| U6 | Successful response | Summary first, then cards in returned order. Each card shows name, cuisine, rating, cost for two, and explanation. The cost label says cost for two |
| U7 | `recommendations` is empty | Show the summary. Do not render blank cards |
| U8 | Request returns 422, 503, or the network fails | Show the error inline. Keep or clear the previous results, and use that same choice for every error |
| U9 | User submits again while a request is in flight | The button stays disabled until the current request finishes |
| U10 | `used_fallback` is `true` | Cards still render. The summary tells the user the fallback ranker supplied the explanations |

---

## 7. Cases that are in scope to reject, not to solve

These show up if someone treats the problem-statement examples too loosely. The expected behavior is refusal or an empty result, not a smarter match.

| ID | Scenario | Expected behavior |
| --- | --- | --- |
| X1 | Fuzzy location correction | Do not switch the user to a different neighborhood |
| X2 | A request for embeddings, accounts, ordering, fine-tuning, or a live Zomato call | Out of scope for this milestone. Do not add them to pass an edge case |
| X3 | The model recommends a restaurant that was not in the shortlist | Drop that item (L7). If nothing valid remains, use fallback (L6) |
| X4 | The UI computes its own ranking | Display server order only |

---

## 8. Phase 5 walkthrough

Run these in order after Phases 0–4. They cover the handover table in the implementation plan.

1. Rename or remove the parquet file. Confirm S1 and S2. Restore the file and confirm S3.
2. `POST` an unknown location. Confirm F3.
3. `POST` a cuisine that matches nothing, with an empty or bad API key. Confirm F7 and L1 (empty summary, not a fallback ranking).
4. `POST` `min_rating: 5` for a real location and budget. Confirm V3 and F11.
5. `POST` `min_rating: 6` and `budget: "ultra"`. Confirm V1 and V2.
6. `POST` without `additional_preferences`, then with `"rooftop pool"`. Confirm V6, L12, and L13.
7. `POST` with `limit` omitted and with `limit: 8`. Confirm V8 and V9.
8. Force a model reply that includes one unknown id and one shortlist id. Confirm L7.
9. Force a model reply with fewer valid ids than `limit`. Confirm L8.
10. Use a bad API key, or set a 1-second timeout against an unreachable base URL. Confirm L5 and U10.
11. Run `scripts/prepare_data.py` twice. Confirm D17.
12. In the browser, submit a real preference, then an unknown cuisine, then double-click submit. Confirm U6, U7, and U9.
