"""Rank a filtered shortlist with the LLM, and fall back when that call fails."""

from __future__ import annotations

import json
import logging
import re

from app import llm_client
from app.candidates import select_candidates, select_top_cuisine
from app.config import settings
from app.data_store import RestaurantStore
from app.llm_client import LLMError
from app.prompt import build_messages
from app.schemas import (
    AppliedFilters,
    Recommendation,
    RecommendationRequest,
    RecommendationResponse,
)

logger = logging.getLogger(__name__)

_FENCE_RE = re.compile(r"^\s*```[^\n]*\n(.*)\n```\s*$", re.DOTALL)
_CAP_MARKERS = ("not every match", "top candidate", "shortlist")


def top_cuisine(store: RestaurantStore, cuisine: str, limit: int = 10) -> RecommendationResponse:
    """Rank one cuisine across Bangalore by rating, without the form filters."""
    selection = select_top_cuisine(store, cuisine, limit)
    applied = AppliedFilters(
        location=selection.canonical_location or "All locations",
        cuisine=cuisine,
        min_rating=0,
    )
    if selection.failed_filter is not None:
        response = RecommendationResponse(
            summary=f"No {cuisine} restaurants were found in Bangalore.",
            applied_filters=applied,
            candidate_count=0,
            used_fallback=True,
            recommendations=[],
        )
        _log(response, reason="cuisine_top_empty", latency_ms=None)
        return response

    rows = selection.shortlist
    cards = [_card(row, _explanation(row)) for row in rows]
    response = RecommendationResponse(
        summary=_top_cuisine_summary(cuisine, len(cards), selection.match_count),
        applied_filters=applied,
        candidate_count=selection.match_count,
        used_fallback=True,
        recommendations=cards,
    )
    _log(response, reason="cuisine_top", latency_ms=None)
    return response


def _top_cuisine_summary(cuisine: str, shown: int, match_count: int) -> str:
    noun = "restaurant" if shown == 1 else "restaurants"
    if match_count > shown:
        return f"Top {shown} {cuisine} {noun} in Bangalore, ranked by rating."
    return f"{shown} {cuisine} {noun} in Bangalore, ranked by rating."


def recommend(store: RestaurantStore, request: RecommendationRequest) -> RecommendationResponse:
    selection = select_candidates(
        store,
        location=request.location,
        budget=request.budget,
        cuisine=request.cuisine,
        min_rating=request.min_rating,
        cap=settings.candidate_cap,
        expand_to=request.limit if request.expand_results else None,
    )
    applied = AppliedFilters(
        location=selection.canonical_location or request.location,
        budget=request.budget,
        cuisine=request.cuisine,
        min_rating=request.min_rating,
    )
    if selection.failed_filter is not None:
        response = RecommendationResponse(
            summary=_failure_summary(selection.failed_filter, request, selection.canonical_location),
            applied_filters=applied,
            candidate_count=0,
            used_fallback=True,
            recommendations=[],
        )
        _log(response, reason="empty_shortlist", latency_ms=None)
        return response

    rows = selection.shortlist
    try:
        messages = build_messages(
            request,
            rows,
            canonical_location=selection.canonical_location or request.location,
        )
        completion = llm_client.complete(messages)
    except LLMError as exc:
        response = _fallback(applied, rows, selection.match_count, request.limit)
        _log(response, reason=exc.reason, latency_ms=exc.latency_ms)
        return response

    payload = _parse_model_payload(completion.content)
    cards = _ranked_cards(payload, rows, request.limit) if payload is not None else []
    if payload is None or not cards:
        response = _fallback(applied, rows, selection.match_count, request.limit)
        reason = "invalid_json" if payload is None else "no_valid_ids"
        _log(response, reason=reason, latency_ms=completion.latency_ms)
        return response

    by_id = {row["id"]: row for row in rows}
    cards = _ground_cards(cards, by_id, request.additional_preferences)
    if request.expand_results:
        cards = _fill_from_shortlist(cards, rows, request.limit)
    summary = _note_alternatives(
        _mention_cap(
            _ground_summary(
                _model_summary(payload),
                [by_id[card.id] for card in cards],
                request.additional_preferences,
            ),
            selection.match_count,
            len(rows),
        ),
        [by_id[card.id] for card in cards],
    )
    response = RecommendationResponse(
        summary=summary,
        applied_filters=applied,
        candidate_count=len(rows),
        used_fallback=False,
        recommendations=cards,
    )
    _log(response, reason="model", latency_ms=completion.latency_ms)
    return response


