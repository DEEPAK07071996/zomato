"""In-memory restaurant table loaded from the cleaned parquet file."""

from __future__ import annotations

from pathlib import Path

import pyarrow.parquet as pq

from app.config import settings

NOT_LOADED = "Restaurant table is not loaded"
LOADED = "Restaurant table is loaded"


def resolve_data_path(raw: str | None = None) -> Path:
    value = settings.data_path if raw is None else raw
    path = Path(value)
    if path.is_file():
        return path
    if not path.is_absolute():
        return Path(__file__).resolve().parents[1] / path
    return path


class RestaurantStore:
    def __init__(self) -> None:
        self.rows: list[dict] = []
        self.locations: list[str] = []
        self.cuisines: list[str] = []
        self._location_labels: dict[str, str] = {}
        self.ready = False
        self.detail = NOT_LOADED

    @property
    def row_count(self) -> int | None:
        if not self.ready:
            return None
        return len(self.rows)

    def canonical_location(self, location: str) -> str | None:
        return self._location_labels.get(location.strip().casefold())

    def load(self, path: Path | None = None) -> None:
        resolved = path if path is not None else resolve_data_path()
        self.rows = []
        self.locations = []
        self.cuisines = []
        self._location_labels = {}
        self.ready = False
        self.detail = NOT_LOADED
        if not resolved.is_file():
            return
        try:
            rows = [_normalize(row) for row in pq.read_table(resolved).to_pylist()]
        except Exception:
            return
        self.rows = rows
        self._location_labels = _location_labels(rows)
        self.locations = sorted(set(self._location_labels.values()), key=str.casefold)
        self.cuisines = _unique_cuisines(rows)
        self.ready = True
        self.detail = LOADED


def _normalize(row: dict) -> dict:
    location = _text(row.get("location"))
    listed_city = _text(row.get("listed_city"))
    return {
        "id": _text(row.get("id")),
        "name": _text(row.get("name")),
        "location": location,
        "location_key": location.casefold(),
        "listed_city": listed_city,
        "listed_city_key": listed_city.casefold(),
        "cuisines": _cuisine_tokens(row.get("cuisines")),
        "rating": float(row["rating"]),
        "votes": int(row["votes"]),
        "cost_for_two": int(row["cost_for_two"]),
        "budget_band": _text(row.get("budget_band")),
        "rest_type": _text(row.get("rest_type")),
        "online_order": _text(row.get("online_order")),
        "book_table": _text(row.get("book_table")),
        "dish_liked": _text(row.get("dish_liked")),
        "review_snippet": _text(row.get("review_snippet")),
    }


def _cuisine_tokens(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parts = value.split(",")
    else:
        parts = list(value)
    return [text for part in parts if (text := _text(part))]


def _text(value: object) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _location_labels(rows: list[dict]) -> dict[str, str]:
    counts: dict[str, dict[str, int]] = {}
    for row in rows:
        for text in (row["location"], row["listed_city"]):
            if not text:
                continue
            bucket = counts.setdefault(text.casefold(), {})
            bucket[text] = bucket.get(text, 0) + 1
    return {
        key: max(bucket, key=lambda spelling: (bucket[spelling], spelling.casefold()))
        for key, bucket in counts.items()
    }


def _unique_cuisines(rows: list[dict]) -> list[str]:
    counts: dict[str, dict[str, int]] = {}
    for row in rows:
        for token in row["cuisines"]:
            bucket = counts.setdefault(token.casefold(), {})
            bucket[token] = bucket.get(token, 0) + 1
    labels = [
        max(bucket, key=lambda spelling: (bucket[spelling], spelling.casefold()))
        for bucket in counts.values()
    ]
    return sorted(labels, key=str.casefold)
