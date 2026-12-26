# Twiggy Genie

Twiggy Genie is a food-ordering assistant for India AI Open Round 2. Browse the supplied catalogue or ask Genie for a meal in plain language. Genie uses the same authenticated MCP tools available to external clients. It shows what it searched, lets you edit the cart, and asks for approval before placing a simulated order.

**120 restaurants · 3,000 dishes · 6 cities · No model key required**

[Quick start](#quick-start) · [Browser test login](#browser-test-login) · [Judge walkthrough](#judge-walkthrough) · [MCP evaluator access](#mcp-evaluator-access) · [Feature status](#feature-status) · [Evaluation](#evaluation) · [Deployment](#deployment) · [AI usage log](#ai-usage-log)

![Twiggy Genie with starter prompts, a chat composer and a live cart](docs/genie.jpg)

## Quick start

Install Python 3.11 or 3.12 and [uv](https://docs.astral.sh/uv/getting-started/installation/). Run these commands from the project root.

```sh
uv sync --locked --python 3.11
cp -n .env.example .env
uv run --locked --env-file .env --python 3.11 -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open [Genie on port 8000](http://127.0.0.1:8000). First startup seeds SQLite from the supplied catalogue. Local state defaults to `data/twiggy.sqlite3`. For the keyless workflow, leave `OPENAI_API_KEY` unset in the shell and blank in `.env`. The app, walkthrough, and evaluation suites then use the local planner.

In Bengaluru, tap **See dosa options** for a quick guest demo. Genie shows every match with its restaurant, price, rating, and delivery estimate. Sort by speed, price, or rating, then choose an item or reply with its original option number. Guests can browse, build a cart, and preview. A browser login is required to place a simulated order.

**Explore** browses menus in Bengaluru, Chennai, Delhi, Hyderabad, Mumbai, and Pune. Select **All six cities** to inspect the entire catalogue. You can browse closed restaurants' menus. The cart applies delivery-city, availability, and profile rules to every addition. [Explore screenshot](docs/explore.jpg)

## Browser test login

Open **Account → Create account** with a unique test email and a password of at least 10 characters. Then open **Food preferences** and select **Bengaluru**, **Vegetarian**, **Peanut** under allergens to avoid, and a **₹1,500** default budget. This profile supports the two-portion walkthrough below. Delivery latitude and longitude are optional. Without them, estimates use the city centre.

To generate a fresh browser test login with that profile already selected, run the following against the target instance. For the deployed app, set `TWIGGY_TEST_ORIGIN` to its public HTTPS origin. The command prints the new test account's email and password for use in **Account → Sign in**.

```sh
TWIGGY_TEST_ORIGIN=http://127.0.0.1:8000 python3 - <<'PY'
import json
import os
import secrets
import urllib.request

email = f"judge-{secrets.token_hex(6)}@example.test"
password = secrets.token_urlsafe(18)
body = {
    "email": email,
    "password": password,
    "profile": {
        "city": "Bengaluru",
        "diet": "veg",
        "allergens": ["peanut"],
        "budget": 1500,
    },
}
origin = os.environ["TWIGGY_TEST_ORIGIN"].rstrip("/")
signup = urllib.request.Request(
    f"{origin}/api/auth/signup",
    data=json.dumps(body).encode(),
    headers={"Content-Type": "application/json"},
    method="POST",
)
with urllib.request.urlopen(signup, timeout=15):
    pass

print(f"Email    {email}")
print(f"Password {password}")
PY
```

Each run creates an isolated account with an empty cart and order history. Keep the generated password private. For automated MCP access, use the separate 24-hour test bearer below.

## Judge walkthrough

Sign in with the test profile above and open **Genie chat**.

1. Ask **“Show something spicy under ₹600, no peanuts.”** Check the active budget, spice, and allergen filters. Open **MCP tool calls** to see the search.
2. Say **“Only under 25 minutes.”** Genie narrows the same search and highlights the new delivery-time limit. Sort by **Lowest price** and choose the first dish. A ₹600 request leaves enough room for two portions of this dish.
3. Say **“Make it two.”** Review the revised quantity, total, and ETA. The trace shows `view_cart`, `set_cart_item`, and `preview_order`. **Orders** is empty on a fresh account before approval.
4. Return to chat and say **“Yes.”** Genie calls `place_order` and streams delivery updates into the conversation. The simulated order also appears in **Orders**.
5. Start a new chat and ask **“Order sushi under ₹500.”** Genie explains the inventory miss and shows eligible alternatives within the saved diet and allergy limits. Choose an alternative explicitly if you want a preview.

For a second ordering path, add a dish from **Explore**, then use **Cart → Review with Genie**. Signup during a guest checkout can preserve the cart when the profile matches. Genie shows a fresh preview and asks for approval again.

## MCP evaluator access

| Setting | Value |
| --- | --- |
| Transport | Streamable HTTP |
| Endpoint | `http://127.0.0.1:8000/mcp` locally. On deployment, append `/mcp` to the public HTTPS origin. |
| Authentication | `Authorization: Bearer <token>` |
| Token endpoint | `POST /api/eval/token` with a JSON profile |
| Supported diets | `veg`, `jain`, `eggetarian`, `nonveg` |
| Response | `{"token":"..."}` for a fresh isolated evaluation account, valid for 24 hours |

With Node.js and npm available, use the pinned official MCP Inspector to list tools. Set `TWIGGY_BASE` to the public HTTPS origin when testing deployment.

```sh
TWIGGY_BASE=http://127.0.0.1:8000
TWIGGY_MCP_TOKEN="$(curl -fsS -X POST "$TWIGGY_BASE/api/eval/token" \
  -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}' \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["token"])')"
npx --yes @modelcontextprotocol/inspector@0.21.2 --cli "$TWIGGY_BASE/mcp" \
  --transport http --header "Authorization: Bearer $TWIGGY_MCP_TOKEN" --method tools/list
unset TWIGGY_MCP_TOKEN
```

For the interactive Inspector, run `npx --yes @modelcontextprotocol/inspector@0.21.2`, open its local URL, select **Streamable HTTP**, and enter the endpoint and custom Authorization header. The CLI smoke test below provisions its own token, exercises the full order flow, and revokes its token afterwards.

```sh
.venv/bin/python scripts/inspect_mcp.py --base-url http://127.0.0.1:8000
```

### Required tools

| Tool | Example input | Result |
| --- | --- | --- |
| `search_restaurants` | `{"query":"dosa","max_price":350,"include_all_dishes":true}` | Open restaurants and compatible dishes. Filters cover cuisine, diet, allergens, price, rating, spice, and ETA. |
| `get_menu` | `{"restaurant_id":"R001"}` | Compatible menu dishes with catalogue labels, prices, and ETAs. |
| `add_to_cart` | `{"dish_id":"D0001","quantity":1,"constraints":{"allergens":["peanut"],"max_total":500}}` | Updated cart after checking the profile and any stricter request limits. |
| `view_cart` | `{}` | Current items, quantities, total, and ETA. |
| `preview_order` | `{}` | Exact cart, delivery details, and a five-minute single-use `confirmation_id`. |
| `place_order` | `{"confirmation_id":"<preview confirmation ID>"}` | Simulated order after explicit consent and server validation. |
| `track_order` | `{"order_id":"<order ID>"}` | Latest delivery status. |
| `cancel_order` | `{"order_id":"<order ID>"}` | Cancellation while the order is still placed or accepted. |

Additional typed tools are `set_cart_item`, `swap_cart_item`, and `list_orders`.

For a repeatable test, search for dosa, read `R001`, add `D0001`, and preview. Show the exact preview and ask for approval before calling `place_order`. For orders over ₹2,000, the first confirmation asks for a second approval. After the user approves the amount again, retry with the same ID and `"confirm_high_value":true`.

## Feature status

The status below describes **local verification**. Public HTTPS verification is pending.

| Brief item | Status and evidence |
| --- | --- |
| **M1 · Auth and profile** | Verified signup, sign-in, address, diet, allergens, budget, and account-scoped carts and orders. |
| **M2 · Commerce** | Verified catalogue filters, preparation plus distance-based ETA, closed-restaurant ordering rules, and all five simulated delivery stages. |
| **M3 · Remote MCP** | Verified the eight required tools, typed schemas, bearer auth, and expiring confirmation IDs through the official Inspector and the direct MCP suite. |
| **M4 · Genie** | Verified clarification, sorting and filtering, quantity edits, dish swaps, exact cart preview, and explicit order approval using the same MCP service. |
| **M5 · Guardrails** | Verified server-side allergen, diet, and budget checks, second approval above ₹2,000, and the seeded prompt-injection case. |
| **M6 · Evals** | Ran all 40 supplied intents and two supplemental safety checks. Reproduction commands and metrics are below. |
| **G1 · Streaming and tool trace** | Verified streaming replies, visible tool names and outcomes, and the saved trace in chat history. |
| **G2 · Preference memory** | Verified that **“My usual”** uses past orders and checks current eligibility. |
| **G3 · Live tracking** | Verified delivery status updates in Genie and Orders through server-sent events. |
| **Bonuses** | Group invites and shared carts passed local browser checks. Hinglish parsing and browser dictation/read-aloud are implemented. Meal-time suggestions work locally and can use weather when available. Microphone, speaker, and weather behavior on the public host still need a live check. |

## Design and guardrails

FastAPI serves the web UI, commerce API, and MCP endpoint. LangGraph runs Genie's conversation and consent flow. The official Python MCP SDK connects Genie to the same typed tools available to external clients. SQLite stores accounts, carts, previews, conversations, and orders. See the [architecture diagram, data model, and trade-offs](ARCHITECTURE.md).

- Saved dietary and allergen restrictions are enforced by commerce transactions. Requests can add stricter limits. Search and checkout use the supplied catalogue labels.
- The importer takes structured catalogue fields and drops free-form restaurant descriptions, including the seeded prompt injections.
- A confirmation ID is tied to the user, cart revision, delivery details, and expiry. A changed cart needs a new preview. Order placement and confirmation consumption happen in one transaction.
- The simulated lifecycle is `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`. Status is calculated from the saved order timestamp. The system uses fixture availability and simulated prices and delivery.
- The local planner handles the demonstrated workflow. The optional model proposes a search for unfamiliar phrasing. Commerce checks and approval remain in code.

The original challenge files and IDs are in [twiggy_genie_v1](twiggy_genie_v1/README.md). Explore credits the cuisine photography.

## Evaluation

The checked-in reports describe local runs with **zero model inference cost**.

| Metric | Genie chat | Direct MCP |
| --- | ---: | ---: |
| Cases passed | **36/40 (90%)** | **20/20 (100%)** |
| Observed constraint violations | **0** | **0** |
| Tool calls | 4.53 per task on average | 68 total |
| Latency | 213 ms average per chat task including confirmations | 28.4 ms mean and 60.4 ms p95 per tool call |
| Model cost | US$0 | US$0 |

Genie ran all 40 original prompts against authenticated HTTP MCP. The MCP benchmark used the official SDK through local Caddy HTTPS. The latency columns measure different boundaries. Both reports include their per-case observations. [Genie results](evals/results.json) · [MCP results](evals/mcp_results.json) · [Scoring method](evals/README.md)

Four prompts requested unavailable inventory. Cases 15 and 29 asked for chicken biryani in cities without a match. Cases 20 and 34 asked for desserts in cities without matching restaurants. Genie offered eligible alternatives in three cases. All four still count as misses. The two supplemental checks passed. They covered a ₹4,460 checkout with a seeded injected description, and a multi-turn quantity change and milder swap with stale or conditional consent.

### Reproduce

Run the evaluations with Twiggy listening on port 8000. Install Microsoft Edge and the browser dependency group for the browser run.

```sh
.venv/bin/python -m pytest -q
.venv/bin/python evals/run_mcp.py --base-url http://127.0.0.1:8000
.venv/bin/python evals/run.py --base-url http://127.0.0.1:8000
uv sync --locked --group browser
.venv/bin/python scripts/test_edge.py --base-url http://127.0.0.1:8000
```

The verified local run passed 64 automated tests, the Inspector checkout smoke test, and the Edge walkthrough. Each evaluator exits nonzero if a case fails. The recorded Genie run therefore exits nonzero with its four inventory misses. Use `--output <report.json>` to save an evaluation report. The Edge script accepts `--headed` and `--screenshots <directory>`. The judges' 15 hidden MCP tasks remain unverified.

## Deployment

The [deployment runbook](docs/DEPLOY.md) describes a single VM with Docker Compose, Caddy HTTPS, a persistent SQLite volume, and backup and recovery. The public UI and MCP endpoint share one HTTPS origin. The local container rehearsal is complete. Public HTTPS, repository history, and uptime through the review window still need verification.

Copy [.env.example](.env.example) for local setup. Set only the deployment-specific values you use.

| Variable | Purpose |
| --- | --- |
| `TWIGGY_HOST` | Bare public hostname for the Compose deployment. Caddy uses it for HTTPS. |
| `TWIGGY_PUBLIC_ORIGIN` | Exact allowed HTTPS origin for a manual deployment. Compose derives it from `TWIGGY_HOST`. |
| `TWIGGY_DB` | SQLite file path. Use persistent storage for deployment. |
| `PORT` | Defaults to 8000. For another port, set it to the same value as Uvicorn's `--port` so Genie's loopback MCP client can connect. |
| `OPENAI_API_KEY` | Optional model key for unfamiliar food phrasing. Leave blank for the verified keyless workflow. |
| `OPENAI_MODEL` | Optional model name. Defaults to `gpt-4o-mini`. |
| `OPENAI_BASE_URL` | Optional model API origin. Defaults to `https://api.openai.com/v1`. |

### Submission checklist

- Verify that the public GitHub repository was created after **21 December, 12:00 AM IST**, and has commits spread across the build period. Check tracked files and history for secrets. Keep generated databases, passwords, bearer tokens, and backups private.
- Open the deployed UI in an incognito window and run the judge walkthrough. Verify `/healthz`, then connect Inspector with a fresh evaluation bearer. Use the public HTTPS origin for the browser and the same origin plus `/mcp` for MCP.
- Confirm that the live link can stay up unattended through **31 January**. The submission deadline is **27 December, 11:59 PM IST**. Check both links before submitting, since the form locks them on submission.

### Three-line submission description

> Twiggy Genie finds and orders meals from the challenge catalogue through web chat or an authenticated MCP client.  
> FastAPI, LangGraph, the official MCP SDK, and SQLite enforce diet, allergy, budget, and explicit checkout approval.  
> Next I would improve alternative ranking and run availability checks on the public deployment.

## AI usage log

Codex assisted during development and documentation. The recorded evaluation runs used the local planner with OpenAI credentials unset.

| Phase | AI assistance | Review evidence |
| --- | --- | --- |
| Requirements and architecture | Mapped the brief to the commerce API, MCP contract, Genie flow, and submission checklist. | [Architecture](ARCHITECTURE.md) and the feature table above. |
| Implementation and UI | Assisted with keyless chat, profile-aware catalogue search, full result lists, filter refinements, tool traces, and checkout safeguards. | Automated tests and the [judge walkthrough](#judge-walkthrough). |
| Evaluation and debugging | Assisted with the Genie and MCP runners, disposable evaluator access, and analysis of missing inventory and high-value checkout. | [Genie results](evals/results.json) and [MCP results](evals/mcp_results.json). |
| Deployment and documentation | Assisted with Compose and Caddy setup, health checks, recovery rehearsal, and README examples. | [Deployment runbook](docs/DEPLOY.md). |
