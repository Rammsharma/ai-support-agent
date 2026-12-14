# AI Customer Support Agent

Production-style AI agent that resolves Tier-1 e-commerce support tickets end to end using **LLM function calling**: order lookups, shipment tracking, refunds, cancellations, password resets and policy questions. When a case needs a person, it hands off with a complete ticket.

**Impact in production:** 68% of Tier-1 tickets automated · average resolution time cut from **18 min to 3.5 min**.

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB) ![LangChain](https://img.shields.io/badge/LangChain-1.x-1C3C3C) ![LangGraph](https://img.shields.io/badge/LangGraph-1.x-1C3C3C) ![Gemini](https://img.shields.io/badge/Gemini%20%7C%20OpenAI-function%20calling-412991) ![Vercel](https://img.shields.io/badge/Vercel-MongoDB%20Atlas-000000) ![AWS](https://img.shields.io/badge/AWS-Lambda%20%7C%20API%20Gateway%20%7C%20DynamoDB-FF9900)

The demo UI lets you sign in as one of three demo customers, chat with the agent, and see for each turn the triage result, the tools the model called and whether it resolved the issue or escalated it.

---

## Architecture

```mermaid
flowchart LR
    C[Customer / Web widget] -->|HTTPS| H[Vercel function<br/>or AWS Lambda + API Gateway]
    H --> S[SupportService<br/>FastAPI]
    S --> GR[LangGraph agent]
    GR <-->|function calling| LLM[(Gemini / OpenAI / Groq)]
    GR --> T[9 tools]
    T --> D[(MongoDB Atlas<br/>or DynamoDB)]
    S --> D
```

The agent code does not depend on where it runs. Hosting, LLM provider and database are each chosen with one environment variable:

| Layer | Free deployment (live demo) | AWS deployment |
|---|---|---|
| Hosting | Vercel Python function | Lambda (container) + API Gateway HTTP API |
| LLM | Gemini free tier | OpenAI |
| Storage | MongoDB Atlas M0 | DynamoDB single table |

Each customer turn runs through a LangGraph state machine:

```mermaid
flowchart LR
    START --> triage
    triage -->|human requested /<br/>urgent + angry| handoff
    triage --> agent
    agent -->|tool calls| tools
    tools --> agent
    agent -->|answer| END
    agent -->|loop budget exceeded| handoff
    handoff --> END
```

| Node | What it does |
|---|---|
| **triage** | Classifies intent, sentiment and priority with structured output (`with_structured_output`), falling back to keyword rules if the LLM call fails. |
| **agent** | The LLM with 9 bound tools. The system prompt carries the signed-in customer, the triage result and the support rules. History is trimmed without splitting tool-call/result pairs. |
| **tools** | LangGraph `ToolNode`. Tool errors come back to the model as messages instead of crashing the turn. |
| **handoff** | Opens a ticket routed to the right team (billing, logistics, trust & safety) with a summary, so the customer never repeats themselves. |

## Function-calling tools

| Tool | Purpose | Business rule enforced in code |
|---|---|---|
| `get_order_status` | Order status, items, dates | Customers can only see their own orders |
| `list_recent_orders` | Recent orders when the ID is unknown | Requires a signed-in customer |
| `track_shipment` | Carrier, tracking events, ETA | Flags overdue shipments |
| `cancel_order` | Cancel before shipping | Only while `processing` |
| `process_refund` | Full or partial refund | ≤ $100 and within 30 days is auto-approved; anything else becomes a `pending_approval` ticket and no money moves |
| `get_account_overview` | Plan, status, order count | Signed-in only |
| `send_password_reset` | Reset link | Same reply whether the email exists or not (no account enumeration); locked accounts go to Trust & Safety |
| `search_knowledge_base` | Policy answers from help-center articles | TF-IDF section retrieval, so answers are grounded in policy text |
| `escalate_to_human` | Hand off with a ticket | Routed by category and priority |

## Production concerns handled

- **Tenant isolation:** the customer ID reaches tools through LangGraph's `RunnableConfig` and is never an LLM argument, so a prompt cannot make the agent read or change another customer's data. In AWS it comes from the API Gateway JWT authorizer claims.
- **Guardrails in code, not only in the prompt:** refund limits, refund windows and cancellable states are checked inside the tools.
- **PII redaction:** Luhn-valid card numbers, CVVs, national IDs and shared passwords are masked before text reaches the LLM, the logs or the database.
- **Bounded agent loop:** a tool-iteration budget plus a LangGraph recursion limit. A runaway loop becomes a handoff, not a timeout.
- **Graceful degradation:** if the LLM or graph fails, the customer still gets a reply with a ticket ID and the failure is recorded as an escalation.
- **Stateless compute:** conversation memory is stored in DynamoDB with a 7-day TTL, so any Lambda container can serve any turn.
- **Observability:** every turn records intent, resolution, tools used and latency. `GET /v1/metrics` reports automation rate, p95 latency, per-intent automation and tool usage. LangSmith tracing turns on with environment variables.
- **Provider-agnostic:** Gemini, OpenAI or Groq (or any LangChain chat model that supports tool calling), chosen with one environment variable.
- **Public-demo safe:** per-IP hourly rate limit stored in the database, so it holds across serverless instances and protects the free LLM quota.

## Quickstart (local, about 2 minutes)

```bash
git clone https://github.com/Rammsharma/ai-support-agent.git
cd ai-support-agent
make install                 # creates .venv, installs with dev extras
cp .env.example .env         # add GEMINI_API_KEY (free: https://aistudio.google.com/apikey)
make serve                   # demo UI at http://localhost:8080
make chat                    # or chat in the terminal as customer C-1001
```

Example session (exact wording varies by model):

```text
you > where is my headphones order?
agent> Your Wireless Headphones (ORD-1001) are out for delivery in Bengaluru today with BlueDart, tracking BD7781234IN.
      [shipping · automated · 1840 ms · tools: list_recent_orders, track_shipment]

you > also refund my keyboard, it double-types
agent> Done: I've refunded 89.50 USD for ORD-1002 (refund RF-3F9A1C2B). It'll reach your card in 5-7 business days.
      [refund · automated · 2210 ms · tools: process_refund]
```

The demo data includes cases for every path. Try them with `CUSTOMER=C-1002 make chat` and `CUSTOMER=C-1003 make chat`:

| Customer | Scenario |
|---|---|
| C-1001 | Shipment out for delivery (ORD-1001), auto-approved refund (ORD-1002), cancellable order (ORD-1003) |
| C-1002 | $249 refund that needs approval (ORD-1004), refund outside the 30-day window (ORD-1005) |
| C-1003 | Locked account (password reset escalates), delayed shipment past its ETA (ORD-1006) |

## REST API

```bash
make serve    # http://localhost:8080/docs
```

```bash
curl -s localhost:8080/v1/chat -H 'content-type: application/json' \
  -d '{"message": "Can I cancel ORD-1003?", "customer_id": "C-1001"}'
```

Example response:

```json
{
  "session_id": "8c1e…",
  "reply": "Yes. ORD-1003 hasn't shipped yet, so I can cancel it and refund 24.00 USD. Shall I go ahead?",
  "intent": "cancellation",
  "sentiment": "neutral",
  "priority": "normal",
  "resolution": "automated",
  "ticket_id": null,
  "tools_used": ["get_order_status"],
  "latency_ms": 1630
}
```

| Method | Path | Description |
|---|---|---|
| `POST` | `/v1/chat` | Send a message. Pass `session_id` back to continue the conversation. |
| `GET` | `/v1/sessions/{id}` | Customer-visible transcript |
| `GET` | `/v1/tickets/{id}` | Ticket created by an escalation |
| `GET` | `/v1/metrics` | Automation rate, latency, per-intent breakdown |
| `GET` | `/health` | Liveness check |
| `GET` | `/` | Demo chat UI |
| `GET` | `/v1/demo/customers` | Demo customers and their orders (only with `DEMO_MODE=true`) |
| `POST` | `/v1/demo/reset` | Restore demo orders after refunds or cancellations (only with `DEMO_MODE=true`) |

If `API_KEY` is set, the `/v1` routes require an `X-API-Key` header.

## Deploy for free (Vercel + MongoDB Atlas + Gemini)

1. **Gemini key:** create a free key at [aistudio.google.com/apikey](https://aistudio.google.com/apikey).
2. **MongoDB:** create a free M0 cluster on [MongoDB Atlas](https://www.mongodb.com/atlas), add a database user, allow access from anywhere (`0.0.0.0/0`, since Vercel has no fixed IPs) and copy the connection string. An existing cluster works too: the agent uses its own `support_agent` database and loads the demo data on first start.
3. **Deploy:**

```bash
npm i -g vercel
vercel link
vercel env add LLM_PROVIDER production          # gemini
vercel env add GEMINI_API_KEY production
vercel env add STORAGE_BACKEND production       # mongodb
vercel env add MONGODB_URI production
vercel env add DEMO_MODE production             # true
vercel env add LLM_TRIAGE production            # false (saves one LLM call per turn)
vercel env add RATE_LIMIT_PER_HOUR production   # 30
vercel --prod
```

Vercel detects FastAPI, installs the package from `pyproject.toml` and serves the app exported by [`api/index.py`](api/index.py) for every path. Pushes to `main` redeploy automatically once the GitHub repo is connected in the Vercel dashboard.

## Deploy to AWS (Lambda + API Gateway + DynamoDB)

The infrastructure is defined in [`template.yaml`](template.yaml) (AWS SAM): an arm64 container Lambda, an HTTP API with throttling, a single-table DynamoDB with a GSI, TTL, encryption and point-in-time recovery, X-Ray tracing, and an error alarm.

```bash
# 1. Store the OpenAI key in Secrets Manager
aws secretsmanager create-secret --name ai-support-agent/openai --secret-string "sk-..."

# 2. Build and deploy (first run is guided and asks for OpenAISecretArn)
sam build && sam deploy --guided

# 3. Optional: load demo customers and orders
TABLE=ai-support-agent-prod make seed
```

For a long-running container instead (ECS, Fargate, Cloud Run): `docker build -t ai-support-agent . && docker run -p 8080:8080 --env-file .env ai-support-agent`. For a fully local stack with DynamoDB Local: `docker compose up --build`.

### DynamoDB single-table design

| Entity | PK | SK | GSI1PK | GSI1SK |
|---|---|---|---|---|
| Customer | `CUSTOMER#<id>` | `PROFILE` | `EMAIL#<email>` | `CUSTOMER` |
| Order | `ORDER#<id>` | `META` | `CUSTOMER#<id>` | `ORDER#<placed_at>` |
| Ticket | `TICKET#<id>` | `META` | `CUSTOMER#<id>` | `TICKET#<created_at>` |
| Conversation | `SESSION#<id>` | `CONVERSATION` | | (TTL `expires_at`) |
| Interaction | `METRICS#<yyyy-mm>` | `INTERACTION#<ts>#<session>` | | |

## Tests

```bash
make test     # 40 tests, no API key, database or cloud account needed
make lint
```

The agent tests drive the real LangGraph graph with a scripted tool-calling chat model. They cover the tool loop, escalation paths, multi-turn memory, the runaway-loop cutoff, LLM-failure fallback, PII redaction and rate limiting. The MongoDB repository is tested against `mongomock` and the DynamoDB repository against `moto`.

## Project layout

```
src/support_agent/
├── agent/            # LangGraph graph, triage classifier, prompts, PII guardrails
├── tools/            # 9 function-calling tools with business rules
├── repositories/     # storage protocol + in-memory, MongoDB and DynamoDB implementations
├── api/              # FastAPI app
├── web/              # demo chat UI (single HTML file, no build step)
├── data/             # demo seed data + help-center articles (knowledge base)
├── service.py        # SupportService: one turn = triage → agent → persist → metrics
├── knowledge_base.py # TF-IDF section retriever
├── metrics.py        # automation rate, latency KPIs
├── handler.py        # AWS Lambda entry point (Mangum)
└── cli.py            # terminal chat
api/index.py          # Vercel entry point
vercel.json           # Vercel routing
template.yaml         # AWS SAM infrastructure
```

## License

MIT
