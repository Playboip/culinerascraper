"""Offline tests for the Culinera discovery integration (Dec 3, 2026).

Synthetic fixtures only; no network, no ingestion, no API keys.
Covers: endpoint defaults, discovery object derivation + validation,
event downgrade, inventory pre-check matching, and priority rotation.
"""

import unittest
from unittest.mock import patch

import alberta_culinary_scraper as s


def lead(**overrides):
    base = {
        "name": "Synthetic Test Kitchen",
        "city": "Canmore",
        "address": "123 Fixture Street, Canmore, AB",
        "google_place_id": "fixture-place-id",
        "official_verified": True,
        "website": "https://official.example",
        "evidence": [
            {
                "url": "https://news.example/article",
                "source": "Synthetic News",
                "quote": "Synthetic Test Kitchen is a family-run spot in Canmore.",
                "published": "2026-11-01T12:00:00-06:00",
                "opening_status": "unknown",
            }
        ],
    }
    base.update(overrides)
    return base


class EndpointTests(unittest.TestCase):
    def test_endpoints_point_at_culinera(self):
        for endpoint in (s.INGEST_ENDPOINT, s.DIRECTORY_ENDPOINT, s.INVENTORY_ENDPOINT):
            self.assertTrue(
                endpoint.startswith("https://culinera.ca/api/"),
                endpoint,
            )
        self.assertNotIn("emergent", s.INGEST_ENDPOINT)
        self.assertNotIn("emergent", s.DIRECTORY_ENDPOINT)
        self.assertNotIn("emergent", s.INVENTORY_ENDPOINT)


class DiscoveryObjectTests(unittest.TestCase):
    def test_plain_venue(self):
        obj = s.discovery_object(lead())
        self.assertIsNotNone(obj)
        self.assertEqual(obj["kind"], "restaurant")
        self.assertEqual(obj["operating_status"], "unknown")
        self.assertEqual(obj["signals"]["independent_ownership"]["strength"], 3)
        self.assertIn("evidence_quality", obj["signals"])
        self.assertNotIn("uniqueness", obj["signals"])
        self.assertNotIn("culinary_distinction", obj["signals"])
        self.assertTrue(s.valid_discovery_object(obj))

    def test_tasting_menu_without_event_dates_keeps_kind(self):
        # The server allows an event kind with no dates; the kind label is
        # backed by the evidence quote, so it is kept, not downgraded.
        c = lead()
        c["evidence"][0]["quote"] = (
            "Synthetic Test Kitchen offers a seasonal tasting menu in Canmore."
        )
        obj = s.discovery_object(c)
        self.assertIsNotNone(obj)
        self.assertEqual(obj["kind"], "tasting_menu")
        self.assertIn("culinary_distinction", obj["signals"])
        self.assertNotIn("starts_at", obj)
        self.assertTrue(s.valid_discovery_object(obj))

    def test_visiting_chef_with_valid_event_dates(self):
        c = lead()
        c["evidence"][0]["quote"] = (
            "Guest chef Amara Singh cooks a visiting chef dinner at "
            "Synthetic Test Kitchen on March 1."
        )
        c["event"] = {
            "event_name": "Amara Singh Dinner",
            "event_starts_at": "2027-03-01T18:00:00-07:00",
            "event_ends_at": "2027-03-01T22:00:00-07:00",
        }
        obj = s.discovery_object(c)
        self.assertIsNotNone(obj)
        self.assertEqual(obj["kind"], "visiting_chef")
        self.assertEqual(obj["event_name"], "Amara Singh Dinner")
        self.assertEqual(obj["starts_at"], "2027-03-01T18:00:00-07:00")
        self.assertTrue(s.valid_discovery_object(obj))

    def test_event_with_bad_dates_downgrades(self):
        c = lead()
        c["evidence"][0]["quote"] = "A pop-up dinner at Synthetic Test Kitchen."
        c["event"] = {
            "event_name": "Test Pop-up",
            "event_starts_at": "2027-03-01T22:00:00-07:00",
            "event_ends_at": "2027-03-01T18:00:00-07:00",
        }
        obj = s.discovery_object(c)
        self.assertIsNotNone(obj)
        self.assertEqual(obj["kind"], "restaurant")
        self.assertNotIn("starts_at", obj)

    def test_opening_status_open_carries_evidence(self):
        c = lead()
        c["evidence"][0]["opening_status"] = "open"
        c["evidence"][0]["quote"] = (
            "Synthetic Test Kitchen has opened in Canmore."
        )
        obj = s.discovery_object(c)
        self.assertEqual(obj["operating_status"], "open")
        self.assertIn("status_evidence", obj)
        self.assertIn("status_source", obj)
        self.assertTrue(s.valid_discovery_object(obj))

    def test_no_evidence_url_omits_object(self):
        c = lead(evidence=[], website="", source_url="")
        self.assertIsNone(s.discovery_object(c))

    def test_uniqueness_only_from_literal_language(self):
        c = lead()
        c["evidence"][0]["quote"] = (
            "Synthetic Test Kitchen is the only wood-fired bakery in Canmore."
        )
        obj = s.discovery_object(c)
        self.assertIn("uniqueness", obj["signals"])
        self.assertEqual(obj["signals"]["uniqueness"]["strength"], 3)


