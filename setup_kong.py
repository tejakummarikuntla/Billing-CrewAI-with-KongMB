"""One-shot provisioner for Kong Konnect Metering & Billing.

Creates the meter, three features, a published plan with three rate cards,
the customer, and an active subscription. Designed to be re-run on a clean
org. Run with --teardown to delete a previous provisioning before recreating.

Each feature uses a meter group-by filter on agent_role so that the Researcher,
Analyst, and Writer features each only count tokens consumed by that agent.
Without the filter, every feature would aggregate the entire meter and the
invoice would show no per-role breakdown.
"""

from __future__ import annotations

import argparse
import os
import sys

import httpx
from dotenv import load_dotenv

ROLES = ["Researcher", "Analyst", "Writer"]
PRICES = {"Researcher": "0.0001", "Analyst": "0.0002", "Writer": "0.0005"}
METER_KEY = "crewai_tokens"
PLAN_KEY = "crewai_research_pro"


def _client() -> httpx.Client:
    load_dotenv()
    base = os.environ["KONG_INGEST_URL"].rsplit("/", 1)[0]
    pat = os.environ["KONG_PAT"]
    return httpx.Client(
        base_url=base,
        headers={
            "Authorization": f"Bearer {pat}",
            "Content-Type": "application/json",
        },
        timeout=15.0,
    )


def teardown(s: httpx.Client, customer_key: str) -> None:
    """Cancel/archive then delete subscription -> plan -> features -> meter.

    Subscriptions are cancelled (not deleted), plans are archived. Features
    and meters use DELETE. The customer is preserved so subjects keep their
    history.
    """
    print("Teardown ...")
    customers = s.get("/customers", params={"key": customer_key}).json().get("data", [])
    for c in customers:
        if c["key"] != customer_key:
            continue
        for sub in s.get("/subscriptions").json().get("data", []):
            if sub["customer_id"] == c["id"] and sub.get("status") == "active":
                r = s.post(f"/subscriptions/{sub['id']}/cancel", json={})
                print(f"  subscription {sub['id']} cancel -> {r.status_code}")

    for plan in s.get("/plans").json().get("data", []):
        if plan["key"] != PLAN_KEY:
            continue
        if plan.get("status") == "active":
            r = s.post(f"/plans/{plan['id']}/archive", json={})
            print(f"  plan {plan['id']} archive -> {r.status_code}")

    for feat in s.get("/features").json().get("data", []):
        if not feat["key"].startswith("crewai_"):
            continue
        r = s.delete(f"/features/{feat['id']}")
        print(f"  feature {feat['key']} -> {r.status_code}")

    for meter in s.get("/meters").json().get("data", []):
        if meter["key"] != METER_KEY:
            continue
        r = s.delete(f"/meters/{meter['id']}")
        print(f"  meter {meter['key']} -> {r.status_code}")


def provision(s: httpx.Client, customer_key: str) -> None:
    # 1. Meter
    print("Creating meter ...")
    r = s.post("/meters", json={
        "key": METER_KEY,
        "name": "CrewAI Tokens",
        "description": "Tokens consumed by CrewAI agents per role",
        "event_type": "crewai.llm_call",
        "value_property": "$.tokens",
        "aggregation": "sum",
        "dimensions": {
            "agent_role": "$.agent_role",
            "type": "$.type",
            "model": "$.model",
        },
    })
    r.raise_for_status()
    meter = r.json()
    print(f"  meter id={meter['id']}")

    # 2. Three features, each filtered by agent_role
    print("Creating features ...")
    feature_ids: dict[str, str] = {}
    for role in ROLES:
        key = f"crewai_{role.lower()}_tokens"
        r = s.post("/features", json={
            "key": key,
            "name": f"CrewAI {role} Tokens",
            "meter": {
                "id": meter["id"],
                "filters": {"agent_role": {"eq": role}},
            },
        })
        r.raise_for_status()
        feature_ids[role] = r.json()["id"]
        print(f"  {key:30s} id={feature_ids[role]}")

    # 3. Plan with three rate cards
    print("Creating plan ...")
    rate_cards = []
    for role in ROLES:
        rate_cards.append({
            "key": f"crewai_{role.lower()}_tokens",
            "name": f"{role} Tokens",
            "billing_cadence": "P1M",
            "feature": {"id": feature_ids[role]},
            "price": {"type": "unit", "amount": PRICES[role]},
        })
    r = s.post("/plans", json={
        "key": PLAN_KEY,
        "name": "CrewAI Research Pro",
        "currency": "USD",
        "billing_cadence": "P1M",
        "pro_rating_enabled": True,
        "phases": [
            {"key": "default", "name": "Default", "rate_cards": rate_cards}
        ],
    })
    r.raise_for_status()
    plan_id = r.json()["id"]
    print(f"  plan id={plan_id} status={r.json().get('status')}")

    # 4. Publish
    print("Publishing plan ...")
    r = s.post(f"/plans/{plan_id}/publish", json={})
    r.raise_for_status()
    print(f"  plan status={r.json().get('status')}")

    # 5. Customer (reuse if exists)
    print(f"Ensuring customer key={customer_key} ...")
    existing = [c for c in s.get("/customers", params={"key": customer_key}).json().get("data", []) if c["key"] == customer_key]
    if existing:
        customer_id = existing[0]["id"]
        print(f"  reusing customer id={customer_id}")
    else:
        r = s.post("/customers", json={
            "key": customer_key,
            "name": "Acme Inc",
            "currency": "USD",
            "usage_attribution": {"subject_keys": [customer_key]},
        })
        r.raise_for_status()
        customer_id = r.json()["id"]
        print(f"  customer id={customer_id}")

    # 6. Subscription
    print("Subscribing customer to plan ...")
    r = s.post("/subscriptions", json={
        "customer": {"id": customer_id},
        "plan": {"id": plan_id},
    })
    r.raise_for_status()
    sub = r.json()
    print(f"  subscription id={sub['id']} status={sub.get('status')}")

    print("\nDone. Provisioning summary:")
    print(f"  meter:        {meter['id']}")
    print(f"  features:     {feature_ids}")
    print(f"  plan:         {plan_id}")
    print(f"  customer:     {customer_id}")
    print(f"  subscription: {sub['id']}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--teardown", action="store_true",
                        help="Delete prior CrewAI provisioning before recreating")
    args = parser.parse_args()

    customer_key = os.environ.get("CUSTOMER_ID", "acme")
    with _client() as s:
        if args.teardown:
            teardown(s, customer_key)
        provision(s, customer_key)
    return 0


if __name__ == "__main__":
    sys.exit(main())
