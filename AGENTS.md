# AGENTS.md

Guidance for coding agents working in `cedar-trail-support-agent`.

## Core Rules
- **Strictly synthetic data:** Cedar Trail Outfitters is fictional. Never commit real customer
  records, real credentials, `.env` files, or proprietary/internal URLs or identifiers. Use
  `@example.com` emails and `555-01xx` phone numbers in tests.
- **No bare `print()`:** Use Python `logging` (formatted as redacted JSON by
  `cedar_trail_support/logging_utils.py`).
- **ADK plugin signatures:** `BasePlugin` hooks use keyword-only `tool_args` and `result` (unlike
  agent-level callbacks). `FunctionTool` `require_confirmation` callables receive the wrapped
  tool's full preprocessed keyword arguments.
- **PII boundary:** Scrub PII before persisting logs, escalation tickets, or long-term memory.
- **Schema contracts:** Every tool in `cedar_trail_support/tools.py` must validate inputs with a
  Pydantic `StrictModel` in `schemas.py` and return a guided `ToolErrorResponse` on failure instead
  of raising raw exceptions.

## Common Commands
```bash
ruff check . && ruff format --check .
pytest -v
adk web .
adk eval cedar_trail_support eval/customer_service.evalset.json --config_file_path eval/test_config.json --print_detailed_results
terraform -chdir=deployment/terraform fmt -check && terraform -chdir=deployment/terraform validate
```
