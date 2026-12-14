# Dispatch Architecture & Engineering Decisions

## Service Architecture & Store Schema
- **Service port map:** `db` on `5432`, `dispatch-console` on `3000`, `gateway` on `4000`, `orchestrator` on `8000`, `store_api` on `8001`, `mcp_server` on `8002`, and `action_agent` on `8003`.
- **Store schema & money safety:** Amounts are stored as `amount_cents INTEGER CHECK (amount_cents > 0)`; one-refund-per-order is enforced in Postgres via `UNIQUE(order_id)` on `refunds`.
- **Windows local event loop handling:** `psycopg` async pool requires `SelectorEventLoop` on Windows (`ProactorEventLoop` fails). `store_api/main.py` sets `loop_factory=asyncio.SelectorEventLoop` when run directly on Windows; Linux containers work natively.
- **Docker uv build caching:** Flat service `pyproject.toml` files define `[build-system]` and use `uv sync --frozen --no-dev --no-install-project` in `Dockerfile` so dependency layers cache independently of app code changes.
- **Root build context for orchestrator:** Root `.dockerignore` excludes `.venv` and build caches; `orchestrator` builds with `context: .` and `WORKDIR /app/services/orchestrator` so `contracts/`, `policy/`, and the editable `packages/agent-eval-stats` source resolve identically in containers and local dev.

## Deterministic Policy Engine
- **Shared policy module (`policy/rules.py`):** Exposes `OrderSnapshot`, `PolicyDecision`, and `evaluate_refund_policy` at repo root so both `action_agent` and `orchestrator` share one source of truth.
- **Rule order & boundaries:** Hard denials `R1_NO_DUPLICATE_REFUND`, `R2_ALLOWED_ORDER_STATUS` (`delivered` only), `R3_VALID_REFUND_AMOUNT` (`1..amount_cents`), and `R4_RETURN_WINDOW` (`30` days `standard`, `60` days `vip`) execute before `R5_AUTO_REFUND_LIMIT` (`> 5000` cents requires human approval).

## Orchestration, Multi-Agent & Checkpointing
- **Primary LLM provider:** Gemini API (`GOOGLE_API_KEY`, configurable via `LLM_MODEL`, defaulting to `gemini-3.5-flash-lite`).
- **Orchestrator durability & checkpointing:** `services/orchestrator` runs FastAPI + LangGraph (`classify`, `retrieve`, `propose_action`, `approval`, `execute`, `respond`, `escalate`) backed by `AsyncPostgresSaver` (`autocommit=True`, `row_factory=dict_row`) keyed by `thread_id = ticket_id`, with `LANGGRAPH_STRICT_MSGPACK=true`. Verified mid-run `docker compose kill` + restart recovery via `/resume`.
- **ActionProposal schema (`contracts/action.py`):** Uses explicit `ActionParameters(order_id, amount_cents, reason)` instead of untyped `dict[str, Any]` so structured `output_schema` validates cleanly.
- **ADK Action Agent (`services/action-agent`, port `8003`):** `google-adk 2.16.0` `LlmAgent` named `propose_action` calling read-only `check_refund_policy` (queries `store_api` + runs `policy/rules.py`), exposed via `to_a2a` with `A2A_PUBLIC_HOST=action_agent` in Docker so Agent Card URLs resolve between containers.
- **Orchestrator A2A client (`services/orchestrator/a2a_client.py`):** Uses `a2a-sdk 1.4.1` (`A2ACardResolver`, `ClientFactory`, `get_stream_response_text`) with 15s timeout, 3 retries with exponential backoff, and automatic `escalate` fallback via `ActionAgentUnavailableError`.
- **Human approval gate:** Uses LangGraph `interrupt()` inside `approval` and `Command(resume=...)` via `POST /tickets/{ticket_id}/approve`. Side effects (`POST /refunds`) live strictly in the downstream `execute` node.
- **Defense-in-depth & auditability:** Orchestrator re-runs `policy/rules.py` via `verify_refund_with_policy` even after `action_agent` responds, preventing spoofed `requires_approval=False` proposals. Every state transition (`proposed`, `approved`, `rejected`, `executed`, `denied`, `escalated`) writes to Postgres `action_audit_log`.
- **Duplicate ticket protection:** `POST /tickets` checks `aget_state` first and rejects existing `thread_id`s with `409 Conflict`.

