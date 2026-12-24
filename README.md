# Twiggy Genie

Order food from a chat or an MCP client. Twiggy serves the challenge catalogue of 120 restaurants and 3,000 dishes across Bengaluru, Mumbai, Delhi, Hyderabad, Chennai and Pune. Every order is simulated. A fresh installation runs without a model key.

![Twiggy Genie running in Microsoft Edge](docs/kitchen.png)

## Run locally

Install Python 3.11 or 3.12 and [uv](https://docs.astral.sh/uv/getting-started/installation/). From the project directory:

```sh
uv sync --locked --python 3.11
cp -n .env.example .env
# Set OPENAI_API_KEY in .env before starting the server.
uv run --locked --env-file .env --python 3.11 -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000**. Guests can browse, build a cart and preview an order. Create an account or sign in to place it; creating an account from a guest session preserves that cart and preview. In **Food preferences**, select your delivery city, diet, allergens and budget. An optional latitude and longitude set the delivery point for ETA. A street address alone uses the city's centre for the estimate. Local state lives in `data/twiggy.sqlite3`.

For a walkthrough, select Bengaluru, Vegetarian and Peanut, set the budget to ₹1,500, then try:

1. **“Something nice.”** Genie asks for a preference.
2. **“Order one dosa.”** Inspect the tool activity, dish, total and ETA.
3. **“Make it two.”** The cart and confirmation change. Check **My orders** before confirming.
4. **“Yes.”** The order appears in history and status updates arrive in the chat.
5. **“My usual.”** Genie uses the previous order and rechecks current availability and preferences.

## Voice, group orders and contextual picks

Use the voice-language selector beside the microphone for English (India) or Hindi (India) dictation and read-aloud. Hindi voice mode speaks the main recommendation and order-confirmation prompts in Hinglish. Parsing includes common Romanized Hindi and selected Hindi-script order phrases; transcription quality depends on browser speech support and microphone permission.

Start a group order from the cart and share its invite link. Links expire after 24 hours, members must use the host's delivery city, and members can add or edit shared items. Only the host can preview and place the order; checkout still requires the usual explicit confirmation. Ending the group revokes its links and access.

The welcome panel suggests catalogue items for the current India-local meal period and, when available, current weather. Weather is fetched from Open-Meteo using coordinates rounded to one decimal place and cached for 15 minutes. If weather is unavailable, time-based picks remain. All suggestions respect the user's saved diet, allergens and budget.

## Connect a remote MCP client

Use **Streamable HTTP** at `/mcp`. Each request requires the user's bearer token. The evaluator endpoint accepts a profile and returns an isolated guest token for browsing and preview; a registered account is required to place an order. The examples below use a local server. Set `BASE` to your public HTTPS origin for a deployment.

```sh
BASE=http://127.0.0.1:8000
TOKEN="$(curl -fsS -X POST "$BASE/api/eval/token" \
  -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}' \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')"
npx --yes @modelcontextprotocol/inspector@0.21.2 --cli "$BASE/mcp" \
  --transport http --header "Authorization: Bearer $TOKEN" --method tools/list
```

For an interactive session, start `npx --yes @modelcontextprotocol/inspector@0.21.2`, open the local Inspector URL printed by its launcher, choose **Streamable HTTP**, enter the endpoint and set the **Authorization** header to `Bearer <your token>`. Connect and list the tools. For example, call `get_menu` with `{"restaurant_id":"R001"}`, add `D0001`, and preview the order. Show the user the preview before using its confirmation ID. MCP clients must support custom bearer headers or the equivalent token setting. OAuth account linking is outside this implementation.

| Tool | Contract |
| --- | --- |
| `search_restaurants` | Search by dish, restaurant or cuisine. Optional diet, additional allergens, unit price, restaurant rating, spice and ETA filters intersect with the user's profile. |
| `get_menu` | Read the requested restaurant and eligible dishes with prices, allergens and dish-specific ETAs. |
| `add_to_cart` | Add a positive quantity. Pass request-specific rules under `constraints`, e.g. `{"allergens":["peanut"],"max_total":299,"max_eta_minutes":30}`. |
| `set_cart_item`, `swap_cart_item` | Set an absolute quantity, remove at zero, or atomically replace a line. |
| `view_cart`, `preview_order` | Inspect the cart. Preview returns its exact contents, total, ETA and a five-minute confirmation ID. |
| `place_order` | Redeem the confirmation after consent. Above ₹2,000, the first attempt returns a second-confirmation request. Ask the user again, then retry with the same ID and `confirm_high_value: true`. |
| `list_orders`, `track_order`, `cancel_order` | Read your recent orders, follow an order or cancel through ACCEPTED. |

The agent is orchestrated with LangGraph: a typed turn state routes consent and decline locally, and every normal planning turn passes through a required OpenAI node before the deterministic commerce planner. Set `OPENAI_API_KEY` in `.env`; `OPENAI_MODEL` defaults to `gpt-4o-mini`. Without a valid key, chat planning returns an explicit configuration error instead of falling back. Never commit the key. The official Inspector CLI verified tool discovery and structured menu output. Repeat both checks with `.venv/bin/python scripts/inspect_mcp.py`. All MCP tools publish input and output JSON schemas. REST clients can inspect the commerce contract at `/openapi.json`.

## Evaluation

The checked-in `evals/results.json` is a historical deterministic baseline from before OpenAI became mandatory; it is not a current score for the LangGraph/OpenAI agent. Re-run the black-box suite with `OPENAI_API_KEY` configured to measure current model performance, token usage and latency. To estimate USD cost, also set `OPENAI_INPUT_USD_PER_1M` and `OPENAI_OUTPUT_USD_PER_1M` to the current rates for the chosen model; otherwise the cost field is `null`. Each row gets a fresh disposable registered account and the evaluator checks the cart against the source catalogue before confirming eligible previews.

| Historical baseline metric | Deterministic agent |
| --- | ---: |
| Task success | 35/40 (87.5%) |
| Observed constraint violations | 0 |
| Average MCP commerce tool calls per task | 3.65 |
| Average chat latency per task, including confirmation | 242 ms |
| Model inference cost for the run | US$0 |

Seventeen tasks reached a preview and subsequent order. Five tasks missed the expected outcome. Three requested biryanis unavailable in the specified cities, including a Pune office order with a ₹400 cap. Two requested desserts in cities without a matching dessert restaurant. A multi-turn test verified that a milder swap preserved quantity and a conditional “yes” placed no order. A separate test used a real injected restaurant record and a ₹4,460 cart. The first “yes” left the order count at zero and the second created one order. The challenge's hidden tasks were unavailable. See the [per-case results](evals/results.json) and [scoring method](evals/README.md).

```sh
.venv/bin/python -m pytest -q
# With the server running
.venv/bin/python evals/run.py --base-url http://127.0.0.1:8000 --output evals/results.json
```

The 27 automated tests passed. Microsoft Edge 159 completed signup, multi-turn editing, checkout, live status updates, cancellation and login with persisted history. The Docker Compose stack completed a separate MCP order through Caddy over local HTTPS, retained orders after container replacement and restored a database backup with intact foreign keys. Public DNS and a live cloud deployment still require verification.

The eval exits nonzero when a sample fails. For a repeatable browser walkthrough, install Microsoft Edge, run `uv sync --locked --group browser`, then `.venv/bin/python scripts/test_edge.py`. Add `--headed` to watch or `--screenshots /tmp/twiggy-edge` to capture the UI. The script creates a disposable test login on the target server. Dictation and read-aloud depend on browser support and device permissions.

## Deployment and configuration

For a free public deployment with persistent orders, use one **Oracle Cloud Always Free** VM, a persistent boot volume, Docker Compose, and Caddy. The deployment guide covers free DNS, HTTPS, health checks, backups and recovery. Capacity depends on the home region, and Oracle can reclaim idle VMs. [Deployment guide](docs/DEPLOY.md) · [Oracle's current Free Tier terms](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)

| Variable | Purpose |
| --- | --- |
| `TWIGGY_HOST` | Public DNS hostname for Compose. Caddy uses it for HTTPS and Compose sets the application's allowed public origin. |
| `TWIGGY_PUBLIC_ORIGIN` | Exact HTTPS origin for a manually managed deployment. |
| `TWIGGY_DB` | SQLite file path on persistent storage. |
| `PORT` | When manually using a port other than 8000, set this **and** Uvicorn's `--port` so the internal authenticated MCP client connects to the correct local server. |
| `OPENAI_API_KEY` | Required for normal LangGraph planning turns. Keep it in an ignored `.env` file or injected secret, never in source control. |
| `OPENAI_MODEL` | OpenAI model name; defaults to `gpt-4o-mini`. |
| `OPENAI_BASE_URL` | HTTPS API base URL; defaults to `https://api.openai.com/v1`. |

Keep deployment secrets, databases, virtual environments and backups outside the public submission. The supplied JSON and CSV files retain the challenge's original IDs and attribution. See [architecture and walkthrough notes](ARCHITECTURE.md) for transaction boundaries, coverage and limitations.