def _parse_model_payload(text: str) -> dict | None:
    parsed = _loads_object(text)
    if parsed is not None:
        return parsed
    fenced = _strip_one_fence(text)
    if fenced is None:
        return None
    return _loads_object(fenced)


def _loads_object(text: str) -> dict | None:
    try:
        value = json.loads(text.strip())
    except json.JSONDecodeError:
        return None
    if isinstance(value, dict):
        return value
    return None


def _strip_one_fence(text: str) -> str | None:
    match = _FENCE_RE.match(text.strip())
    if match is None:
        return None
    return match.group(1).strip()


def _ranked_cards(payload: dict, rows: list[dict], limit: int) -> list[Recommendation]:
    items = payload.get("recommendations")
    if not isinstance(items, list):
        return []
    by_id = {row["id"]: row for row in rows}
    ranked: list[tuple[tuple[int, float, int], dict, str]] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        raw_id = item.get("id")
        if not isinstance(raw_id, str):
            continue
        row = by_id.get(raw_id.strip())
        if row is None:
            continue
        explanation = item.get("explanation")
        if not isinstance(explanation, str) or not explanation.strip():
            continue
        ranked.append((_rank_key(item.get("rank"), index), row, explanation.strip()))
    ranked.sort(key=lambda entry: entry[0])
    cards: list[Recommendation] = []
    seen: set[str] = set()
    for _, row, explanation in ranked:
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        cards.append(_card(row, explanation))
        if len(cards) == limit:
            break
    return cards


def _rank_key(rank: object, index: int) -> tuple[int, float, int]:
    try:
        return (0, float(rank), index)
    except (TypeError, ValueError):
        return (1, 0.0, index)


def _model_summary(payload: dict) -> str:
    summary = payload.get("summary")
    if isinstance(summary, str) and summary.strip():
        return summary.strip()
    return "These restaurants were ranked from the supplied shortlist."


_SOFT_TERMS = (
    "family-friendly",
    "family friendly",
    "families",
    "family",
    "kid-friendly",
    "kids",
    "children",
    "romantic",
    "date night",
    "rooftop",
    "swimming pool",
    "pool",
    "quick service",
    "fast service",
    "pet-friendly",
    "pet friendly",
    "pets",
    "ambiance",
    "ambience",
    "cozy",
    "nightlife",
    "live music",
    "outdoor seating",
    "sea view",
    "valet",
    "parking",
    "buffet",
    "wifi",
    "wi-fi",
)
_STOP_TOKENS = {
    "with",
    "from",
    "that",
    "this",
    "have",
    "very",
    "good",
    "nice",
    "best",
    "food",
    "place",
    "and",
    "the",
    "for",
    "your",
    "into",
    "about",
}
_GENERIC_TOKENS = {"service", "friendly", "quick", "fast", "good", "nice", "best", "food", "place"}
_CONFIRM_PREFIX = "The catalog cannot confirm "
_HEDGE_RE = re.compile(
    r"cannot confirm|can not confirm|can't confirm|cannot verify|can't verify|"
    r"unable to (?:confirm|verify)|not confirmed|"
    r"does not (?:mention|confirm|list|have|include|offer)|"
    r"doesn't (?:mention|confirm|have|include|offer)|"
    r"do not (?:mention|confirm|list|have|include|offer)|"
    r"no (?:evidence|mention)|unverified|not listed|cannot be confirmed",
    re.IGNORECASE,
)
_POSITIVE_VERB_RE = re.compile(
    r"\b(?:has|have|had|with|feature|features|include|includes|offer|offers|"
    r"boast|boasts|provide|provides)\b",
    re.IGNORECASE,
)


def _ground_cards(
    cards: list[Recommendation],
    by_id: dict[str, dict],
    preferences: str | None,
) -> list[Recommendation]:
    grounded: list[Recommendation] = []
    for card in cards:
        row = by_id[card.id]
        explanation = _with_liked_dishes(
            _ground_text(
                card.explanation,
                [_attribute_text(row)],
                preferences,
                _explanation(row),
            ),
            row,
        )
        grounded.append(card.model_copy(update={"explanation": explanation}))
    return grounded


def _ground_summary(summary: str, rows: list[dict], preferences: str | None) -> str:
    return _ground_text(
        summary,
        [_attribute_text(row) for row in rows],
        preferences,
        "These restaurants were ranked for the requested filters.",
    )


