# How Twiggy Genie places an order

A single Python ASGI service serves the kitchen UI, commerce API and remote MCP endpoint. The web agent is an actual MCP client. External assistants and the web app reach the same transaction functions, with the same user-scoped validation.

```mermaid
flowchart TD
    Browser["Genie web UI"] -->|chat / SSE| Agent["LangGraph turn graph"]
    Browser -->|cart, profile, order events| API["Commerce HTTP routes"]
    Agent -->|loopback HTTP + user bearer| MCP["Official MCP SDK at /mcp"]
    Client["Inspector or other MCP client"] -->|Streamable HTTP + user bearer| MCP
    MCP --> Service["Commerce transactions and profile policy"]
    API --> Service
    Service --> DB[("SQLite, WAL, persistent volume")]
    Agent -->|unrecognized food phrasing, optional| Model["Configured language interpreter"]
```

## Request and identity

The public evaluation route issues a fresh isolated account for each profile. Its bearer can place simulated personal orders through the usual confirmation flow. The account, token and orders are disposable and eligible for cleanup after 24 hours. Ordinary browser guests can browse, build a cart and preview. They sign up or log in to place orders. Signup can upgrade the active guest ID in place. Keeping the same food and delivery profile preserves the cart and preview. Registered accounts sign in with an email and a password protected by salted PBKDF2-HMAC-SHA256 with 600,000 iterations. Sessions use 32-byte random secrets. The session table stores token digests, expiration times and user IDs. Both REST and MCP resolve the bearer to its owning user before dispatch. Logout revokes that token.

Group hosts must be registered. Invited guests can contribute to shared carts. Group orders use separate shared-cart rows, expiring 24-hour invite digests and member records. Membership is checked at the HTTP/MCP boundary and again in the transaction. Adding portions or increasing another contributor’s line checks the acting member’s diet, allergens and spending limit. The host’s budget caps the entire shared cart. Only the host can preview and place the group order.

The browser stores its bearer and active group ID in tab-scoped session storage. Group invite secrets are carried in URL fragments, not sent in HTTP requests, and are stored only as digests on the server. Static assets come from the same origin. Application code uses text nodes for catalogue strings and chat output. The service sets a content security policy, limits request bodies and rate-limits public credential-issuance, group issuance/joining and chat routes. Host and MCP origin allowlists include the configured public hostname. Compose exposes Caddy, binds the app to a private network, and trusts forwarded client addresses from that proxy. Never share bearer tokens or database snapshots in a repository.

MCP POST requests also have a per-user rate limit. A server-generated request ID connects HTTP status and response-header timing to the commerce tool outcome and execution time. Readiness checks the SQLite connection and both catalogue counts after the MCP session manager starts. A SQLite snapshot restore preserves business history and clears sessions, pending checkout previews and any interrupted chat turn lease. See the [deployment guide](docs/DEPLOY.md).

## Catalogue, location and order policy

The importer allowlists structured fields, seeds fixtures once inside a transaction and preserves the original IDs. It drops free-form restaurant descriptions, including the injected descriptions. A menu name can label a choice but cannot select a tool, change a budget or authorize checkout.

- **Diet and allergens.** The policy intersects saved preferences and request-level constraints. Jain requires both vegetarian status and the Jain flag. Eggetarian permits egg and vegetarian dishes. Unknown allergen labels are rejected. These guarantees use catalogue metadata. Cross-contact, bespoke preparation and ingredients outside the labelled dataset cannot be verified.
- **Price.** Prices use integer rupees. A cart has one restaurant and a hard budget on the sum of price times quantity. The fixture has no delivery fees or tax schedule. The agent interprets “under ₹300” as at most ₹299. A high-value acknowledgement cannot override the budget.
- **Delivery.** A dish ETA is its preparation time plus the ceiling of great-circle distance divided by 25 km/h, expressed in minutes. A cart uses the longest dish preparation time plus one trip. The simulator assumes parallel kitchen preparation. Supplied coordinates take precedence over city-centre defaults. The dataset's `is_open` flag determines orderability.
- **Consistency.** SQLite transactions enable foreign keys and serialize writers with `BEGIN IMMEDIATE`. Failed adds and swaps roll back. Edits recheck the whole cart. Profile changes invalidate previews and clear a cart that has become ineligible.

## Confirmation and replay

