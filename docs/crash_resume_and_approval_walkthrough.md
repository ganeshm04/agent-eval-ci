# Dispatch Crash-Resume & Human Approval Walkthrough

Run the local stack first:

```powershell
docker compose up -d
Get-Content .\services\mcp-server\kb_schema.sql -Raw | docker compose exec -T db psql -U dispatch -d dispatch -v ON_ERROR_STOP=1
```

## 1. Crash-Resume Durability Demo (`TKT-CRASH-DEMO`)

```powershell
# Inject a 12s delay inside respond(), start ticket, and kill orchestrator mid-flight
$env:RESPOND_DELAY_SEC="12"
docker compose up -d orchestrator
Start-Sleep -Seconds 2
Start-Job { Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/tickets -ContentType "application/json" -Body '{"ticket_id":"TKT-CRASH-DEMO","customer_id":"CUST-1001","subject":"Shipping speed","body":"How long does standard shipping take?"}' } | Out-Null
Start-Sleep -Seconds 4
docker compose kill orchestrator

# Bring orchestrator back with delay cleared and inspect DB checkpoint state
$env:RESPOND_DELAY_SEC="0"
docker compose up -d orchestrator
Start-Sleep -Seconds 2
Invoke-RestMethod http://127.0.0.1:8000/tickets/TKT-CRASH-DEMO
# Expect: nodes_executed = {classify, retrieve}, next = {respond}

# Resume directly from Postgres checkpoint without re-running classify or retrieve
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/tickets/TKT-CRASH-DEMO/resume
```

## 2. Human Approval Gate Demo (`ORD-5002`, `$249 > $50` Limit)

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/tickets -ContentType "application/json" -Body '{"ticket_id":"TKT-DEMO-APPROVE","customer_id":"CUST-1002","order_id":"ORD-5002","subject":"Headphones defect","body":"Please refund order ORD-5002 because the right ear cup died."}'
```

Open `http://127.0.0.1:3000/approvals`, click **Approve** on `TKT-DEMO-APPROVE`, open `http://127.0.0.1:3000/tickets/TKT-DEMO-APPROVE` to inspect `action_audit_log`, and click **Open Trace in Langfuse**.