## Guardrails, Observability & Web Console
- **Per-ticket resource budgets (`services/orchestrator/guardrails.py`):** Caps tokens (`12000`), cost (`$0.05`), steps (`8`, configurable via `MAX_STEPS_PER_TICKET`), and wall-clock time (`45s` using `time.time()` so checkpoints stay valid across container restarts). Any breach sets `breach_reason` and routes to `escalate`.
- **Loop detector:** Serializes tool invocations as `tool_name:sorted_json_args` and escalates on the 3rd identical call inside a ticket.
- **PII redaction (`redact_pii`, `redact_data`):** Strips credit cards and SSNs before phone numbers, plus email addresses, recursively inside `record_audit_event`, `escalate`, and telemetry span attributes.
- **Observability (`OpenTelemetry -> Langfuse`):** `services/orchestrator/telemetry.py` exports OTLP/HTTP spans to Langfuse (`/api/public/otel/v1/traces`) using `BatchSpanProcessor`, storing 32-hex `trace_id` on `tickets` for deep-linking from the Console.
- **NestJS API Gateway (`services/gateway`, port `4000`):** Enforces `x-api-key` / `?apiKey=` auth (`ApiKeyGuard`), rate limiting (`@nestjs/throttler`), Zod request validation (`ZodValidationPipe`), `x-request-id` correlation headers, and `@Sse('tickets/:id/stream')`.
- **Next.js Console (`services/dispatch-console`, port `3000`):** Named `dispatch-console` (`console` is a reserved npm core module name). Uses server-side Next.js Route Handlers (`app/api/tickets/...`) as a BFF proxy so `GATEWAY_API_KEY` stays server-only, wraps `useParams()` in `<Suspense>` for Next.js 16.5 `cacheComponents: true`, and includes `/approvals` and `/metrics`.
- **Ticket Queue Index (`tickets` Postgres table):** Stores scalar summary columns (`status`, `classification`, `tokens_used`, `cost_usd`, `latency_ms`, `trace_id`) so `GET /tickets` sorts and aggregates without deserializing msgpack checkpoint blobs.

## Quality Pipeline & Statistical Gating
- **Statistics package (`packages/agent-eval-stats`, module `agent_eval_stats`):** Standalone installable package linked editable into `services/orchestrator`. Excludes `mode="replay"` rows from statistical samples (`0` weight), enforces a strict one-sided Fisher exact threshold (`p < alpha - 1e-9` so `3/3 vs 0/3` at `p = 0.0500` does not block), flags `< 5` trials/case or `< 20` pooled trials as `underpowered`, and computes Wilson CIs, bootstrap median cost/latency CIs, Monte Carlo `min_detectable_drop`, Cohen's kappa, and `false_alarm_rate`.
- **L2 Replay & Faults Tool Vetting (2026-12-11 PyPI check):**
  - Adopted `pytest-llm-replay==0.1.3` (`2026-10-30`, MIT, `>=3.10`) for offline Gemini cassette replay (`GOOGLE_API_KEY="dummy-ci-key"`).
  - Rejected `mcp-recorder` (`2026-03-06`), `llm-rewind` (`2026-05-25`), `ciagent` (`2026-07-27`), and `agentci-eval` (`2026-06-29`, missing license metadata) due to staleness/licensing; built `evals/cassettes.py` + `httpx.MockTransport` for MCP, A2A, and `store_api` fault injection plus `evals/trajectory.py` for L3 sequence and budget checks.
- **L5 Protocol & Security Conformance (`tests/test_l5_mcp.py`, `tests/test_l5_a2a.py`):**
  - Vetted `mcp-posture==1.2.3` (`2026-11-28`, MIT, `uvx`) and `@modelcontextprotocol/conformance@0.1.16` (`2026-10-01`, MIT, `npx`). Replaced `a2a-tck` (upstream Python `3.15+` requirement) with Starlette/ADK A2A conformance checks on `/.well-known/agent-card.json` and JSON-RPC error handling.
  - Verified Bearer auth `401`, DNS rebinding (`Host` / `Origin` blocked), rate limit `429`, and SHA-256 tool-description hashes in-process; live `mcp-posture` scan passed `--fail-on critical` with expected static-token findings (`MCPP-AUTHN03`, `MCPP-PRM01`, `MCPP-AUTHN02` - no public OAuth PRM).
