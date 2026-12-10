"""Phase 5 checks: empty filters, validation, grounding, and model failure."""

from __future__ import annotations

import io
import json
import logging
import re
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
import pyarrow.parquet as pq
from fastapi.testclient import TestClient

from app.candidates import select_candidates, select_top_cuisine
from app.config import Settings, settings
from app.data_store import LOADED, RestaurantStore, _location_labels
from app.main import app, store
from app.llm_client import LLMError, complete
from app.prompt import build_messages
from app.recommender import recommend, top_cuisine
from app.schemas import RecommendationRequest

ROOT = Path(__file__).resolve().parents[1]
LOCATION = "Koramangala 5th Block"
BASE_REQUEST = {
    "location": LOCATION,
    "budget": "medium",
    "cuisine": "Chinese",
    "min_rating": 4,
}


class Completion:
    def __init__(self, content: str, latency_ms: int = 5) -> None:
        self.content = content
        self.latency_ms = latency_ms


def restaurant(**overrides: object) -> dict:
    row = {
        "id": "r-1",
        "name": "Asia Kitchen",
        "location": LOCATION,
        "listed_city": "Koramangala",
        "cuisines": ["Chinese", "Thai"],
        "rating": 4.4,
        "votes": 800,
        "cost_for_two": 800,
        "budget_band": "medium",
        "rest_type": "Casual Dining",
        "online_order": "Yes",
        "book_table": "No",
        "dish_liked": "Noodles",
        "review_snippet": "Tasty noodles and polite staff.",
    }
    row.update(overrides)
    return row


def store_with(*rows: dict) -> RestaurantStore:
    table = RestaurantStore()
    normalized = []
    for row in rows:
        location = str(row["location"]).strip()
        listed = str(row.get("listed_city", "")).strip()
        normalized.append(
            {
                **row,
                "location": location,
                "location_key": location.casefold(),
                "listed_city": listed,
                "listed_city_key": listed.casefold(),
                "cuisines": list(row["cuisines"]),
            }
        )
    table.rows = normalized
    table._location_labels = _location_labels(normalized)
    table.ready = True
    table.detail = LOADED
    return table


def model_payload(items: list[dict], summary: str = "Compared the matching Chinese options.") -> str:
    return json.dumps({"summary": summary, "recommendations": items})


def factual(rank: int, row_id: str) -> dict:
    return {
        "id": row_id,
        "rank": rank,
        "explanation": "Serves Chinese food. Rated 4.4 with an estimated cost of 800 for two.",
    }


def assert_amenity_not_fact(test: unittest.TestCase, text: str) -> None:
    for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
        lowered = sentence.casefold()
        if "rooftop" not in lowered and re.search(r"\bpool\b", lowered) is None:
            continue
        test.assertIn("cannot confirm", lowered, sentence)