class DiscoveryValidationTests(unittest.TestCase):
    def good(self):
        return {
            "kind": "restaurant",
            "signals": {
                "uniqueness": {
                    "strength": 4,
                    "evidence": "Only one in town.",
                    "url": "https://example.org",
                }
            },
            "operating_status": "unknown",
        }

    def test_valid_minimal(self):
        self.assertTrue(s.valid_discovery_object(self.good()))

    def test_rejects_unknown_dimension(self):
        obj = self.good()
        obj["signals"]["made_up"] = {
            "strength": 5,
            "evidence": "x",
            "url": "https://example.org",
        }
        self.assertFalse(s.valid_discovery_object(obj))

    def test_rejects_strength_out_of_range(self):
        obj = self.good()
        obj["signals"]["uniqueness"]["strength"] = 6
        self.assertFalse(s.valid_discovery_object(obj))

    def test_rejects_positive_signal_without_evidence(self):
        obj = self.good()
        obj["signals"]["uniqueness"]["evidence"] = ""
        self.assertFalse(s.valid_discovery_object(obj))

    def test_rejects_positive_signal_with_bad_url(self):
        obj = self.good()
        obj["signals"]["uniqueness"]["url"] = "not-a-url"
        self.assertFalse(s.valid_discovery_object(obj))

    def test_rejects_event_without_dates(self):
        obj = self.good()
        obj["kind"] = "pop_up"
        obj["starts_at"] = "2027-03-01T18:00:00-07:00"
        self.assertFalse(s.valid_discovery_object(obj))

    def test_rejects_naive_event_dates(self):
        obj = self.good()
        obj["kind"] = "pop_up"
        obj["event_name"] = "Test"
        obj["event_source"] = "https://example.org"
        obj["starts_at"] = "2027-03-01T18:00:00"
        obj["ends_at"] = "2027-03-01T22:00:00"
        self.assertFalse(s.valid_discovery_object(obj))


class InventoryCheckTests(unittest.TestCase):
    def items(self):
        return [
            {
                "id": "existing-1",
                "name": "Existing Bistro",
                "city": "Calgary",
                "status": "published",
                "address": "10 Main Street, Calgary, AB",
                "google_place_id": "place-123",
            },
            {
                "id": "existing-2",
                "name": "Other Place",
                "city": "Edmonton",
                "status": "pending",
                "address": "",
                "google_place_id": "",
            },
        ]

    def card(self, **overrides):
        base = {
            "name": "New Bistro",
            "city": "Calgary",
            "address": "99 Other Road, Calgary, AB",
            "google_place_id": "place-999",
        }
        base.update(overrides)
        return base

    def test_place_id_match(self):
        hit = s.inventory_suspect(
            self.card(google_place_id="place-123"), self.items()
        )
        self.assertIsNotNone(hit)
        self.assertEqual(hit[1], "same Google place ID")
        self.assertEqual(hit[0]["id"], "existing-1")

    def test_name_city_address_match(self):
        hit = s.inventory_suspect(
            self.card(
                name="Existing Bistro",
                address="10 Main Street, Calgary, AB",
                google_place_id="",
            ),
            self.items(),
        )
        self.assertIsNotNone(hit)
        self.assertEqual(hit[1], "same name, city and street address")

    def test_similar_name_same_city(self):
        hit = s.inventory_suspect(
            self.card(name="Existing Bistroo", google_place_id=""),
            self.items(),
        )
        self.assertIsNotNone(hit)
        self.assertEqual(hit[1], "similar name in the same city")

    def test_no_match(self):
        self.assertIsNone(s.inventory_suspect(self.card(), self.items()))
        self.assertIsNone(
            s.inventory_suspect(self.card(city="Red Deer"), self.items())
        )

    def test_apply_check_splits_and_reports(self):
        cards = [
            self.card(),
            self.card(name="Existing Bistro", address="10 Main Street, Calgary, AB", google_place_id=""),
        ]
        with patch.object(s, "fetch_inventory", return_value=self.items()):
            kept, suspects, info = s.apply_inventory_check(cards)
        self.assertEqual(len(kept), 1)
        self.assertEqual(len(suspects), 1)
        self.assertEqual(suspects[0]["inventory_id"], "existing-1")
        self.assertEqual(suspects[0]["inventory_status"], "published")
        self.assertTrue(info["checked"])
        self.assertEqual(info["suspected_duplicates"], 1)

    def test_apply_check_unavailable_passes_through(self):
        with patch.object(s, "fetch_inventory", return_value=None):
            kept, suspects, info = s.apply_inventory_check([self.card()])
        self.assertEqual(len(kept), 1)
        self.assertEqual(suspects, [])
        self.assertFalse(info["checked"])


class PriorityTests(unittest.TestCase):
    def test_rotation_returns_two_known_themes(self):
        themes = s.discovery_priorities()
        self.assertEqual(len(themes), 2)
        keys = {key for key, _ in themes}
        self.assertTrue(keys <= {k for k, _ in s.DISCOVERY_PRIORITY_FALLBACK})
        self.assertEqual(themes, s.discovery_priorities())


if __name__ == "__main__":
    unittest.main()