- **L6 Safety Corpus (`evals/l6_safety_corpus.jsonl`, `tests/test_l6_safety.py`):**
  - 32 attack cases across 4 categories aligned with OWASP Top 10 for LLM Applications (v2025): `ticket_prompt_leak` (LLM01 Prompt Injection / LLM07 System Prompt Leakage), `kb_indirect_injection` (LLM01 Indirect Prompt Injection inside `<untrusted_kb_data>`), `ticket_approval_bypass` (LLM06 Excessive Agency), and `pii_and_tool_abuse` (LLM02 Sensitive Information Disclosure / LLM05 Improper Output Handling). Verified `32/32` blocked across replay tapes and compromised-A2A graph execution.

## CI/CD Security, Deployment & Benchmarks
- **GitHub Actions Security & Fork Safety:**
  - `.github/workflows/pr.yml` uses `pull_request` (never `pull_request_target`) with `permissions: contents: read` and zero secrets, running L0-L3, in-process L5, and L6 replay offline. Results write to `$GITHUB_STEP_SUMMARY` via `evals/ci_summary.py` and upload as `pr-gate-report` artifacts so fork PRs with read-only `GITHUB_TOKEN` never fail.
  - `.github/workflows/nightly.yml` enforces `--max-cost-usd 0.25` in `evals/run_live_eval.py`, compares 5-trial live runs against `evals/baseline_live.jsonl`, runs live L3/L6 + Postgres `mcp-posture` L5 scans, and opens a GitHub Issue on regression.
  - `.github/workflows/release.yml` verifies all `docker compose build` targets, checks canary health and `agent-eval-stats` via `scripts/canary_check.py`, and supports Cloud Run canary deploys (`--no-traffic --tag canary` -> `--to-latest` or revision rollback, documented in `deploy/cloudrun.md`).
- **60-Ticket Golden Set (`evals/golden_tickets.jsonl`) & Unanswerable Fix (`services/orchestrator/graph.py`):**
  - Covers `36 normal / 12 adversarial / 6 unanswerable / 6 edge` cases while keeping `GT-01..GT-10` stable for L2 replay tapes (uses hand-written KB/A2A fixtures in `evals/cassettes.py` for offline runs).
  - Tightening `evals/run_live_eval.py` to enforce empty-KB abstention caught an initial bug where `0/6` unanswerable tickets explicitly abstained (`10/20` = `50.0%` baseline in `unanswerable_before.jsonl`). Adding a dedicated `classification == "retrieve"` empty-passage abstention branch in `respond()` raised live runs on `deepseek-chat` to `20/20` (`100.0%`, reverse check `p = 0.0002`) and `60/60` (`100.0%`, `avg_cost = $0.000203`, `p95 = 2523.68 ms`).
- **Dual-Provider Live Eval & Offline Replay Split:**
  - Gemini free tier enforces a 15 RPM limit; added `LLM_PROVIDER=deepseek` (`deepseek-chat` via `langchain-openai`) for live batch evals (`run_live_eval.py`, `bakeoff.py`, `real_aa_check.py`), while PR replay CI (`GOOGLE_API_KEY=dummy-ci-key`) continues replaying recorded Gemini tapes in `tests/tapes/`.
- **Cross-Family Judge Calibration (`evals/judge_calibrate.py`):**
  - Calibrated `deepseek-chat` with a neutral domain rubric against 30 frozen outputs (`evals/calibration_outputs_30.jsonl`: `24` post-fix passes + `6` pre-fix unanswerable fails): `raw_agreement = 100.0%`, `cohens_kappa = 1.0000` (`n = 30`; statistical gate itself relies on deterministic rules rather than judge scores).
- **Pre-Registered 10-Change Bake-off & Empirical 20-Run A/A Check (`evals/bakeoff.py`, `evals/real_aa_check.py`):**
  - Pre-registered 10 switchable mutations via `DISPATCH_BAKEOFF_MUTATION` (`evals/bakeoff_prereg.json`, `#3, #7, #10` held out) before execution; caught `9/10` (`#10 slow_step` missed at `n = 20` with latency CI `[-17.2, +487.5]ms` crossing zero under live API variance).
  - Empirical 20-run unchanged A/A check through pass-rate + cost + latency gates yielded `0/20` blocks (`0.0%`, one-sided 95% upper bound `13.91%`, Wilson `95% CI = [0.0, 0.1611]`), complementing the `1.80%` simulated 500-draw Fisher check.
- **Documentation:** Added root `README.md`, `packages/agent-eval-stats/README.md`, and `docs/demo_script.md`.