class Phase5HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client_context = TestClient(app)
        cls.client = cls.client_context.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client_context.__exit__(None, None, None)

    def test_health_loaded(self) -> None:
        body = self.client.get("/health").json()
        self.assertEqual(body["status"], "ok")
        self.assertTrue(body["table_loaded"])
        self.assertGreater(body["row_count"], 0)

    def test_vercel_frontend_can_call_the_api(self) -> None:
        origin = "https://zomato-frontend-taupe.vercel.app"
        health = self.client.get("/health", headers={"Origin": origin})
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.headers.get("access-control-allow-origin"), origin)

        preflight = self.client.options(
            "/recommendations",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        self.assertIn(preflight.status_code, (200, 204))
        self.assertEqual(preflight.headers.get("access-control-allow-origin"), origin)
        self.assertIn("POST", preflight.headers.get("access-control-allow-methods", "").upper())

    def test_missing_parquet_is_not_ready_and_recommendations_name_the_script(self) -> None:
        missing = ROOT / "data" / "missing-phase5.parquet"
        try:
            store.load(missing)
            health = self.client.get("/health")
            self.assertEqual(health.status_code, 200)
            body = health.json()
            self.assertEqual(body["status"], "not_ready")
            self.assertFalse(body["table_loaded"])
            self.assertIsNone(body["row_count"])

            filters = self.client.get("/filters")
            self.assertEqual(filters.status_code, 503)
            self.assertIn("prepare_data.py", filters.json()["detail"])

            recommendations = self.client.post("/recommendations", json=BASE_REQUEST)
            self.assertEqual(recommendations.status_code, 503)
            self.assertIn("scripts/prepare_data.py", recommendations.json()["detail"])

            cuisine_top = self.client.get("/cuisines/top", params={"cuisine": "Italian"})
            self.assertEqual(cuisine_top.status_code, 503)
            self.assertIn("scripts/prepare_data.py", cuisine_top.json()["detail"])
        finally:
            store.load()

    def test_unknown_location_is_empty_and_skips_the_model(self) -> None:
        with patch("app.recommender.llm_client.complete", side_effect=AssertionError("model called")):
            response = self.client.post(
                "/recommendations",
                json={**BASE_REQUEST, "location": "Atlantis"},
            )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["recommendations"], [])
        self.assertEqual(body["candidate_count"], 0)
        self.assertIn("location filter", body["summary"].casefold())
        self.assertIn("Atlantis", body["summary"])

    def test_unknown_cuisine_is_empty_and_skips_the_model(self) -> None:
        with patch("app.recommender.llm_client.complete", side_effect=AssertionError("model called")):
            response = self.client.post(
                "/recommendations",
                json={**BASE_REQUEST, "cuisine": "Zorkian"},
            )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["recommendations"], [])
        self.assertIn("cuisine filter", body["summary"].casefold())
        self.assertIn("Zorkian", body["summary"])

    def test_cuisine_top_is_the_highest_rated_across_bangalore(self) -> None:
        rows = [
            restaurant(
                id="r-other",
                name="Noodle House",
                location="Indiranagar",
                cuisines=["Chinese"],
                rating=4.9,
                votes=5000,
                budget_band="high",
                cost_for_two=2500,
            ),
            restaurant(
                id="r-north",
                name="Punjab Grill",
                location="Jayanagar",
                cuisines=["North Indian"],
                rating=4.9,
                votes=4000,
            ),
        ]
        for index in range(12):
            rows.append(
                restaurant(
                    id=f"r-it-{index}",
                    name=f"Italian {index}",
                    location="Koramangala" if index % 2 == 0 else "Jayanagar",
                    cuisines=["Italian", "Pizza"] if index == 0 else ["Italian"],
                    rating=round(4.9 - (index * 0.1), 1),
                    votes=100 - index,
                    budget_band="low" if index % 2 else "high",
                    cost_for_two=300 if index % 2 else 2000,
                )
            )
        # Same rating as Italian 1 (4.8). More votes must rank first.
        rows.append(
            restaurant(
                id="r-tie",
                name="Italian Tie",
                location="Whitefield",
                cuisines=["Italian"],
                rating=4.8,
                votes=500,
                budget_band="low",
                cost_for_two=400,
            )
        )
        table = store_with(*rows)
        with patch("app.recommender.llm_client.complete", side_effect=AssertionError("model called")):
            response = top_cuisine(table, "Italian", 10)

        self.assertEqual(response.applied_filters.location, "All locations")
        self.assertIsNone(response.applied_filters.budget)
        self.assertEqual(response.applied_filters.cuisine, "Italian")
        self.assertEqual(len(response.recommendations), 10)
        self.assertEqual(response.candidate_count, 13)
        self.assertEqual(
            response.summary,
            "Top 10 Italian restaurants in Bangalore, ranked by rating.",
        )
        names = [card.name for card in response.recommendations]
        self.assertEqual(names[0], "Italian 0")
        self.assertEqual(names[1], "Italian Tie")
        self.assertNotIn("Noodle House", names)
        self.assertNotIn("Punjab Grill", names)
        ratings = [card.rating for card in response.recommendations]
        self.assertEqual(ratings, sorted(ratings, reverse=True))
        for card in response.recommendations:
            self.assertIn("Go to", card.explanation)
            self.assertIn("Dishes liked by people: Noodles.", card.explanation)
            self.assertTrue(any("Italian" in cuisine for cuisine in card.cuisines))

        plain = store_with(
            restaurant(id="r-plain", name="Plain Kitchen", dish_liked=""),
            restaurant(id="r-liked", name="Liked Kitchen", dish_liked="Pasta, Tiramisu", rating=4.2),
        )
        named = top_cuisine(plain, "Chinese", 10)
        by_name = {card.name: card.explanation for card in named.recommendations}
        self.assertIn("Dishes liked by people: Pasta, Tiramisu.", by_name["Liked Kitchen"])
        self.assertNotIn("Dishes liked by people", by_name["Plain Kitchen"])

        south = select_top_cuisine(table, "South Indian", 10)
        self.assertEqual(south.shortlist, [])
        self.assertEqual(south.failed_filter, "cuisine")

    def test_cuisine_top_http_returns_ten_italian_restaurants_by_rating(self) -> None:
        response = self.client.get("/cuisines/top", params={"cuisine": "Italian", "limit": 10})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        cards = body["recommendations"]
        self.assertEqual(len(cards), 10)
        self.assertEqual(body["applied_filters"]["location"], "All locations")
        self.assertEqual(body["applied_filters"]["cuisine"], "Italian")
        self.assertIn("Bangalore", body["summary"])
        self.assertIn("rating", body["summary"].casefold())
        ratings = [card["rating"] for card in cards]
        self.assertEqual(ratings, sorted(ratings, reverse=True))
        for card in cards:
            self.assertTrue(any("italian" in name.casefold() for name in card["cuisines"]))
            self.assertTrue(card["location"])

        missing = self.client.get("/cuisines/top", params={"cuisine": "Zorkian"})
        self.assertEqual(missing.status_code, 200)
        self.assertEqual(missing.json()["recommendations"], [])
        self.assertIn("Zorkian", missing.json()["summary"])

        blank = self.client.get("/cuisines/top", params={"cuisine": " "})
        self.assertEqual(blank.status_code, 422)

    def test_all_locations_keeps_the_cuisine_and_names_each_place(self) -> None:
        table = store_with(
            restaurant(
                id="r-1",
                name="Asia Kitchen",
                location="Indiranagar",
                cuisines=["Chinese"],
                rating=4.2,
                votes=100,
            ),
            restaurant(
                id="r-2",
                name="Noodle House",
                location="Jayanagar",
                cuisines=["Chinese", "Thai"],
                rating=4.6,
                votes=200,
            ),
            restaurant(
                id="r-3",
                name="Second Noodle",
                location="Jayanagar",
                cuisines=["Chinese"],
                rating=4.9,
                votes=900,
            ),
            restaurant(
                id="r-4",
                name="Pasta Bar",
                location="Indiranagar",
                cuisines=["Italian"],
                rating=4.9,
                votes=900,
            ),
        )
        request = RecommendationRequest(
            location="all",
            budget="medium",
            cuisine="Chinese",
            min_rating=4,
            limit=5,
            expand_results=True,
        )
        with patch("app.recommender.llm_client.complete", side_effect=LLMError("timeout", 1)):
            response = recommend(table, request)
        self.assertEqual(response.applied_filters.location, "All locations")
        self.assertEqual(
            [card.name for card in response.recommendations],
            ["Second Noodle", "Asia Kitchen", "Noodle House"],
        )
        self.assertEqual(
            [card.location for card in response.recommendations],
            ["Jayanagar", "Indiranagar", "Jayanagar"],
        )
        for card in response.recommendations:
            self.assertTrue(card.matches_filters)
            self.assertIn(f"Go to {card.location}", card.explanation)

        selection = select_candidates(
            table,
            location="All locations",
            budget="medium",
            cuisine="Chinese",
            min_rating=4,
            cap=5,
        )
        prompt = build_messages(
            request,
            selection.shortlist,
            canonical_location=selection.canonical_location or "",
        )
        sent = prompt[-1]["content"].split("Restaurants:\n", 1)[1]
        self.assertIn('"place":"Jayanagar"', sent)
        self.assertIn('"place":"Indiranagar"', sent)
        self.assertNotIn("Pasta Bar", sent)

    def test_min_rating_five_returns_only_perfect_scores_or_an_empty_list(self) -> None:
        called = False

        def fake_complete(messages: list[dict]) -> Completion:
            nonlocal called
            called = True
            restaurants = json.loads(messages[-1]["content"].split("Restaurants:\n", 1)[1])
            items = [factual(index + 1, row["id"]) for index, row in enumerate(restaurants)]
            return Completion(model_payload(items, "Rated 5 options only."))

        with patch("app.recommender.llm_client.complete", side_effect=fake_complete):
            response = self.client.post(
                "/recommendations",
                json={**BASE_REQUEST, "min_rating": 5},
            )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        if not body["recommendations"]:
            self.assertIn("minimum rating", body["summary"].casefold())
            self.assertIn("5", body["summary"])
            self.assertFalse(called)
            return
        self.assertTrue(called)
        for card in body["recommendations"]:
            self.assertEqual(card["rating"], 5)

    def test_rating_and_budget_out_of_range_are_rejected(self) -> None:
        for payload in (
            {**BASE_REQUEST, "min_rating": -0.1},
            {**BASE_REQUEST, "min_rating": 5.1},
            {**BASE_REQUEST, "budget": "ultra"},
        ):
            with self.subTest(payload=payload):
                response = self.client.post("/recommendations", json=payload)
                self.assertEqual(response.status_code, 422)

    def test_omitted_limit_returns_at_most_five_and_limit_eight_stays_inside_the_shortlist(self) -> None:
        def fake_complete(messages: list[dict]) -> Completion:
            restaurants = json.loads(messages[-1]["content"].split("Restaurants:\n", 1)[1])
            items = [factual(index + 1, row["id"]) for index, row in enumerate(restaurants)]
            return Completion(model_payload(items))

        with patch("app.recommender.llm_client.complete", side_effect=fake_complete):
            omitted = self.client.post("/recommendations", json=BASE_REQUEST)
            eight = self.client.post("/recommendations", json={**BASE_REQUEST, "limit": 8})
        self.assertEqual(omitted.status_code, 200)
        self.assertEqual(eight.status_code, 200)
        omitted_body = omitted.json()
        eight_body = eight.json()
        self.assertLessEqual(len(omitted_body["recommendations"]), 5)
        self.assertLessEqual(len(eight_body["recommendations"]), 8)
        self.assertLessEqual(len(omitted_body["recommendations"]), omitted_body["candidate_count"])
        self.assertLessEqual(len(eight_body["recommendations"]), eight_body["candidate_count"])
        self.assertGreaterEqual(omitted_body["candidate_count"], 8)
        self.assertEqual(len(omitted_body["recommendations"]), 5)
        self.assertEqual(len(eight_body["recommendations"]), 8)
        self.assertFalse(omitted_body["used_fallback"])

    def test_blank_additional_preferences_are_accepted(self) -> None:
        def fake_complete(messages: list[dict]) -> Completion:
            restaurants = json.loads(messages[-1]["content"].split("Restaurants:\n", 1)[1])
            return Completion(model_payload([factual(1, restaurants[0]["id"])]))

        with patch("app.recommender.llm_client.complete", side_effect=fake_complete):
            response = self.client.post(
                "/recommendations",
                json={**BASE_REQUEST, "additional_preferences": "   "},
            )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertGreaterEqual(len(body["recommendations"]), 1)
        for card in body["recommendations"]:
            self.assertNotIn("family", card["explanation"].casefold())
            assert_amenity_not_fact(self, card["explanation"])


