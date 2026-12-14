# Deploying Dispatch to Google Cloud Run

## Prerequisites
- Google Cloud SDK (`gcloud`) authenticated to a billing-enabled project (`PROJECT_ID`, region e.g. `us-central1`).
- Managed PostgreSQL 16 (Cloud SQL or Neon) seeded with:
  - `services/store_api/schema.sql`
  - `services/mcp-server/kb_schema.sql`
  - `services/orchestrator/audit_schema.sql`
- Secrets stored in Secret Manager (`GOOGLE_API_KEY`, `DATABASE_URL`, `MCP_TOKEN`, `GATEWAY_API_KEY`, `LANGFUSE_SECRET_KEY`).

## Canary + Rollback Commands

```powershell
# 1. Deploy new orchestrator revision with 0% production traffic (canary tag only)
gcloud run deploy dispatch-orchestrator `
  --source . `
  --region us-central1 `
  --no-traffic `
  --tag canary

# 2. Verify canary health + statistical baseline comparison before shifting traffic
uv --project services\orchestrator run python scripts\canary_check.py `
  --baseline evals\baseline_live.jsonl `
  --canary reports\canary_live.jsonl `
  --canary-url https://canary---dispatch-orchestrator-<hash>-uc.a.run.app

# 3. Promote to 100% traffic if canary passes, or revert to previous revision if it fails
gcloud run services update-traffic dispatch-orchestrator --region us-central1 --to-latest
# Emergency rollback:
# gcloud run services update-traffic dispatch-orchestrator --region us-central1 --to-revisions <PREV_REVISION>=100
```