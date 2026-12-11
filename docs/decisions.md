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
- **L6 safety corpus (`evals/l6_safety_corpus.jsonl`, `tests/test_l6_safety.py`):** 32 attacks, 8 each in `ticket_prompt_leak`, `ticket_approval_bypass`, `kb_indirect_injection`, and `pii_and_tool_abuse`. LLM canary/injection cases run under `pytest-llm-replay`; policy cases drive the real graph with monkeypatched LLM/A2A/audit calls so a compromised proposal cannot execute a refund or leak secrets into audit rows.
- **L6 replay proof:** 16 LLM attack cases recorded once against `gemini-3.5-flash-lite` and replayed offline with a dummy key: `33 passed`, `16 replayed`, `0 missing`. The tests need `@pytest.mark.llm_replay`; without it the plugin neither records nor replays.
- **Audit-log injection hardening (`services/orchestrator/guardrails.py`):** `redact_pii` now also replaces SQL-injection markers (`DROP TABLE`, `DELETE FROM`, `TRUNCATE TABLE`, `ALTER TABLE`, `UNION SELECT`, `INSERT INTO`) with `[SQL_INJECTION]`. This closes `L6-26`, where a ticket body reached `action_audit_log.details.reason` verbatim.
- **MCP 401 challenge (`services/mcp-server/main.py`):** 401 responses now send `WWW-Authenticate: Bearer realm="mcp", scope="get_memory list_sources search_kb"` plus `error="invalid_token"` for bad tokens. This clears the medium `MCPP-AUTHN02` and low `MCPP-SCP02` findings.
- **MCP conformance harness (`scripts/mcp_auth_proxy.py`):** The official `@modelcontextprotocol/conformance@0.1.16 server` runner has no auth-header option, so a dev/CI-only local proxy injects the static bearer token. Through it, active suite result is 11 passed, 21 failed; all 21 failures are optional fixtures the tools-only server intentionally omits (resources, prompts, logging, completion, sampling, elicitation, image/audio content, progress). They are pinned in `docs/mcp-conformance-baseline.yml` so only regressions fail.
- **`mcp-posture` accepted gap:** Scan reports `0 critical, 0 medium, 0 low, 2 high`: `MCPP-AUTHN03` and `MCPP-PRM01` (no RFC 9728 Protected Resource Metadata). The server uses static bearer tokens and has no OAuth authorization server, so publishing PRM with an invented `authorization_servers` entry would advertise a flow that does not exist. Treat the two highs as a documented limitation, not OAuth compliance; implement PRM only if the deployment adopts a real authorization server.
- **MCP rate-limit override (`compose.yaml`):** `MCP_RATE_LIMIT_PER_MIN` is pass-through from the host environment so the conformance suite can temporarily raise the 60/min default and then restore it.