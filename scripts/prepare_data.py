"""Download the Zomato dataset, clean it, and write data/restaurants.parquet."""

from __future__ import annotations

import ast
import math
import os
import re
import sys
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import settings  # noqa: E402

DATASET_ID = "ManikaSaini/zomato-restaurant-recommendation"
SNIPPET_CHARS = 400
REQUIRED_COLUMNS = (
    "name",
    "location",
    "listed_in(city)",
    "cuisines",
    "approx_cost(for two people)",
    "rate",
    "votes",
    "rest_type",
    "dish_liked",
    "online_order",
    "book_table",
    "reviews_list",
)


def fail(message: str) -> None:
    print(message, file=sys.stderr)
    raise SystemExit(1)


def is_missing(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, (list, tuple, dict)):
        return False
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def as_text(value: object) -> str:
    if is_missing(value):
        return ""
    return str(value).strip()


def parse_cost(value: object) -> int | None:
    text = as_text(value).replace(",", "").replace("₹", "").strip()
    if text.lower() in {"", "nan", "none", "null", "-"}:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    if not math.isfinite(number) or number < 0 or not number.is_integer():
        return None
    return int(number)


def parse_rating(value: object) -> float | None:
    text = as_text(value)
    if text.upper() in {"", "NEW", "-", "NAN", "NONE", "NULL"}:
        return None
    match = re.search(r"\d+(?:\.\d+)?", text)
    if match is None:
        return None
    rating = float(match.group(0))
    if not math.isfinite(rating) or rating < 0 or rating > 5:
        return None
    return rating


def parse_votes(value: object) -> int:
    text = as_text(value).replace(",", "")
    if text.lower() in {"", "nan", "none", "null", "-"}:
        return 0
    try:
        number = float(text)
    except ValueError:
        return 0
    if not math.isfinite(number) or number < 0:
        return 0
    return int(number)


def split_cuisines(value: object) -> list[str]:
    if isinstance(value, (list, tuple)):
        return [as_text(part) for part in value if as_text(part)]
    text = as_text(value)
    if not text or text.lower() in {"nan", "none", "null"}:
        return []
    return [part.strip() for part in text.split(",") if part.strip()]


def yes_no(value: object) -> str:
    text = as_text(value)
    lowered = text.lower()
    if lowered == "yes":
        return "Yes"
    if lowered == "no":
        return "No"
    return text


def review_snippet(value: object, limit: int = SNIPPET_CHARS) -> str:
    text = as_text(value)
    if text.lower() in {"", "nan", "none", "null", "[]"}:
        return ""
    extracted = text
    if text.startswith("["):
        try:
            parsed = ast.literal_eval(text)
        except (ValueError, SyntaxError, MemoryError):
            parsed = None
        if isinstance(parsed, (list, tuple)) and parsed:
            first = parsed[0]
            if isinstance(first, (list, tuple)) and len(first) >= 2:
                extracted = as_text(first[1])
            else:
                extracted = as_text(first)
    extracted = re.sub(r"\bRATED\b", " ", extracted, flags=re.IGNORECASE)
    extracted = re.sub(r"\s+", " ", extracted).strip()
    return extracted[:limit]


def budget_band(cost: int) -> str:
    if cost <= settings.budget_low_max:
        return "low"
    if cost <= settings.budget_medium_max:
        return "medium"
    return "high"


def search_text(row: pd.Series) -> str:
    cuisines = row["cuisines"]
    cuisine_text = " ".join(cuisines) if isinstance(cuisines, list) else ""
    parts = [
        as_text(row["name"]),
        cuisine_text,
        as_text(row["rest_type"]),
        as_text(row["dish_liked"]),
        as_text(row["location"]),
    ]
    return " ".join(part.lower() for part in parts if part)


def check_thresholds() -> None:
    low_max = settings.budget_low_max
    medium_max = settings.budget_medium_max
    if low_max >= medium_max:
        fail(
            "BUDGET_LOW_MAX "
            f"({low_max}) must be less than BUDGET_MEDIUM_MAX ({medium_max}). "
            "restaurants.parquet was not written."
        )


def load_raw() -> pd.DataFrame:
    try:
        from datasets import Dataset, DatasetDict, load_dataset

        loaded = load_dataset(DATASET_ID)
    except Exception as exc:
        fail(
            "Failed to load "
            f"{DATASET_ID}: {exc}. restaurants.parquet was not written."
        )
    if isinstance(loaded, DatasetDict):
        split = "train" if "train" in loaded else next(iter(loaded))
        table = loaded[split]
        print(f"Split: {split}")
    elif isinstance(loaded, Dataset):
        table = loaded
    else:
        fail(
            f"Unexpected dataset type from {DATASET_ID}: {type(loaded).__name__}. "
            "restaurants.parquet was not written."
        )
    return table.to_pandas()


def require_columns(frame: pd.DataFrame) -> None:
    missing = [name for name in REQUIRED_COLUMNS if name not in frame.columns]
    if missing:
        fail(
            "Missing source columns: "
            + ", ".join(missing)
            + ". restaurants.parquet was not written."
        )