def _ground_text(text: str, blobs: list[str], preferences: str | None, fallback: str) -> str:
    """Keep model text from stating a soft preference the catalog cannot support."""
    requested = _preference_phrases(preferences)
    unsupported = [
        phrase for phrase in requested if not any(_mentions(blob, phrase) for blob in blobs)
    ]
    kept: list[str] = []
    noted: set[str] = set()
    for sentence in _sentences(text):
        claimed = [phrase for phrase in unsupported if _states_as_fact(sentence, phrase)]
        if claimed:
            for phrase in claimed:
                if phrase not in noted:
                    kept.append(f"{_CONFIRM_PREFIX}{phrase.rstrip('.')}.")
                    noted.add(phrase)
            continue
        if _invents_unrequested(sentence, blobs, requested):
            continue
        kept.append(sentence)
    grounded = " ".join(part.strip() for part in kept if part.strip()).strip()
    if not grounded:
        return fallback
    if kept and all(part.startswith(_CONFIRM_PREFIX) for part in kept):
        return f"{grounded} {fallback}"
    return grounded


def _preference_phrases(preferences: str | None) -> list[str]:
    if not preferences:
        return []
    parts = [part.strip() for part in re.split(r"[,;]", preferences) if part.strip()]
    return parts


def _sentences(text: str) -> list[str]:
    compact = re.sub(r"\s+", " ", text).strip()
    if not compact:
        return []
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+", compact) if part.strip()]


def _states_as_fact(sentence: str, phrase: str) -> bool:
    if not _claims_phrase(sentence, phrase):
        return False
    if _HEDGE_RE.search(sentence) is None:
        return True
    normalized = _normalize(sentence)
    tokens = [token for token in _content_tokens(phrase) if token not in _GENERIC_TOKENS]
    if not tokens:
        tokens = _content_tokens(phrase)
    for token in tokens:
        match = re.search(rf"\b{re.escape(token)}\b", normalized)
        if match is None:
            continue
        window = normalized[max(0, match.start() - 48) : match.start()]
        if _POSITIVE_VERB_RE.search(window):
            return True
    return False


def _claims_phrase(sentence: str, phrase: str) -> bool:
    if _mentions(sentence, phrase):
        return True
    normalized = _normalize(sentence)
    for token in _content_tokens(phrase):
        if token in _GENERIC_TOKENS:
            continue
        if re.search(rf"\b{re.escape(token)}\b", normalized):
            return True
    return False


def _invents_unrequested(sentence: str, blobs: list[str], requested: list[str]) -> bool:
    for term in _SOFT_TERMS:
        if not _mentions(sentence, term):
            continue
        if any(_mentions(phrase, term) or _mentions(term, phrase) for phrase in requested):
            continue
        if any(_mentions(blob, term) for blob in blobs):
            continue
        return True
    return False


def _attribute_text(row: dict) -> str:
    cuisines = row.get("cuisines") or []
    cuisine_text = " ".join(cuisines) if isinstance(cuisines, list) else str(cuisines)
    parts = [
        row.get("name"),
        cuisine_text,
        row.get("rest_type"),
        row.get("dish_liked"),
        row.get("online_order"),
        row.get("book_table"),
        row.get("review_snippet"),
        row.get("location"),
    ]
    return " ".join(str(part) for part in parts if part)


def _mentions(text: str, phrase: str) -> bool:
    normalized = _normalize(text)
    needle = _normalize(phrase)
    if not needle:
        return False
    tokens = re.findall(r"[a-z0-9]+", needle)
    if len(tokens) == 1:
        return re.search(rf"\b{re.escape(tokens[0])}\b", normalized) is not None
    if needle in normalized:
        return True
    content = _content_tokens(phrase)
    if len(content) < 2:
        return False
    return all(re.search(rf"\b{re.escape(token)}\b", normalized) for token in content)


def _content_tokens(phrase: str) -> list[str]:
    return [
        token
        for token in re.findall(r"[a-z0-9]+", _normalize(phrase))
        if len(token) >= 4 and token not in _STOP_TOKENS
    ]


def _normalize(text: str) -> str:
    return re.sub(r"[\s\-]+", " ", text.casefold()).strip()


def _fill_from_shortlist(
    cards: list[Recommendation],
    rows: list[dict],
    limit: int,
) -> list[Recommendation]:
    """Add real shortlist restaurants when the model returned fewer than requested."""
    filled = list(cards)
    seen = {card.id for card in cards}
    for row in rows:
        if len(filled) >= limit:
            break
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        filled.append(_card(row, _explanation(row)))
    return filled


