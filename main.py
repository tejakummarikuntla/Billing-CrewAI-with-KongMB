"""Run the research crew and ship per-agent token usage to Kong M&B."""

from __future__ import annotations

import argparse
import os
import sys

from dotenv import load_dotenv

from billing import from_env
from crew import build_crew


def main() -> int:
    load_dotenv()

    parser = argparse.ArgumentParser(description="CrewAI research briefing")
    parser.add_argument(
        "topic",
        nargs="?",
        default="Usage-based pricing for AI agent products in 2026",
        help="Topic the crew should research",
    )
    parser.add_argument(
        "--customer",
        default=None,
        help="Customer ID to bill (overrides CUSTOMER_ID env var)",
    )
    args = parser.parse_args()

    if args.customer:
        os.environ["CUSTOMER_ID"] = args.customer

    listener = from_env()
    print(f"Billing customer: {os.environ['CUSTOMER_ID']}")
    print(f"Topic:            {args.topic}\n")

    try:
        crew = build_crew(args.topic)
        result = crew.kickoff()
        print("\n--- Briefing ---\n")
        print(result.raw if hasattr(result, "raw") else result)
        print("\n--- Billing ---\n")
        print(listener.summary())
    finally:
        listener.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
