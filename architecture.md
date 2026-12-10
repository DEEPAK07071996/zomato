# Architecture

## AI-Powered Restaurant Recommendation System

This document describes how to build the service defined in [problemStatement.md](problemStatement.md): filter a real Zomato restaurant dataset against user preferences, then use a Large Language Model (LLM) to rank the remaining options and explain each suggestion.

The LLM never invents restaurants or overwrites factual fields. Structured filters select candidates from the dataset. The model only ranks those candidates and writes the explanation and optional summary. Displayed name, cuisine, rating, and cost always come from the dataset.

---

## 1. Architectural principles

1. **Ground recommendations in data.** Every restaurant shown to the user must exist in the filtered candidate set. The model returns restaurant IDs, not free-text names that the UI trusts.
2. **Separate hard constraints from soft preferences.** Location, budget, cuisine, and minimum rating are applied in code. Phrases such as “family-friendly” or “quick service” are interpreted by the LLM using restaurant attributes and review text.
3. **Keep the prompt small.** The full catalog is too large to send to a model. Filter first, then send a capped shortlist.
4. **Validate model output.** Parse the response as JSON, drop unknown IDs, and fall back to a deterministic ranking if the model call fails.
5. **Prepare data once.** Clean the Hugging Face dataset at startup (or via an offline script) and serve recommendations from the cleaned table.

---

## 2. System context

```mermaid
flowchart LR
    User[User] --> UI[Web UI]
    UI --> API[Recommendation API]
    API --> Filter[Filter and rank candidates]
    Filter --> Store[(Cleaned restaurant table)]
    API --> LLM[LLM provider]
    LLM --> API
    API --> UI
    HF[Hugging Face dataset] --> Ingest[Ingestion and preprocessing]
    Ingest --> Store
```

| Actor | Responsibility |
| --- | --- |
| User | Enters location, budget, cuisine, minimum rating, and optional free-text preferences |
| Web UI | Collects input, calls the API, and renders the top recommendations |
| Recommendation API | Validates input, runs filters, builds the prompt, calls the LLM, and returns a stable response |
| Restaurant table | Holds cleaned rows used for filtering and for factual display fields |
| LLM provider | Ranks the shortlist and writes explanations. It does not query the dataset itself |
| Ingestion | Downloads the Hugging Face dataset, cleans fields, and writes the table the API reads |

---

## 3. Recommended stack

The design is a small two-tier app. A Python API owns data and the model call. A browser UI owns input and display.

| Layer | Choice | Why |
| --- | --- | --- |
| API | FastAPI | Typed request and response models, simple JSON endpoints, async HTTP to the LLM |
| Data processing | `datasets` + pandas | Loads `ManikaSaini/zomato-restaurant-recommendation` and cleans messy columns |
| Runtime store | Parquet file loaded into memory | The catalog fits in memory. No database is required for this milestone |
| LLM | Any chat model with JSON output (OpenAI-compatible API) | Provider stays behind one client so the key and model name come from environment variables |
| UI | Single-page frontend (React or plain HTML + fetch) | One form and one results list match the required output |
| Config | `.env` | API key, model name, budget thresholds, and candidate cap stay out of source code |

Streamlit is an acceptable substitute for the separate UI if the goal is a single Python process. The API boundary below still applies: filtering, prompting, and response validation should live in modules the UI calls, not inside widget callbacks.

---

## 4. Logical components

```mermaid
flowchart TB
    subgraph client [Client]
        Form[Preference form]
        Results[Results view]
    end

    subgraph api [Application]
        Routes[HTTP routes]
        Validator[Input validation]
        Engine[Recommendation service]
        Candidate[Candidate selector]
        Prompt[Prompt builder]
        Parser[Response parser]
        Fallback[Deterministic fallback]
    end

    subgraph data [Data]
        Raw[Raw Hugging Face rows]
        Clean[Cleaned table]
    end

    subgraph model [Model]
        Chat[Chat completion]
    end

    Form --> Routes --> Validator --> Engine
    Engine --> Candidate
    Candidate --> Clean
    Engine --> Prompt --> Chat
    Chat --> Parser --> Engine
    Parser -->|invalid or timeout| Fallback
    Engine --> Results
    Raw --> Clean
```

