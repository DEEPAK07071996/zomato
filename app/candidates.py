"""Hard filters and the capped restaurant shortlist."""

from __future__ import annotations

from dataclasses import dataclass

from app.data_store import RestaurantStore

ALL_LOCATIONS_LABEL = "All locations"
_ALL_LOCATION_KEYS = {"all", "all locations"}


@dataclass(frozen=True)
class CandidateSelection:
    shortlist: list[dict]
    match_count: int
    failed_filter: str | None
    canonical_location: str | None


def select_candidates(
    store: RestaurantStore,
    *,
    location: str,
    budget: str,
    cuisine: str,
    min_rating: float,
    cap: int,
    expand_to: int | None = None,
) -> CandidateSelection:
    if location.strip().casefold() in _ALL_LOCATION_KEYS:
        return _select_all_locations(store, budget, cuisine, min_rating, cap)

    canonical = store.canonical_location(location)
    if canonical is None:
        return CandidateSelection([], 0, "location", None)

    key = location.strip().casefold()
    located = [
        row
        for row in store.rows
        if row["location_key"] == key or row["listed_city_key"] == key
    ]
    if not located:
        return CandidateSelection([], 0, "location", canonical)

    needle = cuisine.casefold()

    def cuisine_ok(row: dict) -> bool:
        return any(needle in token.casefold() for token in row["cuisines"])

    budgeted = [row for row in located if row["budget_band"] == budget]
    cuisined = [row for row in budgeted if cuisine_ok(row)] if budgeted else []
    exact = [row for row in cuisined if row["rating"] >= min_rating]
    if not exact:
        if not budgeted:
            failed = "budget"
        elif not cuisined:
            failed = "cuisine"
        else:
            failed = "minimum rating"
        if expand_to is None:
            return CandidateSelection([], 0, failed, canonical)
    else:
        failed = None

    if expand_to is None or len(exact) >= expand_to:
        ordered = sorted(exact, key=_sort_key)
        return CandidateSelection(ordered[:cap], len(exact), None, canonical)

    shortlist = _fill_options(located, exact, budget, cuisine_ok, min_rating, cap)
    if not shortlist:
        return CandidateSelection([], 0, failed or "location", canonical)
    return CandidateSelection(shortlist, len(exact), None, canonical)


def select_top_cuisine(
    store: RestaurantStore,
    cuisine: str,
    limit: int,
) -> CandidateSelection:
    """Highest-rated matches for one cuisine across every Bangalore area."""
    needle = cuisine.casefold()

    def cuisine_ok(row: dict) -> bool:
        return any(needle in token.casefold() for token in row["cuisines"])

    matched = [row for row in store.rows if cuisine_ok(row)]
    if not matched:
        return CandidateSelection([], 0, "cuisine", ALL_LOCATIONS_LABEL)

    ordered = sorted(matched, key=_sort_key)
    shortlist = [_citywide(row) for row in ordered[:limit]]
    return CandidateSelection(shortlist, len(matched), None, ALL_LOCATIONS_LABEL)


def _select_all_locations(
    store: RestaurantStore,
    budget: str,
    cuisine: str,
    min_rating: float,
    cap: int,
) -> CandidateSelection:
    """Cuisine matches from every area, so each result can name where to go."""
    needle = cuisine.casefold()

    def cuisine_ok(row: dict) -> bool:
        return any(needle in token.casefold() for token in row["cuisines"])

    budgeted = [row for row in store.rows if row["budget_band"] == budget]
    cuisined = [row for row in budgeted if cuisine_ok(row)] if budgeted else []
    exact = [row for row in cuisined if row["rating"] >= min_rating]
    if not exact:
        if not budgeted:
            failed = "budget"
        elif not cuisined:
            failed = "cuisine"
        else:
            failed = "minimum rating"
        return CandidateSelection([], 0, failed, ALL_LOCATIONS_LABEL)

    ordered = sorted(exact, key=_sort_key)
    shortlist = [_citywide(row) for row in _spread_by_location(ordered, cap)]
    return CandidateSelection(shortlist, len(exact), None, ALL_LOCATIONS_LABEL)


def _spread_by_location(ordered: list[dict], cap: int) -> list[dict]:
    """Lead with the best restaurant in each area, then more matches by rating."""
    first: list[dict] = []
    rest: list[dict] = []
    seen: set[str] = set()
    for row in ordered:
        key = row["location_key"] or row["id"]
        if key in seen:
            rest.append(row)
            continue
        seen.add(key)
        first.append(row)
    return (first + rest)[:cap]


def _citywide(row: dict) -> dict:
    copy = _tagged(row, "exact")
    copy["citywide"] = True
    return copy


def _sort_key(row: dict) -> tuple[float, int, str]:
    return (-row["rating"], -row["votes"], row["id"])


def _fill_options(
    located: list[dict],
    exact: list[dict],
    budget: str,
    cuisine_ok,
    min_rating: float,
    cap: int,
) -> list[dict]:
    """Keep exact matches first, then other restaurants in the same location."""
    chosen = [_tagged(row, "exact") for row in sorted(exact, key=_sort_key)]
    seen = {row["id"] for row in chosen}
    tiers = (
        lambda row: cuisine_ok(row) and row["budget_band"] == budget,
        lambda row: row["budget_band"] == budget and row["rating"] >= min_rating,
        lambda row: cuisine_ok(row) and row["rating"] >= min_rating,
        lambda row: row["budget_band"] == budget,
        lambda row: row["rating"] >= min_rating,
        lambda row: True,
    )
    for pred in tiers:
        extras = [row for row in located if row["id"] not in seen and pred(row)]
        extras.sort(key=_sort_key)
        for row in extras:
            chosen.append(_tagged(row, "alternative"))
            seen.add(row["id"])
            if len(chosen) >= cap:
                return chosen
    return chosen


def _tagged(row: dict, kind: str) -> dict:
    copy = dict(row)
    copy["match_kind"] = kind
    return copy
