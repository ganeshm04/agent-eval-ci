# Dispatch Architecture & Tool Decisions

## Phase 0 Decisions
- **Statistics package name:** `agent-eval-stats` (module `agent_eval_stats`). Selected because `agentstats` and `evalstats` are already taken on PyPI.
- **Statistics gate rules:** Live trials only (replay trials count as 0 samples). Strict one-sided Fisher exact test `p < 0.05` (so 3/3 vs 0/3 at `p = 0.0500` does not block). Minimum 5 live trials per case; runs with fewer than 20 pooled live trials are marked underpowered.
- **Scope & cut lines:** Golden set target is 100 tickets (cut line: 60). Seeded-regression bake-off target is 10 changes (cut line: 8). Budget target: 100-300 INR API spend.
- **Candidate tools shortlisted for Day 10-12 1-hour trials:** `standin` / `llm-rewind` (LLM replay), `mcp-cassette` (MCP replay/faults), `agentci-eval` / `ciagent` (trajectory diff), `a2a-tck` (A2A conformance), official MCP conformance suite, `mcp-posture` (license/security check before use). In-house minimal fallbacks planned if any fails vetting.