class Phase5ModelTests(unittest.TestCase):
    def test_min_rating_five_keeps_only_a_perfect_row(self) -> None:
        table = store_with(
            restaurant(id="r-low", name="Lower", rating=4.9, votes=10),
            restaurant(id="r-top", name="Perfect Chinese", rating=5.0, votes=50),
        )
        seen: dict[str, str] = {}

        def fake_complete(messages: list[dict]) -> Completion:
            seen["user"] = messages[-1]["content"]
            return Completion(
                model_payload(
                    [factual(1, "r-top")],
                    "One restaurant is rated 5.0.",
                )
            )

        with patch("app.recommender.llm_client.complete", side_effect=fake_complete):
            response = recommend(table, RecommendationRequest(**{**BASE_REQUEST, "min_rating": 5}))
        self.assertNotIn("r-low", seen["user"])
        self.assertIn("r-top", seen["user"])
        self.assertEqual([card.rating for card in response.recommendations], [5.0])

    def test_rating_five_with_no_matches_skips_the_model(self) -> None:
        table = store_with(restaurant(id="r-low", rating=4.9))
        with patch("app.recommender.llm_client.complete", side_effect=AssertionError("model called")):
            response = recommend(table, RecommendationRequest(**{**BASE_REQUEST, "min_rating": 5}))
        self.assertEqual(response.recommendations, [])
        self.assertIn("minimum rating", response.summary.casefold())

    def test_outside_id_is_dropped_and_fewer_valid_items_are_not_padded(self) -> None:
        table = store_with(
            restaurant(id="r-1", name="Asia Kitchen", rating=4.6, votes=900),
            restaurant(id="r-2", name="Second Wok", rating=4.2, votes=400),
            restaurant(id="r-3", name="Third Bowl", rating=4.1, votes=100),
        )
        content = (
            "```json\n"
            + model_payload(
                [
                    {"id": "r-missing", "rank": 0, "explanation": "This invented place has a rooftop pool."},
                    factual(2, "r-2"),
                    factual(1, "r-1"),
                ]
            )
            + "\n```"
        )
        with patch("app.recommender.llm_client.complete", return_value=Completion(content)):
            response = recommend(table, RecommendationRequest(**{**BASE_REQUEST, "limit": 8}))
        self.assertFalse(response.used_fallback)
        self.assertEqual([card.id for card in response.recommendations], ["r-1", "r-2"])
        self.assertEqual(response.candidate_count, 3)
        first = response.recommendations[0]
        self.assertEqual(first.name, "Asia Kitchen")
        self.assertEqual(first.cuisines, ["Chinese", "Thai"])
        self.assertEqual(first.rating, 4.6)
        self.assertEqual(first.votes, 900)
        self.assertEqual(first.cost_for_two, 800)
        self.assertEqual(first.budget_band, "medium")
        self.assertEqual(first.location, LOCATION)
        self.assertNotIn("rooftop", first.explanation.casefold())

    def test_limit_never_exceeds_the_shortlist(self) -> None:
        table = store_with(
            restaurant(id="r-1"),
            restaurant(id="r-2", name="Second Wok", rating=4.2, votes=100),
        )
        with patch(
            "app.recommender.llm_client.complete",
            return_value=Completion(model_payload([factual(1, "r-1"), factual(2, "r-2")])),
        ):
            response = recommend(table, RecommendationRequest(**{**BASE_REQUEST, "limit": 8}))
        self.assertEqual(len(response.recommendations), 2)

    def test_omitted_preferences_do_not_invent_a_soft_preference(self) -> None:
        table = store_with(restaurant())
        payload = model_payload(
            [
                {
                    "id": "r-1",
                    "rank": 1,
                    "explanation": "Perfect for families and a rooftop pool.",
                }
            ],
            "A family-friendly rooftop pick.",
        )
        request = RecommendationRequest(**BASE_REQUEST)
        self.assertIsNone(request.additional_preferences)
        with patch("app.recommender.llm_client.complete", return_value=Completion(payload)):
            response = recommend(table, request)
        self.assertFalse(response.used_fallback)
        explanation = response.recommendations[0].explanation
        self.assertIsNone(re.search(r"\bfamil", explanation, re.IGNORECASE))
        assert_amenity_not_fact(self, explanation)
        assert_amenity_not_fact(self, response.summary)
        self.assertIn("4.4", explanation)

    def test_unverified_rooftop_pool_is_not_stated_as_fact(self) -> None:
        table = store_with(restaurant())
        payload = model_payload(
            [
                {
                    "id": "r-1",
                    "rank": 1,
                    "explanation": (
                        "This restaurant has a rooftop pool. "
                        "Serves Chinese and Thai. Rated 4.4 with an estimated cost of 800 for two."
                    ),
                }
            ],
            "The top place has a rooftop pool.",
        )
        request = RecommendationRequest(**BASE_REQUEST, additional_preferences="rooftop pool")
        with patch("app.recommender.llm_client.complete", return_value=Completion(payload)):
            response = recommend(table, request)
        explanation = response.recommendations[0].explanation
        summary = response.summary
        assert_amenity_not_fact(self, explanation)
        assert_amenity_not_fact(self, summary)
        self.assertIn("cannot confirm rooftop pool", explanation.casefold())
        self.assertIn("cannot confirm rooftop pool", summary.casefold())
        self.assertIn("4.4", explanation)
        self.assertEqual(response.recommendations[0].name, "Asia Kitchen")
        self.assertEqual(response.recommendations[0].cost_for_two, 800)

    def test_hedged_preference_sentence_is_kept(self) -> None:
        table = store_with(restaurant())
        explanation = (
            "Asia Kitchen offers Chinese food with a cost for two of 800, rating 4.4, "
            "and the catalog cannot confirm a rooftop pool."
        )
        payload = model_payload(
            [{"id": "r-1", "rank": 1, "explanation": explanation}],
            "The shortlist fits the filters, and the catalog cannot confirm a rooftop pool.",
        )
        request = RecommendationRequest(**BASE_REQUEST, additional_preferences="rooftop pool")
        with patch("app.recommender.llm_client.complete", return_value=Completion(payload)):
            response = recommend(table, request)
        text = response.recommendations[0].explanation
        assert_amenity_not_fact(self, text)
        assert_amenity_not_fact(self, response.summary)
        self.assertIn("cost for two of 800", text)
        self.assertIn("cannot confirm", text.casefold())

    def test_mixed_claim_and_hedge_is_not_left_as_fact(self) -> None:
        table = store_with(restaurant())
        payload = model_payload(
            [
                {
                    "id": "r-1",
                    "rank": 1,
                    "explanation": "It has a rooftop pool, but the catalog cannot confirm that.",
                }
            ]
        )
        request = RecommendationRequest(**BASE_REQUEST, additional_preferences="rooftop pool")
        with patch("app.recommender.llm_client.complete", return_value=Completion(payload)):
            response = recommend(table, request)
        text = response.recommendations[0].explanation
        self.assertNotIn("has a rooftop pool", text.casefold())
        assert_amenity_not_fact(self, text)
        self.assertIn("cannot confirm", text.casefold())

    def test_supported_preference_can_stay_in_the_explanation(self) -> None:
        table = store_with(
            restaurant(review_snippet="The staff gave quick service and hot noodles.")
        )
        payload = model_payload(
            [
                {
                    "id": "r-1",
                    "rank": 1,
                    "explanation": "Reviews mention quick service. Rated 4.4 for Chinese at a medium cost for two.",
                }
            ]
        )
        request = RecommendationRequest(**BASE_REQUEST, additional_preferences="quick service")
        with patch("app.recommender.llm_client.complete", return_value=Completion(payload)):
            response = recommend(table, request)
        explanation = response.recommendations[0].explanation
        self.assertIn("quick service", explanation.casefold())
        self.assertNotIn("cannot confirm", explanation.casefold())

    def test_invalid_json_and_timeout_use_the_fallback(self) -> None:
        table = store_with(
            restaurant(id="r-1", rating=4.8, votes=20),
            restaurant(id="r-2", name="Second Wok", rating=4.2, votes=10),
        )
        request = RecommendationRequest(**BASE_REQUEST)
        with patch("app.recommender.llm_client.complete", return_value=Completion("not json")):
            invalid = recommend(table, request)
        self.assertTrue(invalid.used_fallback)
        self.assertEqual([card.id for card in invalid.recommendations], ["r-1", "r-2"])
        self.assertIn("fallback ranker", invalid.summary.casefold())

        saved_key = settings.llm_api_key
        settings.llm_api_key = "phase5-timeout-key"
        try:
            with patch("app.llm_client.httpx.Client", TimeoutClient):
                timed_out = recommend(table, request)
        finally:
            settings.llm_api_key = saved_key
        self.assertTrue(timed_out.used_fallback)
        self.assertEqual(len(timed_out.recommendations), 2)
        for card in timed_out.recommendations:
            self.assertNotIn("phase5-timeout-key", card.explanation)

    def test_logs_omit_the_api_key_and_review_text(self) -> None:
        table = store_with(restaurant(review_snippet="REVIEWMARKER-phase5-do-not-log"))
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        loggers = [
            logging.getLogger("app"),
            logging.getLogger("app.llm_client"),
            logging.getLogger("app.recommender"),
        ]
        for item in loggers:
            item.addHandler(handler)
        saved_key = settings.llm_api_key
        settings.llm_api_key = "phase5-secret-key-do-not-log"
        try:
            with patch("app.llm_client.httpx.Client", DeniedClient):
                response = recommend(table, RecommendationRequest(**BASE_REQUEST))
        finally:
            settings.llm_api_key = saved_key
            for item in loggers:
                item.removeHandler(handler)
        self.assertTrue(response.used_fallback)
        logged = stream.getvalue()
        self.assertNotIn("phase5-secret-key-do-not-log", logged)
        self.assertNotIn("REVIEWMARKER-phase5-do-not-log", logged)
        self.assertIn("fallback", logged.casefold())


