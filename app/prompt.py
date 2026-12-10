"""Compact ranking prompt sized for an 8K token-per-minute budget."""

from __future__ import annotations

import json
import re

from app.config import settings
from app.schemas import RecommendationRequest

_NAME_LIMIT = 64
_CUISINE_LIMIT = 80
_TYPE_LIMIT = 40
_DISH_LIMIT = 48
_REVIEW_LIMIT = 96

_SYSTEM_MESSAGE = """\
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
"""


def build_messages(
    request: RecommendationRequest,
    rows: list[dict],
    *,
    canonical_location: str,
) -> list[dict[str, str]]:
    # The shortlist can be larger than the page. Only the rows we will show go to the model.
    shown = rows[: request.limit]
    preferences = request.additional_preferences
    payload = {
        "location": canonical_location,
        "budget": request.budget,
        "cost_for_two": _budget_rule(request.budget),
        "cuisine": request.cuisine,
        "min_rating": request.min_rating,
        "limit": len(shown),
    }
    if preferences:
        payload["prefs"] = preferences
    restaurants = [_candidate(row, preferences) for row in shown]
    user = (
        f"Return {len(shown)}.\n"
        "Preferences:\n"
        f"{json.dumps(payload, ensure_ascii=False, separators=(',', ':'))}\n"
        "Restaurants:\n"
        f"{json.dumps(restaurants, ensure_ascii=False, separators=(',', ':'))}"
    )
    return [
        {"role": "system", "content": _SYSTEM_MESSAGE},
        {"role": "user", "content": user},
    ]


def _budget_rule(budget: str) -> str:
    low = settings.budget_low_max
    medium = settings.budget_medium_max
    if budget == "low":
        return f"<={low}"
    if budget == "medium":
        return f"{low + 1}-{medium}"
    return f">{medium}"


def _candidate(row: dict, preferences: str | None) -> dict:
    cuisines = row.get("cuisines") or []
    cuisine_text = ", ".join(cuisines) if isinstance(cuisines, list) else str(cuisines)
    candidate = {
        "id": row["id"],
        "name": _clip(row.get("name"), _NAME_LIMIT),
        "cuisines": _clip(cuisine_text, _CUISINE_LIMIT),
        "cost": row["cost_for_two"],
        "rating": row["rating"],
    }
    if row.get("citywide") and row.get("location"):
        candidate["place"] = _clip(row.get("location"), _TYPE_LIMIT)
    if preferences:
        for key, source, limit in (
            ("type", "rest_type", _TYPE_LIMIT),
            ("order", "online_order", 8),
            ("book", "book_table", 8),
            ("dishes", "dish_liked", _DISH_LIMIT),
            ("review", "review_snippet", _REVIEW_LIMIT),
        ):
            text = _clip(row.get(source), limit, preferences if key in {"type", "dishes", "review"} else None)
            if text:
                candidate[key] = text
    if row.get("match_kind") == "alternative":
        candidate["alt"] = 1
    return candidate


def _clip(value: object, limit: int, focus: str | None = None) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if len(text) <= limit:
        return text
    if focus:
        lowered = text.casefold()
        for part in re.split(r"[,;]", focus):
            needle = part.strip().casefold()
            if len(needle) < 4:
                continue
            index = lowered.find(needle)
            if index < 0:
                continue
            start = max(0, index - 24)
            return text[start : start + limit].strip()
    return text[:limit]