def clean(frame: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, int]]:
    working = frame.copy()
    working["_order"] = range(len(working))
    working["name"] = working["name"].map(as_text)
    missing_name = int((working["name"] == "").sum())
    working = working.loc[working["name"] != ""].copy()

    working["cost_for_two"] = working["approx_cost(for two people)"].map(parse_cost)
    bad_cost = int(working["cost_for_two"].isna().sum())
    working = working.loc[working["cost_for_two"].notna()].copy()
    working["cost_for_two"] = working["cost_for_two"].astype(int)

    working["rating"] = working["rate"].map(parse_rating)
    bad_rating = int(working["rating"].isna().sum())
    working = working.loc[working["rating"].notna()].copy()
    working["rating"] = working["rating"].astype(float)

    working["location"] = working["location"].map(as_text)
    working["listed_city"] = working["listed_in(city)"].map(as_text)
    working["cuisines"] = working["cuisines"].map(split_cuisines)
    working["votes"] = working["votes"].map(parse_votes).astype(int)
    working["rest_type"] = working["rest_type"].map(as_text)
    working["dish_liked"] = working["dish_liked"].map(as_text)
    working["online_order"] = working["online_order"].map(yes_no)
    working["book_table"] = working["book_table"].map(yes_no)
    working["review_snippet"] = working["reviews_list"].map(review_snippet)
    working["budget_band"] = working["cost_for_two"].map(budget_band)

    before_dedupe = len(working)
    working = working.sort_values(
        ["votes", "_order"],
        ascending=[False, True],
        kind="mergesort",
    )
    working = working.drop_duplicates(
        subset=["name", "location", "cost_for_two"],
        keep="first",
    )
    duplicates_removed = before_dedupe - len(working)

    working = working.sort_values(
        ["name", "location", "cost_for_two"],
        kind="mergesort",
    ).reset_index(drop=True)
    working["id"] = [f"r-{index}" for index in range(len(working))]
    working["search_text"] = working.apply(search_text, axis=1)

    cleaned = working[
        [
            "id",
            "name",
            "location",
            "listed_city",
            "cuisines",
            "cost_for_two",
            "rating",
            "votes",
            "rest_type",
            "dish_liked",
            "online_order",
            "book_table",
            "review_snippet",
            "budget_band",
            "search_text",
        ]
    ].copy()
    stats = {
        "missing_name": missing_name,
        "bad_cost": bad_cost,
        "bad_rating": bad_rating,
        "duplicates_removed": duplicates_removed,
        "final_rows": len(cleaned),
    }
    return cleaned, stats


def output_path() -> Path:
    path = Path(settings.data_path)
    if not path.is_absolute():
        path = ROOT / path
    return path


def write_table(frame: pd.DataFrame, path: Path) -> None:
    schema = pa.schema(
        [
            ("id", pa.string()),
            ("name", pa.string()),
            ("location", pa.string()),
            ("listed_city", pa.string()),
            ("cuisines", pa.list_(pa.string())),
            ("cost_for_two", pa.int64()),
            ("rating", pa.float64()),
            ("votes", pa.int64()),
            ("rest_type", pa.string()),
            ("dish_liked", pa.string()),
            ("online_order", pa.string()),
            ("book_table", pa.string()),
            ("review_snippet", pa.string()),
            ("budget_band", pa.string()),
            ("search_text", pa.string()),
        ]
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        table = pa.Table.from_pandas(frame, schema=schema, preserve_index=False)
        pq.write_table(table, temporary)
        temporary.replace(path)
    except Exception:
        if temporary.exists():
            temporary.unlink()
        raise


def main() -> None:
    check_thresholds()
    raw = load_raw()
    print(f"Raw rows: {len(raw)}")
    print("Columns: " + ", ".join(str(column) for column in raw.columns))
    require_columns(raw)
    cleaned, stats = clean(raw)
    if cleaned.empty:
        fail("Cleaning removed every row. restaurants.parquet was not written.")
    try:
        write_table(cleaned, output_path())
    except Exception as exc:
        fail(f"Failed to write restaurants.parquet: {exc}")
    print(f"Dropped missing name: {stats['missing_name']}")
    print(f"Dropped bad cost: {stats['bad_cost']}")
    print(f"Dropped bad rating: {stats['bad_rating']}")
    print(f"Dropped duplicates: {stats['duplicates_removed']}")
    print(f"Final rows: {stats['final_rows']}")
    print("Budget bands:")
    counts = cleaned["budget_band"].value_counts()
    for band in ("low", "medium", "high"):
        print(f"  {band}: {int(counts.get(band, 0))}")
    written = output_path()
    try:
        display_path = written.relative_to(ROOT).as_posix()
    except ValueError:
        display_path = str(written)
    print(f"Wrote {display_path}")
    print("Sample:")
    for row in cleaned.head(3).itertuples(index=False):
        print(
            f"  {row.id}: name={row.name}; location={row.location}; "
            f"cuisines={list(row.cuisines)}; rating={row.rating}; "
            f"cost_for_two={row.cost_for_two}; budget_band={row.budget_band}"
        )


if __name__ == "__main__":
    main()