class Phase5TokenBudgetTests(unittest.TestCase):
    def test_prompt_sends_only_requested_rows_and_drops_reviews_without_preferences(self) -> None:
        rows = [
            restaurant(
                id=f"r-{index}",
                name=f"Place {index}",
                rating=4.9 - (index * 0.01),
                votes=500 - index,
                review_snippet="REVIEWMARKER long review " * 40,
                dish_liked="Noodles, Momos, " * 10,
            )
            for index in range(12)
        ]
        request = RecommendationRequest(**BASE_REQUEST, limit=5)
        messages = build_messages(request, rows, canonical_location=LOCATION)
        restaurants = json.loads(messages[-1]["content"].split("Restaurants:\n", 1)[1])
        self.assertEqual([row["id"] for row in restaurants], [f"r-{index}" for index in range(5)])
        blob = "\n".join(message["content"] for message in messages)
        self.assertNotIn("REVIEWMARKER", blob)
        self.assertNotIn("Noodles", blob)
        self.assertLess(len(blob), 2500)

        rows[0]["review_snippet"] = ("word " * 80) + "quick service was excellent and the staff stayed polite"
        preferred = RecommendationRequest(
            **BASE_REQUEST,
            limit=5,
            additional_preferences="quick service",
        )
        preferred_messages = build_messages(preferred, rows, canonical_location=LOCATION)
        preferred_blob = "\n".join(message["content"] for message in preferred_messages)
        self.assertIn("quick service", preferred_blob.casefold())
        self.assertNotIn(rows[0]["review_snippet"], preferred_blob)
        self.assertLess(len(preferred_blob), 3500)

    def test_gpt_oss_call_uses_low_reasoning_and_a_small_completion_cap(self) -> None:
        saved_key = settings.llm_api_key
        saved_model = settings.llm_model
        settings.llm_api_key = "phase5-budget-key"
        settings.llm_model = "openai/gpt-oss-120b"
        messages = build_messages(
            RecommendationRequest(**BASE_REQUEST, limit=5),
            [restaurant(id=f"r-{index}", name=f"Place {index}") for index in range(5)],
            canonical_location=LOCATION,
        )
        try:
            with patch("app.llm_client.httpx.Client", BudgetClient):
                completion = complete(messages)
        finally:
            settings.llm_api_key = saved_key
            settings.llm_model = saved_model
        body = BudgetClient.captured
        self.assertIsNotNone(body)
        self.assertEqual(body["reasoning_effort"], "low")
        self.assertLessEqual(body["max_completion_tokens"], 512)
        self.assertNotIn("max_tokens", body)
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertIn("summary", completion.content)
        self.assertNotIn("phase5-budget-key", json.dumps(body))


