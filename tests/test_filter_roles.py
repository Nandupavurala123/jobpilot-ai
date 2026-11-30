"""Regression tests: role families are classified, not silently discarded."""

import config
from agent.nodes import filter_node


def test_sales_bpo_and_support_roles_are_retained(monkeypatch):
    monkeypatch.setattr(filter_node, "_profile_roles", lambda: (
        ["python developer"],
        ["sales", "bpo", "process associate", "customer support"],
    ))
    monkeypatch.setattr(config, "BLACKLIST", ["sales", "bpo", "customer support"])
    monkeypatch.setattr(config, "SENIOR_TERMS", ["senior", "lead"])
    monkeypatch.setattr(config, "MAX_YEARS_REQUIRED", 4)
    monkeypatch.setattr(config, "WHITELIST", ["python", "data"])
    monkeypatch.setattr(config, "LOCATION_FILTER", [])

    sales = {"title": "Sales Associate", "location": "Hyderabad"}
    bpo = {"title": "BPO Process Associate", "location": "Hyderabad"}
    support = {"title": "Customer Support Representative", "location": "Remote"}

    assert filter_node.evaluate_job(sales) == (True, "alternative")
    assert filter_node.evaluate_job(bpo) == (True, "alternative")
    assert filter_node.evaluate_job(support) == (True, "alternative")


def test_senior_and_other_roles_are_retained_for_sorting(monkeypatch):
    monkeypatch.setattr(filter_node, "_profile_roles", lambda: (
        ["python developer"], ["process associate"]
    ))
    monkeypatch.setattr(config, "BLACKLIST", [])
    monkeypatch.setattr(config, "SENIOR_TERMS", ["senior", "lead"])
    monkeypatch.setattr(config, "MAX_YEARS_REQUIRED", 4)
    monkeypatch.setattr(config, "WHITELIST", ["python", "data"])
    monkeypatch.setattr(config, "LOCATION_FILTER", [])

    senior = {"title": "Senior Data Analyst", "description": "7 years required"}
    other = {"title": "Graphic Designer", "description": "Creative role"}

    assert filter_node.evaluate_job(senior) == (True, "senior")
    assert filter_node.evaluate_job(other) == (True, "other")
