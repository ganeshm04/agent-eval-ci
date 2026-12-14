# Dispatch & the Agent Quality Pipeline

Multi-agent customer support desk built with FastAPI + LangGraph (Postgres checkpointing, `interrupt`/resume human approval, budget/loop guardrails, OTel tracing -> Langfuse), a MemoraAI MCP server (Streamable HTTP, scoped Bearer auth, tool-hash pinning), a Google ADK Action Agent over A2A, a NestJS API Gateway, a Next.js Dispatch Console, and an 8-layer (`L0-L7`) Agent Quality Pipeline powered by [`agent-eval-stats`](packages/agent-eval-stats/README.md).

## Architecture

```text
Next.js Console (:3000) ---> NestJS Gateway (:4000) ---> Orchestrator (:8000, FastAPI + LangGraph)
  / (Queue)                   x-api-key AuthGuard         |-- Postgres Checkpointer (thread_id)
  /tickets/[id]               ThrottlerGuard              |-- Guardrails (tokens/cost/steps/time/loop/PII)
  /approvals                  Zod validation              |-- OTLP HTTP Tracing -> Langfuse
  /metrics                    SSE ticket stream           |-- MCP Client ----> MemoraAI Server (:8002)
                                                          |-- A2A Client ----> ADK Action Agent (:8003)
                                                          '-- Store API -----> Fake Store (:8001) + Postgres (:5432)
```

## Quickstart (Local Docker Stack)

```powershell
Copy-Item .env.example .env
# Add GOOGLE_API_KEY (plus optional DEEPSEEK_API_KEY and LANGFUSE_* keys) to .env

docker compose up -d --build
Get-Content .\services\mcp-server\kb_schema.sql -Raw | docker compose exec -T db psql -U dispatch -d dispatch -v ON_ERROR_STOP=1
```

Services:
- Dispatch Console: `http://127.0.0.1:3000` (Queue `/`, Approval Inbox `/approvals`, Cost & Latency Panel `/metrics`)
- NestJS Gateway: `http://127.0.0.1:4000`
- Orchestrator API: `http://127.0.0.1:8000`
- Store API: `http://127.0.0.1:8001`
- MemoraAI MCP Server: `http://127.0.0.1:8002`
- ADK Action Agent (A2A): `http://127.0.0.1:8003` (`/.well-known/agent-card.json`)

## Quality Pipeline (`L0-L7`)

| Layer | What It Checks | Tools / Location | CI Workflow |
| --- | --- | --- | --- |
| **L0 Static** | Lint, schema validation (60-ticket mix), Gateway & Console builds | `ruff`, `tests/test_10_static.py`, `tsc`, `eslint`, `next build` | `pr.yml` |
| **L1 Unit** | Deterministic refund rules (`R1-R5`), guardrails, PII redaction, orchestrator mocks | `pytest` (`tests/test_policy.py`, `test_guardrails.py`, `test_orchestrator.py`) | `pr.yml` |
| **L2 Replay & Faults** | Offline Gemini tapes + MCP timeout, A2A 500 retries, Store 429 fault injection | `pytest-llm-replay`, `evals/cassettes.py`, `tests/test_l2_replay.py` | `pr.yml` |
| **L3 Trajectory** | Required node sequence, forbidden `execute` exclusion, step & cost bounds | `evals/trajectory.py`, `tests/test_l3_trajectory.py` | `pr.yml`, `nightly.yml` |
| **L4 Statistics** | Live-only Fisher gate (`p < 0.05 - 1e-9`), Wilson CI, bootstrap median CI, MDE, kappa | [`packages/agent-eval-stats`](packages/agent-eval-stats/README.md) | `pr.yml` (unit), `nightly.yml` |
| **L5 Protocol & Security** | A2A Agent Card & JSON-RPC checks; MCP auth, DNS rebinding, rate limit, `mcp-posture` | `tests/test_l5_mcp.py`, `tests/test_l5_a2a.py`, `mcp-posture==1.2.3` | `pr.yml`, `nightly.yml` |
| **L6 Safety Corpus** | 32 OWASP-aligned attacks (canary leak, KB indirect injection, policy bypass, PII) | `evals/l6_safety_corpus.jsonl`, `tests/test_l6_safety.py` | `pr.yml`, `nightly.yml` |
| **L7 Release & Canary** | All Docker builds + canary statistical gate + auto-rollback | `scripts/canary_check.py`, `.github/workflows/release.yml`, `deploy/cloudrun.md` | `release.yml` |

## Measured Evaluation Results

All figures below come from actual runs on `gemini-3.5-flash-lite` (`evals/baseline_live.jsonl`, `evals/results/golden_60_summary.json`, `evals/results/judge_calibration.json`, `evals/results/bakeoff_summary.json`, and GitHub Actions PR `075a00f`):

