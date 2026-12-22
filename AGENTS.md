# Project Agent Instructions (Python / Agentic AI)

## Execution Protocol (Mandatory)
1. **Plan & Pause:** Before creating, editing, or deleting any file, list the exact file paths you plan to touch and a 1-sentence reason for each. **Stop and wait for approval** unless the prompt explicitly says "execute" or "apply now".
2. **Verify Before Finishing:** Run type checking (`mypy` or `pyright`), linting (`ruff check`), and targeted `pytest` tests for modified modules before concluding. If a command fails, stop and state a 1-sentence hypothesis before attempting a fix.
3. **Scope Lock:** Only modify files directly required by the prompt. Read existing utilities (`rg`, `head`, `tail`) before writing new helpers.

## Agentic Architecture & Reliability Rules
- **Strict Tool Schemas:** Define every agent tool with explicit Pydantic (`BaseModel`) input/output schemas and clear field descriptions. Tools must return structured, deterministic dicts/models rather than unstructured prose.
- **Loop & Budget Guardrails:** Enforce explicit `max_steps` / iteration limits, request timeouts, and token/cost budgets on all agent loops—never allow unbounded `while` loops over LLM calls.
- **Structured LLM Outputs:** Use native structured outputs / Pydantic validation (`response_format`, `with_structured_output`, or `instructor`) instead of regex or string-splitting to parse LLM responses.
- **Prompt & Logic Separation:** Keep system prompts, prompt templates, and tool descriptions in dedicated prompt/constant modules, separate from orchestration and business logic.
- **Resilience & Observability:** Handle transient API/rate-limit errors with bounded backoff without swallowing schema validation errors. Never log API keys, auth tokens, or unredacted sensitive payloads.

## Python Standards
- **Modern Typed Python:** Target Python 3.11+ with full type annotations on all function signatures (`pathlib.Path` over `os.path`). Avoid `Any` unless narrowing immediately via Pydantic.
- **Async Discipline:** Never block the event loop inside `async def` functions with synchronous I/O (`requests`, blocking file/DB calls, `time.sleep`); use `httpx.AsyncClient` and `asyncio.sleep`.
- **Minimal & Clean:** Adhere strictly to YAGNI. Remove temporary `print()` statements, `breakpoint()`, and `TODO` placeholders before finishing.
- **Git Safety:** Check `git branch --show-current` first; never commit directly to `main` or `master`, and never stage `.env` or local SQLite/vector DB artifacts.
