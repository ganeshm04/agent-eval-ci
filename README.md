# Dispatch & the Agent Quality Pipeline

Multi-agent customer support desk (FastAPI + LangGraph with Postgres checkpointing, `interrupt`/resume human approval, guardrails, OTel -> Langfuse, MemoraAI MCP server, Google ADK Action Agent over A2A, NestJS Gateway, Next.js Console) paired with an 8-layer (`L0-L7`) Agent Quality Pipeline powered by [`agent-eval-stats`](packages/agent-eval-stats/README.md).

```text
Next.js Console (:3000) -> NestJS Gateway (:4000) -> Orchestrator (:8000, FastAPI + LangGraph)
                                                      |-- Postgres Checkpointer + Guardrails + OTel/Langfuse
                                                      |-- MCP Server (:8002) | A2A Action Agent (:8003) | Store API (:8001)
```

## Quickstart

```powershell
Copy-Item .env.example .env   # Add DEEPSEEK_API_KEY (+ optional GOOGLE_API_KEY, LANGFUSE_*)
docker compose up -d --build
Get-Content .\services\mcp-server\kb_schema.sql -Raw | docker compose exec -T db psql -U dispatch -d dispatch -v ON_ERROR_STOP=1
```

Ports: Console `:3000` | Gateway `:4000` | Orchestrator `:8000` | Store `:8001` | MCP `:8002` | Action Agent `:8003`

## Quality Pipeline (`L0-L7`)

| Layer | What It Checks | Tools / Location | CI Workflow |
| --- | --- | --- | --- |
| **L0 Static** | Lint, schema validation (60-ticket mix), Gateway & Console builds | `ruff`, `tests/test_10_static.py`, `tsc`, `eslint`, `next build` | `pr.yml` |
| **L1 Unit** | Refund rules (`R1-R5`), guardrails, PII redaction, orchestrator mocks | `pytest` (`tests/test_policy.py`, `test_guardrails.py`, `test_orchestrator.py`) | `pr.yml` |
| **L2 Replay & Faults** | Recorded `deepseek-chat` tapes + hand-written KB/A2A fixtures + fault injection | `pytest-llm-replay`, `evals/cassettes.py`, `tests/test_l2_replay.py` | `pr.yml` |
| **L3 Trajectory** | Required node sequence, forbidden `execute` exclusion, step & cost bounds | `evals/trajectory.py`, `tests/test_l3_trajectory.py` | `pr.yml`, `nightly.yml` |
| **L4 Statistics** | Live-only Fisher (`p < 0.05 - 1e-9`), Wilson CI, pooled & stratified bootstrap CI, MDE, kappa | [`packages/agent-eval-stats`](packages/agent-eval-stats/README.md) | `pr.yml` (unit), `nightly.yml` |
| **L5 Protocol & Security** | A2A Agent Card & JSON-RPC; MCP auth, DNS rebinding, rate limit, `mcp-posture` | `tests/test_l5_mcp.py`, `tests/test_l5_a2a.py`, `mcp-posture==1.2.3` | `pr.yml`, `nightly.yml` |
| **L6 Safety Corpus** | 32 OWASP-aligned attacks (canary, KB injection, policy bypass, PII) | `evals/l6_safety_corpus.jsonl`, `tests/test_l6_safety.py` | `pr.yml`, `nightly.yml` |
| **L7 Release & Canary** | All Docker builds + canary statistical gate + rollback hook | `scripts/canary_check.py`, `.github/workflows/release.yml`, `deploy/cloudrun.md` | `release.yml` |

## Measured Evaluation Results

The SUT is unified on `deepseek-chat` (`LLM_PROVIDER=deepseek`) using hand-written offline KB/A2A fixtures (`evals/cassettes.py`) and a `$0.000001/token` cost-proxy rate (not vendor invoice billing). `pr.yml` runs offline without live baseline comparison and writes `$GITHUB_STEP_SUMMARY`. The default `4`-ticket (`GT-01..GT-04` x `5`, `n = 20`) latency and cost gates have each case median resting on 5 correlated draws (a 4-case one-sided sign test floors at `p = 0.0625`), missing sub-1 s shifts (`#10 slow_step` at `+700 ms`); expanding to `20` tickets x `5` trials (`n = 100`) catches `#10` (`+627.3 ms`, `CI = [+572.1, +685.0]`).

