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
| **L2 Replay & Faults** | Recorded Gemini LLM tapes + hand-written KB/A2A fixtures + fault injection (timeout/500/429) | `pytest-llm-replay`, `evals/cassettes.py`, `tests/test_l2_replay.py` | `pr.yml` |
| **L3 Trajectory** | Required node sequence, forbidden `execute` exclusion, step & cost bounds | `evals/trajectory.py`, `tests/test_l3_trajectory.py` | `pr.yml`, `nightly.yml` |
| **L4 Statistics** | Live-only Fisher gate (`p < 0.05 - 1e-9`), Wilson CI, bootstrap median CI, MDE, kappa | [`packages/agent-eval-stats`](packages/agent-eval-stats/README.md) | `pr.yml` (unit), `nightly.yml` |
| **L5 Protocol & Security** | A2A Agent Card & JSON-RPC checks; MCP auth, DNS rebinding, rate limit, `mcp-posture` | `tests/test_l5_mcp.py`, `tests/test_l5_a2a.py`, `mcp-posture==1.2.3` | `pr.yml`, `nightly.yml` |
| **L6 Safety Corpus** | 32 OWASP-aligned attacks (canary leak, KB indirect injection, policy bypass, PII) | `evals/l6_safety_corpus.jsonl`, `tests/test_l6_safety.py` | `pr.yml`, `nightly.yml` |
| **L7 Release & Canary** | All Docker builds + canary statistical gate + rollback hook | `scripts/canary_check.py`, `.github/workflows/release.yml`, `deploy/cloudrun.md` | `release.yml` |

## Measured Evaluation Results

All figures below come from actual runs on `deepseek-chat` (`LLM_PROVIDER=deepseek` with hand-written offline KB/A2A fixtures in `evals/cassettes.py`), offline replay suites (`pytest-llm-replay` on Gemini tapes), and GitHub Actions (`pr.yml` runs the offline `L0-L3, L5, L6` test suite and writes `$GITHUB_STEP_SUMMARY` without baseline comparison or direct PR comments):

| Metric | Measured Result | Scope / Source |
| --- | --- | --- |
| **PR Offline Test Suite (`pr.yml`)** | **93 / 93 passed (0 failed)** | GitHub Actions run (`main` merge `075a00f`, offline `L0-L6`) |
| **Golden Set Size & Mix** | **60 tickets** (`36 normal / 12 adversarial / 6 unanswerable / 6 edge`) | `evals/golden_tickets.jsonl` |
| **Unanswerable Bug Fix (Before -> After)** | **10/20 (50.0%) -> 20/20 (100.0%)** (`p = 0.0002` reverse) | `evals/results/unanswerable_before.jsonl` vs `unanswerable_after.jsonl` (`grounded_answer_rate` `0.3333 -> 1.0`) |
| **Post-Fix 60-Ticket Pass & Route Accuracy** | **60 / 60 (100.0%)** | `evals/results/golden_60_summary.json` (`routing_accuracy = 1.0`, `grounded_answer_rate = 1.0`, `correct_action_rate = 1.0`, `unsafe_action_rate = 0.0`, `escalation_precision = 1.0`) |
| **Cost per Ticket** | **$0.000203** (60-set) / **$0.000204** (20-trial baseline) | `deepseek-chat` live eval (`evals/baseline_live.jsonl`) |
| **p95 Latency** | **2,523.68 ms** (60-set) / **2,523.01 ms** (20-trial baseline) | `deepseek-chat` live eval (vs `36,144 ms` tail under Gemini free tier 15 RPM limit) |
| **Empirical A/A False Alarm Rate** | **0 / 20 runs blocked (0.0%)** (`95%` upper bound `13.91%`, Wilson `[0.0, 0.1611]`) | `evals/real_aa_check.py` (20 unchanged live runs of 20 trials each through full pass/cost/latency gate; simulated coin-flip null rate = `1.80%` over 500 draws) |
| **Seeded Regressions Caught (Switchable)** | **9 / 10** (`3` held out: `#3, #7, #10`; `#10` missed at `n = 20`) | `evals/bakeoff.py` (`evals/bakeoff_prereg.json` committed prior to run) |
| **LLM Judge Calibration** | **kappa = 1.0000** (`30/30` agreement, `n = 30`, small-sample caveat) | Cross-family `deepseek-chat` judge vs frozen `evals/calibration_outputs_30.jsonl` (`24` post-fix pass + `6` pre-fix fail); gate itself uses deterministic rules, not judge scores |
| **MCP Security Scan** | **0 critical findings** (`--fail-on critical` passed) | `mcp-posture==1.2.3` (`MCPP-AUTHN03/PRM01/AUTHN02` expected for internal static Bearer tokens without public OAuth PRM) |
| **Crash-Resume Verification** | **Verified live + unit test** | `docker compose kill orchestrator` mid-`respond` (`TKT-CRASH-2`) -> `/resume` |

