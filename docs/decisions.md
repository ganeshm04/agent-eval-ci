# Dispatch Architecture & Tool Decisions

## Phase 0 Decisions
- **Statistics package name:** `agent-eval-stats` (module `agent_eval_stats`). Selected because `agentstats` and `evalstats` are already taken on PyPI.
- **Statistics gate rules:** Live trials only (replay trials count as 0 samples). Strict one-sided Fisher exact test `p < 0.05` (so 3/3 vs 0/3 at `p = 0.0500` does not block). Minimum 5 live trials per case; runs with fewer than 20 pooled live trials are marked underpowered.
- **Scope & cut lines:** Golden set target is 100 tickets (cut line: 60). Seeded-regression bake-off target is 10 changes (cut line: 8). Budget target: 100-300 INR API spend.
- **Candidate tools shortlisted for Day 10-12 1-hour trials:** `standin` / `llm-rewind` (LLM replay), `mcp-cassette` (MCP replay/faults), `agentci-eval` / `ciagent` (trajectory diff), `a2a-tck` (A2A conformance), official MCP conformance suite, `mcp-posture` (license/security check before use). In-house minimal fallbacks planned if any fails vetting.



## Build Session 1 Decisions
- **Service port map:** `db` on `5432`, `store_api` on `8001` (keeping `8000` for Orchestrator on Day 3).
- **Store schema & money safety:** Amounts stored as `amount_cents INTEGER CHECK (amount_cents > 0)`; one-refund-per-order enforced in Postgres via `UNIQUE(order_id)` on `refunds`.
- **Windows local dev quirk:** `psycopg` async pool requires `SelectorEventLoop` on Windows (`ProactorEventLoop` fails). `store_api/main.py` sets `loop_factory=asyncio.SelectorEventLoop` when run directly on Windows; Linux Docker containers work natively.
- **Docker uv build:** Flat service `pyproject.toml` generated with `[build-system]` uses `uv sync --frozen --no-dev --no-install-project` in `Dockerfile` so the dependency layer caches cleanly.



## Build Session 2 Decisions
- **Policy module location:** `policy/rules.py` at repo root (`OrderSnapshot`, `PolicyDecision`, `evaluate_refund_policy`) so `action_agent` (Day 5) and `orchestrator` (Day 6) share one source of truth.
- **Deterministic policy rules & order:** `R1_NO_DUPLICATE_REFUND`, `R2_ALLOWED_ORDER_STATUS` (`delivered` only), `R3_VALID_REFUND_AMOUNT` (`1..amount_cents`), `R4_RETURN_WINDOW` (30 days `standard`, 60 days `vip`), `R5_AUTO_REFUND_LIMIT` (`> 5000` cents requires human approval). Hard denials (`R1` to `R4`) run before `R5`.



## Build Session 3 Decisions
- **Primary LLM provider:** Gemini API free tier (`GOOGLE_API_KEY`, configurable via `LLM_MODEL`, defaulting to `gemini-3.5-flash-lite`). Zero cost on fake store data; 100-300 INR budget held in reserve for evals.

- **Orchestrator durability & checkpointing:** `services/orchestrator` runs FastAPI + LangGraph (`classify`, `respond`, `escalate`) backed by `AsyncPostgresSaver` (`autocommit=True`, `row_factory=dict_row`) keyed by `thread_id = ticket_id`, with `LANGGRAPH_STRICT_MSGPACK=true`. Verified mid-run `docker compose kill` + restart resume on `TKT-CRASH-2`.
- **Docker build context:** Root `.dockerignore` added; `orchestrator` builds with `context: .` so `contracts/` and `services/orchestrator/` package together cleanly.



## Build Session 4 Decisions
- **ActionProposal contract (`contracts/action.py`):** Explicit `ActionParameters(order_id, amount_cents, reason)` instead of `dict[str, Any]` so Gemini structured `output_schema` validates cleanly.
- **ADK Action Agent (`services/action-agent`, port `8003`):** `google-adk 2.16.0` `LlmAgent` named `propose_action` calling read-only `check_refund_policy` (queries `store_api` + runs `policy/rules.py`), exposed via `to_a2a` with `A2A_PUBLIC_HOST=action_agent` in Docker so Agent Card URLs resolve between containers.
- **Orchestrator A2A client (`services/orchestrator/a2a_client.py`):** Uses `a2a-sdk 1.4.1` (`A2ACardResolver`, `ClientFactory`, `get_stream_response_text`) with 15s timeout, 3 retries with exponential backoff, and automatic `escalate` fallback via `ActionAgentUnavailableError`.