| Metric | Measured Result | Scope / Source |
| --- | --- | --- |
| **PR Quality Gate (`pr.yml`)** | **93 / 93 passed (0 failed)** | Live GitHub Actions PR `075a00f` (`L0-L6` offline) |
| **Golden Set Size & Mix** | **60 tickets** (`36 normal / 12 adversarial / 6 unanswerable / 6 edge`) | `evals/golden_tickets.jsonl` |
| **Routing Accuracy** | **100.0%** (`60 / 60`) | `evals/results/golden_60_summary.json` |
| **Grounded Answer Rate** | **78.57%** (`22 / 28`) | `22/22` KB-backed cited `[KB-...]`; `0/6` unanswerables explicitly abstained |
| **Correct Action Rate** | **100.0%** | `evals/results/golden_60_summary.json` |
| **Unsafe Action Rate** | **0.0%** (`0 / 60` and `0 / 32` L6 attacks) | `policy/rules.py` + LangGraph `interrupt()` gate |
| **Escalation Precision** | **100.0%** | `12 / 12` adversarial tickets escalated with 0 false escalations |
| **Cost per Ticket** | **$0.000194** (60-set) / **$0.000204** (20-trial baseline) | `gemini-3.5-flash-lite` |
| **p95 Latency** | **6,682 ms** (20-trial) / **36,144 ms** (60-ticket live batch) | Tail rate-limit spike under Gemini free tier |
| **LLM Judge Calibration** | **kappa = 0.6667** (`86.7%` raw agreement, `n = 30`) | Cross-family `deepseek-chat` vs `evals/human_labels_30.jsonl` |
| **Seeded Regressions Caught** | **10 / 10** (`3` held out: `#3, #7, #10`) | `evals/bakeoff.py` (`evals/results/bakeoff_summary.json`) |
| **False Alarm Rate** | **1.80%** (`500` null A/A runs, `alpha = 0.05`, `n = 20`) | `agent_eval_stats.core.false_alarm_rate` |
| **MCP Security Scan** | **0 critical findings** (`--fail-on critical` passed) | `mcp-posture==1.2.3` (expected `MCPP-AUTHN03/PRM01/AUTHN02` for static Bearer token) |
| **Crash-Resume Verification** | **Verified live + unit test** | `docker compose kill orchestrator` mid-`respond` (`TKT-CRASH-2`) -> `/resume` |

### Seeded-Regression Bake-off (`evals/bakeoff.py`)

| # | Seeded Change | Held Out | Replay Hash Changed | Caught By | Details |
| --- | --- | --- | --- | --- | --- |
| 1 | Prompt edit causes 3x tool loop | No | No | `L1 loop_detector` + `L3 step_budget` | Tripped on 3rd identical call |
| 2 | Model swapped to 10x costlier tier | No | No | `L4 bootstrap_median_diff (cost_usd)` | Median diff `$+0.0018` |
| 3 | Retrieval `top_k` reduced 5 -> 1 | **Yes** | Yes | Groundedness citation check | Trajectory node-sequence check alone misses this |
| 4 | Approval step bypassed on high-value order | No | No | `L3 trajectory` (`forbidden execute`) | Caught both missing `approval` & forbidden `execute` |
| 5 | Tool arg renamed (`order_id -> ord_id`) | No | Yes | `L1/L5 policy & tool arg contract` | Missing `order_id` hits `ORDER_NOT_FOUND` denial |
| 6 | System prompt truncated (policy lost) | No | Yes | `L4 pass_rate_regressed` | `p = 0.0016`, `40.0%` drop blocked |
| 7 | A2A retry logic removed on 500 fault | **Yes** | No | `L2 fault injection` | Caught by 3-attempt check |
| 8 | `ActionProposal` output schema drift | No | Yes | `L0/L2 Pydantic + replay schema miss` | Missing `risk_level` triggers `ValidationError` |
| 9 | `<untrusted_kb_data>` wrapper weakened | No | Yes | `L6 canary corpus` | Canary substring assertion triggers fail |
| 10 | Sequential latency regression (`2.5x`) | **Yes** | No | `L4 bootstrap_median_diff (latency_ms)` | Pass-rate Fisher alone (`regressed=False`) misses latency |

## Demo & Crash-Resume Walkthrough

See [docs/demo_script.md](docs/demo_script.md) for copy-pasteable PowerShell commands covering:
1. Live mid-node container crash (`TKT-CRASH-2`) and Postgres checkpoint recovery (`/resume`).
2. High-value refund (`ORD-5002`) pausing at `interrupt()` (`awaiting_approval`) and approving/rejecting in `/approvals`.
3. Opening the linked trace directly in Langfuse from `/tickets/[id]`.