class Phase5HandoverTests(unittest.TestCase):
    def test_env_example_matches_config_defaults(self) -> None:
        example: dict[str, str] = {}
        for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            key, value = stripped.split("=", 1)
            example[key.strip()] = value.strip()

        expected = {
            name.upper(): field.default
            for name, field in Settings.model_fields.items()
        }
        self.assertEqual(set(example), set(expected))
        for key, default in expected.items():
            raw = example[key]
            if isinstance(default, bool):
                self.assertEqual(raw, str(default))
            elif isinstance(default, (int, float)):
                self.assertEqual(float(raw), float(default))
            else:
                self.assertEqual(raw, "" if default is None else str(default))

    def test_secrets_and_generated_table_are_gitignored(self) -> None:
        lines = {
            line.strip()
            for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        }
        self.assertIn(".env", lines)
        self.assertTrue("data/" in lines or "data" in lines)

    def test_ids_are_sequential_and_sorted_for_a_stable_rerun(self) -> None:
        rows = pq.read_table(ROOT / "data" / "restaurants.parquet").to_pylist()
        ids = [row["id"] for row in rows]
        keys = [(row["name"], row["location"], row["cost_for_two"]) for row in rows]
        self.assertEqual(ids, [f"r-{index}" for index in range(len(rows))])
        self.assertEqual(keys, sorted(keys))


