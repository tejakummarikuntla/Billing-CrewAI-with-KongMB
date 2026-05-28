# Meter and Bill CrewAI Agents with Kong Metering & Billing

Per-agent token billing for a CrewAI research crew. Each LLM call is captured
through CrewAI's event bus, tagged with `agent_role`, and shipped as a
CloudEvent to Kong Konnect Metering & Billing. One crew run shows up on the
customer's invoice as three line items: Researcher, Analyst, Writer.

The companion tutorial is `../crewai-mb-blog.md`. This README is the short
path: what's in the repo, what you need, and how to run it.

## What this app does

```plaintext
   Topic (CLI arg)
        │
        ▼
   CrewAI crew (sequential)
   Researcher  ─►  Analyst  ─►  Writer
        │
        │ each LLM call fires LLMCallCompletedEvent
        ▼
   KongBillingListener
        │
        │ two CloudEvents per call (input + output)
        │ subject = CUSTOMER_ID, data.agent_role = role
        ▼
   Kong Konnect Metering & Billing
   meter ─► 3 features (one per role) ─► plan ─► invoice
```

Researcher tokens, Analyst tokens, and Writer tokens are billed at different
per-token rates, so the invoice reflects which agent actually drove the cost
on each run.

## Files

| File | What it does |
| ---- | ------------ |
| `crew.py` | Builds the three agents (Researcher, Analyst, Writer), defines their tasks, and wires them into a sequential `Crew`. The agent `role` strings (`"Researcher"`, etc.) are what end up tagged on every billing event. |
| `billing.py` | `KongBillingListener` subclasses CrewAI's `BaseEventListener`, subscribes to `LLMCallCompletedEvent`, and POSTs one CloudEvent per token bucket (input + output) to Kong M&B. Tracks per-agent totals in memory for the run summary. |
| `main.py` | Entry point. Loads `.env`, instantiates the listener (which auto-registers with the event bus on `__init__`), builds the crew, runs `kickoff()`, and prints the final briefing plus per-agent usage. |
| `setup_kong.py` | One-shot provisioner. Creates the meter, three filtered features, plan, customer, and active subscription via the Kong M&B API. Pass `--teardown` to clean up an earlier run before recreating. |
| `requirements.txt` | Three deps: `crewai`, `httpx`, `python-dotenv`. No LiteLLM, no LangChain. |
| `.env.example` | Template for the four secrets and three config values. |

## What you need before running

| Requirement | Where to get it |
| ----------- | --------------- |
| Python 3.10 - 3.13 | CrewAI requires Python below 3.14. `python3.12 -m venv` works on macOS with Homebrew Python. |
| OpenAI API key | platform.openai.com -> API Keys -> Create new secret key. The default `MODEL=gpt-4o-mini` keeps a full crew run under a cent of actual OpenAI cost. |
| Kong Konnect account | cloud.konghq.com (free tier works). Note which region (US / EU / AU) your org sits in. |
| Konnect Personal Access Token | In Konnect: your profile menu -> Personal Access Tokens -> Generate. Needs Metering & Billing write permissions. Token looks like `kpat_...`. |

That's it. No CrewAI cloud account, no LangChain, no gateway. The app talks
to OpenAI directly and ships billing events straight to Kong M&B.

## Quick start

```bash
# 1. Get a virtualenv with the right Python
python3.12 -m venv .venv
source .venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Set up environment
cp .env.example .env
# Open .env and fill in:
#   OPENAI_API_KEY   from platform.openai.com
#   KONG_PAT         from cloud.konghq.com
#   KONG_INGEST_URL  match your Konnect region (US/EU/AU)

# 4. Provision the meter, features, plan, customer, subscription in Kong
python setup_kong.py

# 5. Run the crew
python main.py "your research topic here"
```

After step 5 you'll see:
- Verbose CrewAI output as each agent thinks and writes
- The final briefing (the Writer's output)
- A `Per-agent token usage` summary like this:

```text
Per-agent token usage:
  Researcher                 input=   154  output=   426  total=   580
  Analyst                    input=   560  output=   177  total=   737
  Writer                     input=   753  output=   434  total=  1187
Events sent to Kong M&B: 6
```

Then open Konnect: **Metering & Billing -> Customers -> Acme Inc -> Invoicing
tab**. The upcoming charges should show three line items with dollar values
within a minute or two of the run finishing.

## Environment variables

All set in `.env` (gitignored). Copy from `.env.example` and fill in.

| Variable | Required | Purpose |
| -------- | -------- | ------- |
| `OPENAI_API_KEY` | yes | Used by every CrewAI agent in the crew. |
| `MODEL` | no | OpenAI model name. Defaults to `gpt-4o-mini`. |
| `KONG_INGEST_URL` | yes | Region-specific. US: `https://us.api.konghq.com/v3/openmeter/events`. EU: swap `us` for `eu`. AU: swap for `au`. Wrong region returns a 401 that looks like a bad token. |
| `KONG_PAT` | yes | Konnect Personal Access Token with M&B write scope. |
| `CUSTOMER_ID` | no | The `subject` set on every CloudEvent. Defaults to `acme`. Must match a `subject_keys` entry on a customer in Konnect, or events ingest but don't bill. |
| `EVENT_SOURCE` | no | The CloudEvent `source` field. Defaults to `crewai-research-crew`. Used together with the event `id` for deduplication. |

## Re-running and tearing down

Each run sends six fresh CloudEvents under the same customer subject. They
roll up to the current billing cycle automatically. Run as many times as you
want with different topics:

```bash
python main.py "How to design pricing for multi-agent SaaS products"
python main.py "Strategies for monetizing developer tools with usage-based pricing"
```

To start fresh (delete the meter, features, plan, and cancel the
subscription, then recreate everything):

```bash
python setup_kong.py --teardown
```

This calls `POST /subscriptions/{id}/cancel`, then `POST /plans/{id}/archive`,
then `DELETE` on each feature and the meter. The customer record is preserved
across teardowns so subject history stays intact.

## Troubleshooting

**`401 Unauthenticated` on the first event POST.** The `KONG_INGEST_URL`
region doesn't match your Konnect org. Open Konnect, look at the URL in your
browser (`us.cloud.konghq.com`, `eu.cloud.konghq.com`, etc.), and update the
host in `.env` to match.

**Crew runs fine but invoice shows "no upcoming charges".** Run `setup_kong.py`
again. The most common cause is that one of the features got created without
its meter filter and is silently summing nothing. The script in this repo
uses the correct schema (`meter.filters: {agent_role: {eq: "<Role>"}}`); if
you wired the resources manually through the UI or hand-rolled curl, GET each
feature back and confirm `meter.filters` is populated.

**Events show up but invoice still empty.** Events ingested before the
subscription was created don't roll into the invoice. Run the crew again
after `setup_kong.py` confirms the subscription is active.

**`agent_role` is missing or shows as "unknown" on some events.** That LLM
call didn't originate inside a CrewAI `Agent` (e.g., a direct `LLM.call(...)`
or a tool callback). For this app every call is from an Agent so this should
never trigger, but it's worth knowing if you extend the crew.

## Where to go from here

- Read `../crewai-mb-blog.md` for the full step-by-step tutorial, including
  the UI walkthrough for each Kong resource.
- Add per-task or per-tool billing by listening to `TaskCompletedEvent` or
  `ToolUsageFinishedEvent` in `billing.py`.
- Replace the in-memory `tokens_by_agent` dict with a write-through queue if
  you want production-grade resilience against Kong outages.
- Connect Stripe in Konnect to turn the upcoming charges into real customer
  invoices.