def _note_alternatives(summary: str, rows: list[dict]) -> str:
    alternatives = sum(1 for row in rows if row.get("match_kind") == "alternative")
    if alternatives == 0:
        return summary
    if len(rows) == alternatives:
        note = "No restaurant matched every filter, so these are other options in the same location."
    elif alternatives == 1:
        note = "One more restaurant is an additional option in the same location, so there is more than one choice."
    else:
        note = (
            f"{alternatives} more restaurants are additional options in the same location, "
            "so there is more than one choice."
        )
    return f"{summary.rstrip()} {note}"


def _mention_cap(summary: str, match_count: int, shortlist_count: int) -> str:
    if match_count <= shortlist_count:
        return summary
    if any(marker in summary.casefold() for marker in _CAP_MARKERS):
        return summary
    return (
        f"{summary.rstrip()} Ranking used the top {shortlist_count} candidates, "
        "not every match."
    )


def _fallback(
    applied: AppliedFilters,
    rows: list[dict],
    match_count: int,
    limit: int,
) -> RecommendationResponse:
    shown = rows[:limit]
    cards = [_card(row, _explanation(row)) for row in shown]
    return RecommendationResponse(
        summary=_note_alternatives(_fallback_summary(match_count, len(rows)), shown),
        applied_filters=applied,
        candidate_count=len(rows),
        used_fallback=True,
        recommendations=cards,
    )


def _card(row: dict, explanation: str) -> Recommendation:
    return Recommendation(
        id=row["id"],
        name=row["name"],
        cuisines=list(row["cuisines"]),
        rating=row["rating"],
        votes=row["votes"],
        cost_for_two=row["cost_for_two"],
        budget_band=row["budget_band"],
        location=row["location"],
        explanation=explanation,
        matches_filters=row.get("match_kind") != "alternative",
    )


def _explanation(row: dict) -> str:
    rating = f"{row['rating']:.1f}"
    cost = row["cost_for_two"]
    cuisines = ", ".join(row["cuisines"])
    lead = "Additional option in this location. " if row.get("match_kind") == "alternative" else ""
    where = ""
    if row.get("citywide") and row.get("location"):
        where = f" Go to {row['location']}."
    if cuisines:
        text = f"{lead}Serves {cuisines}. Rated {rating} with an estimated cost of {cost} for two.{where}"
    else:
        text = f"{lead}Rated {rating} with an estimated cost of {cost} for two.{where}"
    return _with_liked_dishes(text, row)


_LIKED_DISHES_RE = re.compile(r"dishes liked by people\s*:", re.IGNORECASE)


def _with_liked_dishes(explanation: str, row: dict) -> str:
    dishes = str(row.get("dish_liked") or "").strip().strip(".")
    text = explanation.strip()
    match = _LIKED_DISHES_RE.search(text)
    if match:
        lead = text[: match.start()].rstrip()
        rest = text[match.start() :].strip()
        if not lead:
            return rest
        return f"{lead}\n{rest}"
    if not dishes:
        return text
    if not text:
        return f"Dishes liked by people: {dishes}."
    return f"{text}\nDishes liked by people: {dishes}."


def _fallback_summary(match_count: int, shortlist_count: int) -> str:
    if match_count > shortlist_count:
        return (
            f"The fallback ranker was used. Ranked a shortlist of {shortlist_count} "
            "restaurants by rating and votes, not every match."
        )
    noun = "restaurant" if match_count == 1 else "restaurants"
    return (
        f"The fallback ranker was used. Ranked {match_count} matching {noun} by rating and votes."
    )


def _failure_summary(failed_filter: str, request: RecommendationRequest, canonical: str | None) -> str:
    if failed_filter == "location":
        return f"No restaurants match the location filter ({request.location})."
    if failed_filter == "budget":
        place = canonical or request.location
        return f"No restaurants match the budget filter ({request.budget}) for {place}."
    if failed_filter == "cuisine":
        return f"No restaurants match the cuisine filter ({request.cuisine})."
    return f"No restaurants match the minimum rating filter ({request.min_rating})."


def _log(response: RecommendationResponse, *, reason: str, latency_ms: int | None) -> None:
    logger.info(
        "recommendation fallback=%s latency_ms=%s candidate_count=%d returned=%d reason=%s",
        response.used_fallback,
        "none" if latency_ms is None else latency_ms,
        response.candidate_count,
        len(response.recommendations),
        reason,
    )