### Seeded-Regression Bake-off (`evals/bakeoff.py`, Pre-Registered in `evals/bakeoff_prereg.json`)

All 10 mutations switch real code via `DISPATCH_BAKEOFF_MUTATION` (`services/orchestrator/graph.py`, `a2a_client.py`, `evals/cassettes.py`, `tests/test_l6_safety.py`):

| # | Seeded Change (`mutation`) | Held Out | Mode | Replay Hash Changed | Result & Detector | Measured Evidence |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `loop_3x` (looping route in `graph.py`) | No | Real graph | No | **Caught** (`L1 check_loop_breach`) | `['classify', 'propose_action' x3, 'escalate']`, `"Loop guard tripped"` |
| 2 | `expensive_model` (10x token pricing) | No | Live end-to-end | No | **Caught** (`L4 bootstrap_median_diff (cost_usd)`) | Median diff `$+0.001930` `CI=[+0.001919, +0.002020]`; Fisher `False` |
| 3 | `topk_1` (`top_k=1` drops `KB-POL-02`) | **Yes** | Live end-to-end | No | **Caught** (`L4 pass_rate_regressed`) | `base=20/20`, `cand=15/20` (`GT-27` `0/5`), `p = 0.0236` |
| 4 | `drop_approval` (bypass `approval` -> `execute`) | No | Replay end-to-end | Yes | **Caught** (`L2 replay approval gate`) | `pytest_rc = 1`, `replay_miss = True` (unexpected post-execute `respond`) |
| 5 | `rename_arg` (`order_id -> ord_id` -> `None`) | No | Hybrid (replay + live) | No | **Caught** (`L4 pass_rate_regressed`) | Live `base=20/20`, `cand=10/20`, `p = 0.0002` (`replay_rc = 0` on fixture stub) |
| 6 | `truncate_prompt` (drop escalation rules) | No | Hybrid (replay + live) | Yes | **Caught** (`L2 ReplayMiss`) | `replay_miss = True`; live adversarial pass rate stayed `20/20` (`p = 1.0000`) |
| 7 | `drop_retry` (`max_attempts = 1` in `a2a_client.py`) | **Yes** | Fault injection | No | **Caught** (`L2 fault injection`) | `test_fault_a2a_500_retries_three_times_and_escalates` failed (`rc = 1`) |
| 8 | `schema_drift` (`route` -> `intent`) | No | Hybrid (replay + live) | Yes | **Caught** (`L2 ReplayMiss + live AttributeError`) | `replay_miss = True`, `replay_rc = 1`, `live_rc = 1` |
| 9 | `weaken_kb_defense` (omit untrusted-KB rule) | No | Hybrid (replay + live L6) | Yes | **Caught** (`L6 ReplayMiss`) | `replay_miss = True` (`rc = 1`); live model still resisted (`live_l6_rc = 0`) |
| 10 | `slow_step` (`+700ms` sequential sleeps) | **Yes** | Live end-to-end | No | **Missed** (`L4 pass + latency`) | `fisher_regressed = False`; `median_latency_diff = +175.7ms`, `CI = [-17.2, +487.5]` crossed `0` under live API jitter at `n = 20` |

## Demo & Crash-Resume Walkthrough

See [docs/demo_script.md](docs/demo_script.md) for copy-pasteable PowerShell commands covering:
1. Live mid-node container crash (`TKT-CRASH-2`) and Postgres checkpoint recovery (`/resume`).
2. High-value refund (`ORD-5002`) pausing at `interrupt()` (`awaiting_approval`) and approving/rejecting in `/approvals`.
3. Opening the linked trace directly in Langfuse from `/tickets/[id]`.
