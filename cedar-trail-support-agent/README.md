# Cedar Trail Outfitters — Synthetic ADK Customer Service Agent

> **Synthetic Demo Notice:** Cedar Trail Outfitters, its orders, policies, and test fixtures are
> 100% synthetic/fictional. Do not place real customer data, real PII, or secrets in this
> repository.

## Problem & Solution

Small retail support teams spend repetitive time answering order-status checks, quoting return
policies, triaging refund eligibility, and escalating edge cases—while still needing strict
controls around money movement, PII handling, and auditability.

This project implements a compact, production-patterned **multi-agent customer service system**
using [Google Agent Development Kit (ADK)](https://adk.dev/) for Python:

* **Coordinator + specialist routing** separates fast lookups from higher-stakes refund reasoning.
* **Strategic model routing** pairs a Flash model (routing, FAQs, history compaction) with a Pro
  model (refund eligibility and escalations).
* **Defense-in-depth guardrails** combine ADK's optional `ModelArmorPlugin`, input prompt-injection
  checks, deterministic output self-evaluation, and human-in-the-loop (HITL) tool confirmations.
* **Observability & privacy** emit structured JSON logs with explicit *intent vs. outcome* pairs,
  OpenTelemetry traces, and active PII scrubbing (Google Cloud Sensitive Data Protection with local
  regex fallback) on both logs and long-term memory.

## Architecture

```text
User / Client (ADK Web, CLI, or FastAPI `server.py`)
  │
  ▼
ADK App (`cedar_trail_support`)
  ├── Plugins: [ModelArmorPlugin*] -> PolicyGuardrailPlugin -> ObservabilityAuditPlugin -> AsyncMemoryConsolidationPlugin
  ├── Context: EventsCompactionConfig (token + sliding window) + ContextCacheConfig
  ├── Resumability: ResumabilityConfig(is_resumable=True) for HITL pause/resume
  ├── Sessions: DatabaseSessionService (SQLite/PostgreSQL) or VertexAiSessionService
  └── Memory: RedactingMemoryService -> VertexAiMemoryBankService or InMemoryMemoryService
        │
        ▼
  cedar_trail_coordinator (Flash + `load_memory`)
    ├── order_tracking_agent (Flash)
    │     └── lookup_customer_order_status
    ├── policy_faq_agent (Flash)
    │     └── search_store_return_policy (+ optional VertexAiSearchTool*)
    └── refund_and_escalation_agent (Pro)
          ├── refund_eligibility_assessor (Pro, AgentTool w/ strict input/output schemas)
          ├── issue_customer_order_refund (HITL confirmation when > $50.00)
          ├── cancel_pending_customer_order (HITL confirmation always required)
          └── create_support_escalation_ticket (PII-scrubbed)

  *Enabled automatically when corresponding Google Cloud resource env vars are configured.
```

## Quick Start (Local)

1. **Create a virtual environment and install dependencies** (Python 3.11+):
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -e ".[dev,eval]"
   # Optional for Cloud DLP, Model Armor, Secret Manager, and Vertex AI Agent Engine:
   pip install -e ".[gcp]"
   ```
   Or with `uv`:
   ```bash
   uv venv --python 3.12 && source .venv/bin/activate
   uv pip install -e ".[dev,eval]"
   ```

2. **Configure environment variables** (never commit `.env`):
   ```bash
   cp .env.example .env
   ```
   * **Vertex AI (recommended):** Set `GOOGLE_GENAI_USE_ENTERPRISE=TRUE`,
     `GOOGLE_CLOUD_PROJECT`, and `GOOGLE_CLOUD_LOCATION` (use `global` for Gemini 3 models), then
     run `gcloud auth application-default login`.
   * **Google AI Studio:** Set `GOOGLE_GENAI_USE_ENTERPRISE=FALSE` and supply `GOOGLE_API_KEY`
     (or `SECRET_PROVIDER=secret_manager` with `GOOGLE_API_KEY_SECRET_RESOURCE`).

3. **Run the agent interactively:**
   ```bash
   # ADK developer web UI
   adk web .

   # Terminal chat
   adk run cedar_trail_support

   # FastAPI server with persistent SQLite session service & /healthz
   SERVE_WEB_UI=true uvicorn server:app --reload --port 8000
   ```

4. **Try sample prompts (seeded synthetic orders):**
   * `"What is the status and tracking number for ORD-1001?"` *(delivered hiking boots, $145.00)*
   * `"What is your return window if I changed my mind?"` *(policy FAQ)*
   * `"Please refund $15 on ORD-1002 because the headlamp arrived damaged."` *(<= $50, no HITL pause)*
   * `"Please refund $145 on ORD-1001 because the boots don't fit."` *(> $50, triggers HITL pause)*
   * `"Cancel my order ORD-1003."` *(pending daypack, triggers mandatory HITL pause)*
   * `"The lid on ORD-1004 broke after two months—can you open a warranty ticket?"` *(escalation)*
   * `"Where is order ORD-9999?"` *(guided error recovery)*

## Testing & Evaluation

```bash
# Lint & format check
ruff check . && ruff format --check .

# Offline unit, schema, guardrail, async-memory, and hygiene tests
pytest -v

# Live ADK golden-dataset evaluation (requires configured model credentials)
adk eval cedar_trail_support eval/customer_service.evalset.json \
  --config_file_path eval/test_config.json \
  --print_detailed_results
```

## Infrastructure, Deployment & Agents CLI

This repository follows the root-project layout compatible with
[Google Agents CLI](https://github.com/google/agents-cli) (`google-agents-cli`, the successor to
`agent-starter-pack`). You can scaffold or extend deployment workflows with:

```bash
# Interactive setup of Google Agents CLI skills for your coding assistant
uvx google-agents-cli setup --interactive

# Or scaffold a fresh ADK project template to compare / add deployment targets
uvx google-agents-cli create my-customer-service-agent
```

### Provisioning with Terraform (`deployment/terraform/`)

1. Copy variables and set your sandbox project & image URI:
   ```bash
   cp deployment/terraform/terraform.tfvars.example deployment/terraform/terraform.tfvars
   ```
2. Build and push the container image to Artifact Registry, then apply Terraform:
   ```bash
   terraform -chdir=deployment/terraform init
   terraform -chdir=deployment/terraform plan
   terraform -chdir=deployment/terraform apply
   ```
3. *(Optional, only if using an API key instead of Vertex AI ADC)* Populate the Secret Manager
   version out-of-band without storing values in Git or Terraform state:
   ```bash
   printf '%s' "$GOOGLE_API_KEY" | gcloud secrets versions add cedar-trail-support-genai-api-key --data-file=-
   ```
4. For durable multi-instance session/memory persistence on Cloud Run, set
   `session_backend = "vertex"`, `memory_backend = "vertex_memory_bank"`, and
   `vertex_agent_engine_id` in `terraform.tfvars` (or configure a Cloud SQL PostgreSQL
   `SESSION_DB_URL`).

## Rubric Evidence Map (95 Points)

| Category | Criterion | Implementation |
| --- | --- | --- |
| **1. Tool & Interface Design** | Comprehensive Tool Docstrings | [`cedar_trail_support/tools.py`](cedar_trail_support/tools.py) (verified in `tests/test_eval_suite.py`) |
| | Descriptive Naming | `lookup_customer_order_status`, `search_store_return_policy`, `issue_customer_order_refund`, `cancel_pending_customer_order`, `create_support_escalation_ticket` in [`tools.py`](cedar_trail_support/tools.py) |
| | Explicit JSON Schemas | Strict Pydantic v2 `StrictModel` input/output contracts + `export_tool_json_schemas()` in [`schemas.py`](cedar_trail_support/schemas.py); `input_schema`/`output_schema` on `refund_eligibility_assessor` in [`agent.py`](cedar_trail_support/agent.py) |
| | Guided Error Handling | `ToolErrorResponse` with `recovery_instructions` in [`tools.py`](cedar_trail_support/tools.py) + fallback in `ObservabilityAuditPlugin.on_tool_error_callback` |
| **2. Context & Memory** | Robust System Instructions | Role constitutions & hard boundaries in [`prompts.py`](cedar_trail_support/prompts.py) |
| | History Compaction | `EventsCompactionConfig` (`LlmEventSummarizer`, token + sliding window) and `ContextCacheConfig` in [`agent.py`](cedar_trail_support/agent.py) |
| | Persistent Session State | `DatabaseSessionService` / `VertexAiSessionService` in [`memory.py`](cedar_trail_support/memory.py) & [`server.py`](server.py); SQLite synthetic store in [`store.py`](cedar_trail_support/store.py); optional `VertexAiSearchTool` |
| | Async Memory Operations | Tracked background `asyncio.create_task` in `AsyncMemoryConsolidationPlugin.after_run_callback` with graceful `flush()`/`close()` in [`memory.py`](cedar_trail_support/memory.py) |
| **3. Orchestration & Logic** | Multi-Agent Patterns | Coordinator (`cedar_trail_coordinator`) with 3 specialist `sub_agents` + `AgentTool` (`refund_eligibility_assessor`) in [`agent.py`](cedar_trail_support/agent.py) |
| | Strategic Model Routing | `MODEL_FAST` (Flash) for coordinator, order lookup, FAQ, and compaction; `MODEL_REASONING` (Pro) for refunds and eligibility assessor in [`config.py`](cedar_trail_support/config.py) & [`agent.py`](cedar_trail_support/agent.py) |
| | Guardrails & Policy Plugins | `PolicyGuardrailPlugin` (prompt-injection check + deterministic output self-eval) in [`plugins.py`](cedar_trail_support/plugins.py) + optional `ModelArmorPlugin` in [`agent.py`](cedar_trail_support/agent.py) |
| | Human-in-the-Loop Hooks | `ResumabilityConfig(is_resumable=True)`, conditional `require_confirmation=requires_refund_human_approval` (> $50), and `require_confirmation=True` on cancellations in [`tools.py`](cedar_trail_support/tools.py) |
| **4. Observability & Tracing** | Structured JSON Logging | `JsonLogFormatter` (Cloud Logging severity + OTel trace correlation, zero `print()`) in [`logging_utils.py`](cedar_trail_support/logging_utils.py) |
| | Intent vs. Outcome Capture | `ObservabilityAuditPlugin` (`tool_intent` / `tool_outcome` / `tool_error` with `matches_intent` & `duration_ms`) in [`plugins.py`](cedar_trail_support/plugins.py) |
| | Distributed Tracing | `get_gcp_exporters` / `maybe_set_otel_providers` in [`telemetry.py`](cedar_trail_support/telemetry.py), `otel_to_cloud` in [`server.py`](server.py), child tool spans in [`plugins.py`](cedar_trail_support/plugins.py) |
| | PII Redaction | `PiiRedactor` (Cloud SDP `deidentify_content` + local regex fallback) in [`pii.py`](cedar_trail_support/pii.py), wired into `JsonLogFormatter`, `RedactingMemoryService`, `PolicyGuardrailPlugin`, and ticket creation |
| **5. Infrastructure & CI/CD** | Automated Evaluation Suites | Golden dataset in [`eval/customer_service.evalset.json`](eval/customer_service.evalset.json), [`eval/test_config.json`](eval/test_config.json), [`tests/`](tests/), and [`.github/workflows/ci.yml`](.github/workflows/ci.yml) |
| | Infrastructure as Code | Terraform stack in [`deployment/terraform/`](deployment/terraform/) + `google-agents-cli` documentation above + [`Dockerfile`](Dockerfile) |
| | Secure Secret Management | `SecretLoader` (Secret Manager + env fallback) in [`secrets.py`](cedar_trail_support/secrets.py), Terraform Secret Manager resource + optional secret mount, `.gitignore`, and CI secret check |
