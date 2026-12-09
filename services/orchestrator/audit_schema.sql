CREATE TABLE IF NOT EXISTS action_audit_log (
    audit_id BIGSERIAL PRIMARY KEY,
    ticket_id TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK (
        event_type IN ('proposed', 'approved', 'rejected', 'executed', 'denied', 'escalated')
    ),
    order_id TEXT,
    amount_cents INTEGER,
    policy_rule TEXT,
    actor TEXT NOT NULL,
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);