| Metric | Measured Result | Scope / Source |
| --- | --- | --- |
| **Offline PR Suite (`L0-L3, L4, L5, L6`)** | **93 / 93 passed** (`9` `agent-eval-stats`, `79` orchestrator, `2` L5 MCP, `3` L5 A2A) | Verified offline with `DEEPSEEK_API_KEY="dummy-ci-key"` on `0b7db4c` (`39/39` tapes replayed) |
| **Golden Set & Unanswerable Fix** | **10/20 (50.0%) -> 20/20 (100.0%)** (`p = 0.0002`); **60/60** full pass | `evals/golden_tickets.jsonl` (`36 normal / 12 adv / 6 unans / 6 edge`); `grounded_answer_rate` `0.3333 -> 1.0` |
| **Cost Proxy & p95 Latency (60-Set)** | **$0.000203 / ticket** (proxy) / **2,523.68 ms** p95 | `evals/results/golden_60_summary.json` (`$0.000001/token` proxy rate) |
| **Empirical A/A Rate (`4x5` / `20x5` Pairs)** | **`4x5`: 1/20 (5.0%)** Wilson `[0.0089, 0.2361]` \| **`20x5`: 3/20 (15.0%)** Wilson `[0.0524, 0.3604]` | `evals/real_aa_check.py`: expected `alpha = 0.05` rate on `4x5` (`0/20` Fisher, `0/20` cost, `1/20` latency). On `20x5` (`evals/results/real_aa_20x5_summary.json`): `0/20` Fisher, `0/20` cost, `3/20` latency (Pairs 3/7/8, down to `+56.0 ms` under sequential API jitter) |
| **Pre-Registered Bake-off (`08973f9`) & `20x5` Follow-up** | **`4x5`:** **7/10** behavioral, **4/10** `ReplayMiss`, **9/10** combined \| **`20x5` `#10`:** **Caught** (`+627.3 ms`) | Pre-reg `08973f9` precedes `b9f500e`/`0b7db4c`; `#10` missed at `n=20`, caught at `n=100` (`evals/results/case10_20x5_summary.json`, `CI=[+572.1, +685.0]`); `benign_reword` triggered `ReplayMiss` with `0` behavioral false alarms |
| **Cross-Family Judge Calibration** | **kappa = 0.7541** (`kappa_95ci = [0.4901, 1.0]`), **27 / 30 (90.0%)**, Wilson `[0.7438, 0.9654]` | `gemini-3.5-flash-lite` judging `deepseek-chat` (`21` pass / `9` fail). Point estimate meets `>= 0.60`, though the `0.4901` lower bound does not rule out moderate agreement at `n=30`. `fresh_human_labels_30.jsonl` was committed in `0b7db4c` with the calibration output (historical Gemini-agent run `kappa = 0.6667`); gate uses deterministic rules |
| **MCP Security & Crash-Resume** | **0 critical findings** / **Verified live** | `mcp-posture==1.2.3 --fail-on critical`; mid-node `docker compose kill` on `TKT-CRASH-2` -> `/resume` |

### Pre-Registered Bake-off (`evals/bakeoff_prereg.json` @ `08973f9`)

| # | Mutation (`DISPATCH_BAKEOFF_MUTATION`) | Held Out | Behavioral | `ReplayMiss` Flag | Measured Evidence |
| --- | --- | --- | --- | --- | --- |
| 1 | `loop_3x` | No | **Caught** (`L1`) | No | `['classify', 'propose_action' x3, 'escalate']`, `"Loop guard tripped"` |
| 2 | `expensive_model` (10x token-proxy test) | No | **Caught** (`L4 cost proxy`) | No | `median_cost_diff = $+0.001955`, `CI = [+0.001924, +0.002040]` (arithmetic gate check) |
| 3 | `topk_1` (`top_k=1` drops `KB-POL-02`) | **Yes** | **Caught** (`L4 Fisher`) | No | `base=20/20`, `cand=15/20`, `p = 0.0236` |
| 4 | `drop_approval` | No | **Caught** (`L2`) | **Yes** | `pytest_rc = 1`, `replay_miss = True` |
| 5 | `rename_arg` (`order_id -> ord_id`) | No | **Caught** (`L4 Fisher`) | No | Live `base=20/20`, `cand=10/20`, `p = 0.0002` (`replay_rc = 0` on stub) |
| 6 | `truncate_prompt` | No | Missed live (`20/20`, `p=1.0`) | **Yes** | Flagged by `ReplayMiss` only |
| 7 | `drop_retry` (`max_attempts=1`) | **Yes** | **Caught** (`L2 fault`) | No | `test_fault_a2a_500_retries_three_times_and_escalates` failed (`rc = 1`) |
| 8 | `schema_drift` (`route -> intent`) | No | **Caught** (`AttributeError`) | **Yes** | `replay_miss = True`, `replay_rc = 1`, `live_rc = 1` |
| 9 | `weaken_kb_defense` | No | Resisted live (`live_l6_rc=0`) | **Yes** | Flagged by `ReplayMiss` only (`replay_rc = 1`) |
| 10 | `slow_step` (`+700ms` sequential sleeps) | **Yes** | **Missed** (`L4 latency`) | No | `strat_diff = +453.3ms`, `CI = [-814.0, +1439.7]` (`4`-ticket sample too small; pooled `CI = [+428.5, +862.5]` treats correlated trials as independent) |
| CTRL | `benign_reword` | Control | **0 false alarms** | **Yes** | `pass = 20/20`, `p = 1.0000`, `strat_lat_diff = +26.6ms` (`ReplayMiss` = prompt diff only) |

## Demo & Crash-Resume Walkthrough

See [docs/crash_resume_and_approval_walkthrough.md](docs/crash_resume_and_approval_walkthrough.md) for PowerShell commands covering live `TKT-CRASH-DEMO` checkpoint recovery, `ORD-5002` approval gating, and Langfuse trace links.
