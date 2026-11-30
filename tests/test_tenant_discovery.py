"""Tests for forwarding each account's own discovery preferences to scrapers."""

from types import SimpleNamespace

import scrapers


def test_scraper_registry_receives_account_search_terms_and_locations(monkeypatch):
    received = {}

    def scrape(search_terms=None, locations=None):
        received["search_terms"] = search_terms
        received["locations"] = locations
        return [{"title": "Python Developer"}]

    monkeypatch.setattr(
        scrapers,
        "SCRAPERS",
        [SimpleNamespace(PORTAL="fake_portal", scrape=scrape)],
    )

    jobs, summary = scrapers.run_all_scrapers(
        search_terms=["Python Developer", "SQL"],
        locations=["Hyderabad", "Remote"],
    )

    assert jobs == [{"title": "Python Developer"}]
    assert received == {
        "search_terms": ["Python Developer", "SQL"],
        "locations": ["Hyderabad", "Remote"],
    }
    assert summary == {"fake_portal": {"count": 1, "error": None}}