1. `preview_order` validates the current cart and writes an expiring confirmation digest, cart revision, and snapshot with the delivery address and coordinates. A newer preview replaces the previous one.
2. Genie displays the items, quantities, restaurant, total and ETA from that exact preview. It saves the pending action in the user's server-side conversation. A changed cart invalidates the confirmation even if the user types “yes” to the old message.
3. The next affirmative turn may call `place_order`. Commerce verifies ownership, expiry, revision, the cart contents, and the delivery address. It rechecks the current policy and open status. Above ₹2,000 it records a first acknowledgement and requires a second call after the additional question.
4. A successful write inserts an immutable order snapshot with its delivery address, empties the cart and consumes the preview in one transaction. Two simultaneous confirmations can produce at most one order.

The server enforces the confirmation protocol. Genie also enforces user-visible consent. An external MCP client is responsible for presenting its preview and asking the human. If a network response is lost after commit, query order history before retrying.

## Ask, edit or act

LangGraph owns turn routing across preparation, explicit consent, decline and the deterministic planner nodes. The planner maps food vocabulary, quantities, budgets, time, allergens and dietary requests into typed MCP tool calls. It normalizes common Hinglish phrases and a limited Hindi-script vocabulary; arbitrary multilingual conversation is not supported. Browser speech recognition and speech synthesis offer en-IN and hi-IN locale choices. A browse request produces a recommendation. An actionable ordering request can add a compatible selection and present a preview. A request without enough information elicits a single question. Quantity changes and swaps use the actual cart. An unavailable match leaves the choice with the user. “My usual” uses the authenticated user's previous order, then rechecks current eligibility. The welcome panel offers India-local meal-period picks and optionally weather-based alternatives, filtered through the saved profile and catalogue. Weather requests send coordinates rounded to 0.1 degrees to Open-Meteo, cache results for 15 minutes, and fall back to time-only picks when unavailable.

A preference-only message records the limits and asks what the user would like to eat. Genie uses the same allergen vocabulary as the account and cart rules. Unsupported allergy exclusions block ordering until the user explicitly starts a new search. Phrases that approve placement and cancellation apply only to their corresponding pending actions.

Genie uses the local planner for understood requests. A model configured with `OPENAI_API_KEY` and `OPENAI_MODEL` can suggest an allowlisted dish or cuisine for unfamiliar phrasing. Genie asks the user before running that search. A missing key or an unavailable provider leaves the local ordering workflow usable. A personal cart and a group cart each require their own proposal and approval.

Chat streams tool starts, tool completions and reply text. A crash-recoverable per-user lease serializes chat turns. Each browser turn carries the last conversation revision it displayed. If another tab changes the preview first, the old tab receives a conflict, reloads the conversation and asks the user to review again. Pending consent is removed from durable state before dispatch so a dropped stream cannot reuse it on retry. User messages and assistant text are retained for the most recent 40 messages. An active order has its own SSE stream. Its state is derived from persisted placement time, advancing every 30 seconds through PLACED, ACCEPTED, PREPARING, OUT_FOR_DELIVERY and DELIVERED. Cancellation freezes the order before preparation. Restarting the process preserves progress without scheduling per-order timers.

## Walkthrough and operational boundaries

- **Demonstrate the guardrail.** Add D0001 to a Bengaluru vegetarian cart, preview, edit the quantity and attempt checkout with the old ID. Then obtain a new preview and confirm. Order history shows only the successful checkout.
- **Explain a real regression.** The evaluator bearer could preview a cart but needed a registered login to complete checkout. The evaluator now gets a disposable account with permission to place simulated orders after the same confirmation checks as registered accounts. Four sample tasks still request inventory missing from the specified city. The separate high-value test is recorded in the evaluation report.
- **Deploy one writer service.** SQLite on persistent local storage suits this single-instance simulation. Multi-host deployment would need a shared transactional database, coordinated limits and leases. Use the documented online snapshot and restore procedure. Real restaurant fulfilment, card payments and courier dispatch require additional integrations.
- **Key files.** HTTP entry points live in `app/main.py`, tool schemas in `app/schemas.py` and `app/mcp_server.py`, database initialization in `app/db.py`, credentials in `app/accounts.py`, policy in `app/policy.py`, transactions in `app/commerce.py`, and the agent in `app/genie.py`.