### 4.1 Ingestion and preprocessing

Runs once before the API serves traffic (startup or a `scripts/prepare_data.py` step).

Source: [ManikaSaini/zomato-restaurant-recommendation](https://huggingface.co/datasets/ManikaSaini/zomato-restaurant-recommendation).

Keep these source columns when present:

| Source field | Clean field | Notes |
| --- | --- | --- |
| `name` | `name` | Drop rows with an empty name |
| `location` | `location` | Neighborhood, for example Banashankari. This dataset is Bangalore-heavy, so location options must come from the data, not from a hardcoded city list |
| `listed_in(city)` | `listed_city` | Broader area. Used as a secondary location match |
| `cuisines` | `cuisines` | Split the comma-separated string into a list |
| `approx_cost(for two people)` | `cost_for_two` | Strip commas and parse to a number. Drop rows that do not parse |
| `rate` | `rating` | Parse values such as `4.1/5`. Treat `NEW`, `-`, and blanks as missing and exclude them from rating filters |
| `votes` | `votes` | Integer, used to break ties when capping the shortlist |
| `rest_type` | `rest_type` | Helps the model judge casual vs. fine dining |
| `dish_liked` | `dish_liked` | Short text the model can mention |
| `online_order` | `online_order` | Yes/No |
| `book_table` | `book_table` | Yes/No |
| `reviews_list` | `review_snippet` | Keep a short excerpt only. Full review dumps will overflow the prompt |

Derived fields:

| Field | Rule |
| --- | --- |
| `id` | Stable string, for example row index after dedupe. The LLM must echo this id |
| `budget_band` | `low` if `cost_for_two` ≤ 500, `medium` if ≤ 1,500, otherwise `high`. Thresholds live in config because they are INR-oriented and dataset-specific |
| `search_text` | Lowercased join of name, cuisines, rest type, dishes, and location for optional keyword checks |

Deduplicate on `name` + `location` + `cost_for_two`, keeping the row with the most votes. Write `data/restaurants.parquet`.

### 4.2 Input validation

The API accepts:

| Field | Type | Required | Rule |
| --- | --- | --- | --- |
| `location` | string | yes | Case-insensitive match against known `location` or `listed_city` values |
| `budget` | enum | yes | `low`, `medium`, or `high` |
| `cuisine` | string | yes | Case-insensitive substring match against any cuisine token |
| `min_rating` | number | yes | Inclusive lower bound, from 0 to 5 |
| `additional_preferences` | string | no | Free text passed only to the LLM, max length about 300 characters |
| `limit` | integer | no | How many recommendations to return. Default 5, max 8 |

Reject unknown budget values and out-of-range ratings with HTTP 422. If `location` or `cuisine` matches nothing, return HTTP 200 with an empty list and a message that names the filter which eliminated every row. Do not call the LLM in that case.

Expose `GET /filters` so the UI can populate location and cuisine controls from distinct values in the cleaned table.

### 4.3 Candidate selector

Hard filters, applied in order:

1. Location equals `location` or `listed_city` (case-insensitive).
2. `budget_band` equals the requested budget.
3. At least one cuisine token contains the requested cuisine.
4. `rating` ≥ `min_rating`.

Then sort by `rating` descending, then `votes` descending, and keep at most `CANDIDATE_CAP` rows (default 20). This cap is the only set the prompt may mention.

If the cap is hit, the response metadata should say the model ranked a shortlist, not the entire city.

### 4.4 Prompt builder

Send a system message and one user message.

System message:

- Recommend only from the supplied restaurants.
- Return JSON that matches the schema below.
- Use each restaurant’s `id` exactly. Do not add restaurants.
- Write a short explanation that cites the user’s budget, cuisine, rating, and any additional preferences.
- If additional preferences cannot be verified from the attributes, say so instead of inventing amenities.

User message:

- The preference object.
- A compact JSON array of candidates: `id`, `name`, `location`, `cuisines`, `cost_for_two`, `rating`, `votes`, `rest_type`, `online_order`, `book_table`, `dish_liked`, `review_snippet`.

Expected model JSON:

```json
{
  "summary": "One or two sentences comparing the top options.",
  "recommendations": [
    {
      "id": "r-1042",
      "rank": 1,
      "explanation": "Why this place fits the stated preferences."
    }
  ]
}
```

Ask for at most `limit` items, already ordered by `rank`.

### 4.5 Response parser and fallback

1. Parse the model text as JSON. If the provider wraps it in markdown fences, strip one fence pair and parse again.
2. Keep items whose `id` is in the candidate set. Discard the rest.
3. Sort by `rank`. Truncate to `limit`.
4. Join each id back to the cleaned row. The explanation is the only model-authored field shown on the card.
5. If the call times out, returns invalid JSON, or yields zero valid ids, rank the same candidates by rating and votes and set `explanation` to a factual sentence built from cuisine, rating, and cost. Set `summary` to a note that explanations used the fallback ranker.

### 4.6 Results view

Each card shows:

- Restaurant name
- Cuisine list
- Rating
- Estimated cost for two (the dataset’s cost field; label it as cost for two so it is not confused with a per-person price)
- AI-generated explanation

Above the list, show the optional summary. If there are no matches, show which filters were applied and do not render empty cards.

---

## 5. Request lifecycle

```mermaid
sequenceDiagram
    actor User
    participant UI
    participant API
    participant Selector
    participant LLM

    User->>UI: Submit preferences
    UI->>API: POST /recommendations
    API->>API: Validate body
    API->>Selector: Filter and cap candidates
    alt No candidates
        API-->>UI: 200 empty list and message
    else Shortlist ready
        API->>LLM: Prompt with ids and attributes
        LLM-->>API: JSON ranks and explanations
        API->>API: Validate ids and join facts
        API-->>UI: Summary plus cards
    end
    UI-->>User: Render name, cuisine, rating, cost, explanation
```

---

## 6. API

### `GET /health`

Returns process status and whether the cleaned table is loaded, including row count.

### `GET /filters`

```json
{
  "locations": ["Banashankari", "Koramangala"],
  "cuisines": ["Chinese", "Italian", "North Indian"],
  "budgets": ["low", "medium", "high"],
  "rating_min": 0,
  "rating_max": 5
}
```

Locations and cuisines are sorted unique values from the cleaned table. Cap cuisine chips in the UI if the list is long, and keep a text field for the typed cuisine.

### `POST /recommendations`

Request:

```json
{
  "location": "Koramangala",
  "budget": "medium",
  "cuisine": "Chinese",
  "min_rating": 4.0,
  "additional_preferences": "family-friendly, quick service",
  "limit": 5
}
```

Match `location` after trim and case-fold against known `location` and `listed_city` values from `GET /filters`. If nothing matches, return an empty list and name the failed filter. Do not substitute a nearby neighborhood.

Response:

```json
{
  "summary": "These mid-range Chinese restaurants in Koramangala are all rated 4.0 or higher. The first two mention quick service in recent reviews.",
  "applied_filters": {
    "location": "Koramangala",
    "budget": "medium",
    "cuisine": "Chinese",
    "min_rating": 4.0
  },
  "candidate_count": 20,
  "used_fallback": false,
  "recommendations": [
    {
      "id": "r-1042",
      "name": "Example Restaurant",
      "cuisines": ["Chinese", "Thai"],
      "rating": 4.3,
      "votes": 820,
      "cost_for_two": 800,
      "budget_band": "medium",
      "location": "Koramangala",
      "explanation": "Rated 4.3 with a medium cost for two, and the menu is primarily Chinese. Review snippets mention fast service."
    }
  ]
}
```

`name`, `cuisines`, `rating`, `votes`, `cost_for_two`, `budget_band`, and `location` are copied from the table. `explanation` and `summary` come from the model or the fallback.

---

## 7. Module layout

```text
MILESTONE-1-ZOMATO/
  problemStatement.md
  architecture.md
  .env.example
  requirements.txt
  data/
    restaurants.parquet      # generated, not hand-edited
  scripts/
    prepare_data.py          # download, clean, dedupe, write parquet
  app/
    main.py                  # FastAPI app and routes
    config.py                # env: API key, model, thresholds, cap
    schemas.py               # request and response models
    data_store.py            # load parquet, filter lookups
    candidates.py            # hard filters and shortlist
    prompt.py                # system and user messages
    llm_client.py            # chat call and timeout
    recommender.py           # orchestrate select, prompt, parse, fallback
  frontend/
    index.html               # form, fetch, result cards
    styles.css
```

`recommender.py` is the only module routes should call for a recommendation. That keeps prompt text and HTTP details out of the route handler.

---

## 8. Configuration

| Variable | Purpose | Example |
| --- | --- | --- |
| `LLM_BASE_URL` | OpenAI-compatible endpoint | `https://api.openai.com/v1` |
| `LLM_API_KEY` | Secret. Never commit | |
| `LLM_MODEL` | Chat model id | `gpt-4o-mini` |
| `LLM_TIMEOUT_SECONDS` | When to use the fallback | `20` |
| `CANDIDATE_CAP` | Max rows in the prompt | `20` |
| `BUDGET_LOW_MAX` | Inclusive max cost for `low` | `500` |
| `BUDGET_MEDIUM_MAX` | Inclusive max cost for `medium` | `1500` |
| `DATA_PATH` | Cleaned table | `data/restaurants.parquet` |

Document the variables in `.env.example` with empty secrets.

---

## 9. Failure behavior

| Situation | Behavior |
| --- | --- |
| Dataset file missing | API starts in a not-ready state. `/health` reports it. Recommendation routes return 503 and tell the operator to run preparation |
| Filter matches nothing | 200 with `recommendations: []` and a short `summary` explaining the empty result. No LLM call |
| LLM timeout, HTTP error, or invalid JSON | Deterministic fallback. `used_fallback: true` |
| LLM returns an id that was not in the shortlist | Drop that item |
| LLM returns fewer items than `limit` | Return what was valid. Do not pad with invented restaurants |
| Additional preferences present but unsupported by fields | Explanation may say the catalog cannot confirm that preference |

Log the model latency and whether fallback ran. Do not log the API key or full review text.

---

## 10. UI behavior

One screen is enough.

1. On load, call `GET /filters` and fill the location list. Cuisine can be a text input with suggestions from the cuisine list.
2. Budget is a three-way control: low, medium, high. Show the configured cost ranges next to the labels.
3. Minimum rating is a numeric input or slider from 0 to 5, step 0.1, default 4.0.
4. Additional preferences is an optional text area.
5. Submit calls `POST /recommendations` and disables the button until the response returns.
6. Render the summary, then cards in returned order. Each card shows name, cuisine, rating, cost for two, and explanation.
7. Show an inline error if the API is unavailable. Show the empty-state summary when the list is empty.

---

## 11. Build order

1. **Prepare data.** Download the dataset, implement cleaning and budget bands, and write parquet. Print row counts before and after drops so bad `rate` and `cost` values are visible.
2. **Filter API without the LLM.** `POST /recommendations` returns the shortlist ranked by rating and votes, with a template explanation. This proves location, budget, cuisine, and rating filters.
3. **Add the LLM client and parser.** Swap template explanations for model explanations. Keep the same response schema and the fallback path.
4. **Add the UI.** Wire the form to `/filters` and `/recommendations` and render the five required fields plus the summary.
5. **Check edge cases.** Unknown location, cuisine with zero matches, minimum rating of 5, empty additional preferences, and a forced LLM failure (bad API key) that still returns cards via fallback.

---

## 12. What this design leaves out

These are unnecessary for the milestone workflow (filter, then prompt, then explain):

- Vector search or a retrieval database
- User accounts, saved searches, or order placement
- Training or fine-tuning a model
- Live calls to Zomato

A later iteration can add embedding search for vague queries (“quiet place for a birthday”). The first version should stay on explicit filters plus a shortlist prompt so every card remains traceable to a dataset row.