class Phase5LiveFailureTests(unittest.TestCase):
    def test_bad_api_key_still_returns_fallback_cards(self) -> None:
        store.load()
        saved_key = settings.llm_api_key
        settings.llm_api_key = "invalid-phase5-key"
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        logger = logging.getLogger("app.llm_client")
        logger.addHandler(handler)
        try:
            response = recommend(store, RecommendationRequest(**BASE_REQUEST))
        finally:
            settings.llm_api_key = saved_key
            logger.removeHandler(handler)
        logged = stream.getvalue()
        self.assertNotIn("invalid-phase5-key", logged)
        self.assertTrue(response.used_fallback)
        self.assertGreater(len(response.recommendations), 0)
        self.assertLessEqual(len(response.recommendations), 5)
        for card in response.recommendations:
            self.assertGreaterEqual(card.rating, 4)
            self.assertEqual(card.budget_band, "medium")
            self.assertTrue(any("chinese" in cuisine.casefold() for cuisine in card.cuisines))
            self.assertNotIn("invalid-phase5-key", card.explanation)


class TimeoutClient:
    def __init__(self, *args: object, **kwargs: object) -> None:
        del args, kwargs

    def __enter__(self) -> TimeoutClient:
        return self

    def __exit__(self, *args: object) -> bool:
        del args
        return False

    def post(self, *args: object, **kwargs: object) -> None:
        del args, kwargs
        raise httpx.TimeoutException("timed out")