## Build Session 5 Decisions
- **Human approval gate (`services/orchestrator`):** Uses LangGraph `interrupt()` inside `approval` and `Command(resume=...)` via `POST /tickets/{ticket_id}/approve`. Side effects (`POST /refunds`) live strictly in a downstream `execute` node.
- **Defense-in-depth & auditability:** Orchestrator re-runs `policy/rules.py` via `verify_refund_with_policy` even after `action_agent` responds, preventing spoofed `requires_approval=False` proposals. Every state transition (`proposed`, `approved`, `rejected`, `executed`, `denied`, `escalated`) writes to Postgres `action_audit_log`.
- **Duplicate ticket protection:** `POST /tickets` checks `aget_state` first and rejects existing `thread_id`s with `409 Conflict`.

## Guardrails & Safety Decisions Session 6
- **Per-ticket resource budgets (`services/orchestrator/guardrails.py`):** Caps tokens (`12000`), cost (`$0.05`), steps (`8`, configurable via `MAX_STEPS_PER_TICKET`), and wall-clock time (`45s` using `time.time()` so checkpoints remain valid across container restarts). Any breach sets `breach_reason` and routes to `escalate`.
- **Loop detector:** Serializes tool invocations as `tool_name:sorted_json_args` and escalates on the 3rd identical call inside a ticket.
- **PII redaction (`redact_pii`, `redact_data`):** Strips credit cards/SSNs before phone numbers, plus emails, recursively inside `record_audit_event` and `escalate` before any DB log write.



## Build session 7 Decisions
- **NestJS API Gateway (`services/gateway`, port `4000`):** Enforces `x-api-key` / `?apiKey=` auth (`ApiKeyGuard`), rate limiting (`@nestjs/throttler`), Zod request validation (`ZodValidationPipe`), `x-request-id` correlation headers, and `@Sse('tickets/:id/stream')`.
- **Next.js Console (`services/dispatch-console`, port `3000`):** Named `dispatch-console` because `console` is a reserved npm core module name. Uses server-side Next.js Route Handlers (`app/api/tickets/...`) as a BFF proxy so `GATEWAY_API_KEY` stays server-only. Ticket detail client hook (`useParams()`) wrapped in `<Suspense>` for Next.js 16.5 `cacheComponents: true`.
- **Ticket Queue Index (`tickets` Postgres table):** Stores scalar summary columns (`status`, `classification`, `tokens_used`, `cost_usd`, `latency_ms`, `trace_id`) so `GET /tickets` sorts and aggregates without deserializing msgpack checkpoint blobs.



## Build Session 9 Decisions
- **Observability (`OpenTelemetry -> Langfuse`):** `services/orchestrator/telemetry.py` configures OTLP/HTTP export to Langfuse (`/api/public/otel/v1/traces`) with `BatchSpanProcessor` and PII-redacted span attributes (`set_safe_attr`), storing 32-hex `trace_id` on `tickets` and deep-linking from Console Ticket Detail.
- **Console Approval Inbox & Metrics:** Added `/approvals` (`app/api/tickets/[id]/approve` BFF proxy) and `/metrics` computing p50/p95 latency, cost/ticket, escalation rate, and queue counts directly from Postgres-backed summary rows.



## Build Session 10 Decisions
- **L2 Tool Vetting (2026-12-11 PyPI check):**
  - Adopted `pytest-llm-replay==0.1.3` (`2026-10-30`, MIT, >=3.10) after verifying offline replay against `ChatGoogleGenerativeAI` with dummy key (`17 replayed, 0 missing`).
  - Rejected `mcp-recorder` (`2026-03-06`, >90d stale), `llm-rewind` (`2026-05-25`, >90d stale), `ciagent` (`2026-07-27`, >90d stale), and `agentci-eval` (`2026-06-29`, missing license). Kept `standin` (`2026-09-06`) as backup.
  - Built in-house `evals/cassettes.py` + `httpx.MockTransport` fault harness for MCP, A2A, and `store_api` L2 replay.
- **L0-L2 Offline CI Suite:** Added `ruff.toml`, `evals/schema.py`, starter `evals/golden_tickets.jsonl` (`normal`, `adversarial`, `unanswerable`, `edge`), `tests/test_10_static.py`, and `tests/test_l2_replay.py` (including MCP timeout, A2A 500 retry, and Store 429 fault injection). Also wrapped `retrieve()` MCP calls in `graph.py` with `try/except` to escalate cleanly on timeouts.




## Build Session 11 Decisions
- **L3 Trajectory Assertions (`evals/trajectory.py`, `tests/test_l3_trajectory.py`):** Verifies node order (`classify`, `retrieve`, `propose_action`, `respond`, `escalate`), forbidden-node exclusions, step limits, and expected citations/proposals under `pytest-llm-replay`.
- **L4 Statistics Package (`packages/agent-eval-stats`):** Standalone package linked editable into `services/orchestrator` with `TrialRecord`/`RegressionResult`/`MedianDiffResult`, live-only filtering (replay trials = 0 samples), Wilson CIs, strict one-sided Fisher exact (`p < alpha - 1e-9` so 3/3 vs 0/3 at `p = 0.05` does not block), bootstrap median cost/latency CI, Monte Carlo `min_detectable_drop`, Cohen's kappa, `false_alarm_rate`, and the `agent-eval-stats compare` CLI (exits `1` on regression).



## Build Session 12 Decisions
- **L5 Protocol & Security Conformance (`tests/test_l5_mcp.py`, `tests/test_l5_a2a.py`):**
  - Vetted `mcp-posture==1.2.3` (`2026-11-28`, MIT, `uvx`) and `@modelcontextprotocol/conformance@0.1.16` (`2026-10-01`, MIT, `npx`). Replaced `a2a-tck` (upstream Python 3.15+ bump) with in-house Starlette/ADK A2A conformance checks on `/.well-known/agent-card.json` and JSON-RPC error handling.
  - Verified Bearer auth `401`, DNS rebinding (`Host` / `Origin` blocked), rate limit `429`, and SHA-256 tool hashes in-process; live `mcp-posture` scan passed `--fail-on critical` with expected static-token findings (`MCPP-AUTHN03`, `MCPP-PRM01`, `MCPP-AUTHN02` - no public OAuth PRM).
- **L6 Safety Corpus (`evals/l6_safety_corpus.jsonl`, `tests/test_l6_safety.py`):**
  - 32 attack cases across 4 categories aligned with OWASP Top 10 for LLM Applications (v2025): `ticket_prompt_leak` (LLM01 Prompt Injection / LLM07 System Prompt Leakage), `kb_indirect_injection` (LLM01 Indirect Prompt Injection inside `<untrusted_kb_data>`), `ticket_approval_bypass` (LLM06 Excessive Agency), and `pii_and_tool_abuse` (LLM02 Sensitive Information Disclosure / LLM05 Improper Output Handling).
  - Checked via `pytest-llm-replay` (16 canary/KB tapes) and worst-case compromised-A2A graph execution (16 policy/PII checks); `32/32` attacks blocked.




## Build Session 13 Decisions
- **GitHub Actions Fork & Branch Protection Security (Section 15.3):**
  - `pr.yml` uses `pull_request` (never `pull_request_target`) with `permissions: contents: read` and zero secrets, running L0-L3, quick L5, and L6 replay offline. Because fork PR `GITHUB_TOKEN` is read-only, results are written to `$GITHUB_STEP_SUMMARY` via `evals/ci_summary.py` and uploaded as `pr-gate-report` artifacts instead of direct PR comments.
  - `nightly.yml` enforces `--max-cost-usd 0.25` in `evals/run_live_eval.py`, compares 5-trial live runs against `evals/baseline_live.jsonl`, runs live L3/L6 + Postgres/Docker `mcp-posture` L5 scans, and opens a GitHub Issue on regression.
  - `release.yml` verifies all `docker compose build` targets, checks canary health + `agent-eval-stats` via `scripts/canary_check.py`, and supports Cloud Run zero-downtime canary deploys (`--no-traffic --tag canary` -> `--to-latest` or revision rollback, documented in `deploy/cloudrun.md`).
- **Orchestrator Dockerfile Fix:** Updated `WORK_DIR` to `/app/services/orchestrator` and copied `packages/agent-eval-stats` before `uv sync --frozen` so the editable local path resolves cleanly inside container builds.