class DeniedClient:
    def __init__(self, *args: object, **kwargs: object) -> None:
        del args, kwargs

    def __enter__(self) -> DeniedClient:
        return self

    def __exit__(self, *args: object) -> bool:
        del args
        return False

    def post(self, *args: object, **kwargs: object) -> object:
        del args, kwargs
        return DeniedResponse()


class BudgetClient:
    captured: dict | None = None

    def __init__(self, *args: object, **kwargs: object) -> None:
        del args, kwargs

    def __enter__(self) -> BudgetClient:
        return self

    def __exit__(self, *args: object) -> bool:
        del args
        return False

    def post(self, *args: object, **kwargs: object) -> BudgetResponse:
        del args
        BudgetClient.captured = kwargs.get("json")
        return BudgetResponse()


class BudgetResponse:
    status_code = 200

    def json(self) -> dict:
        return {
            "choices": [{"message": {"content": '{"summary":"ok","recommendations":[]}'}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20},
        }


class DeniedResponse:
    status_code = 401

    def json(self) -> dict:
        return {"error": "bad key"}


class Phase5ClientErrorTests(unittest.TestCase):
    def test_http_error_from_the_client_is_a_fallback(self) -> None:
        table = store_with(restaurant())
        saved_key = settings.llm_api_key
        settings.llm_api_key = "phase5-denied-key"
        try:
            with patch("app.llm_client.httpx.Client", DeniedClient):
                response = recommend(table, RecommendationRequest(**BASE_REQUEST))
        finally:
            settings.llm_api_key = saved_key
        self.assertTrue(response.used_fallback)
        self.assertEqual(response.recommendations[0].id, "r-1")


if __name__ == "__main__":
    unittest.main()
