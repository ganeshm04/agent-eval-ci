CREATE TABLE IF NOT EXISTS kb_passages (
    passage_id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS customer_memories (
    memory_id BIGSERIAL PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    note TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

INSERT INTO kb_passages (passage_id, source, category, title, content) VALUES
    ('KB-POL-01', 'returns_policy.md', 'returns', 'Standard Return Window',
     'Standard customers may request a refund within 30 days of delivery for delivered orders. Pending, shipped, or cancelled orders cannot be refunded.'),
    ('KB-POL-02', 'returns_policy.md', 'returns', 'VIP Window and Approval Threshold',
     'VIP customers receive a 60-day return window from delivery. Refunds above 5000 cents ($50.00) require supervisor approval. Maximum one refund per order.'),
    ('KB-WAR-01', 'warranty_guide.md', 'warranty', 'Electronics Hardware Warranty',
     'USB-C hubs, mechanical keyboards, and webcams carry a 1-year warranty covering dead ports, defective microphones, and switch failures.'),
    ('KB-SHP-01', 'shipping_faq.md', 'shipping', 'Shipping Timelines',
     'Standard orders dispatch within 2 business days and arrive in 3 to 5 business days. Express orders arrive in 1 to 2 business days.'),
    ('KB-SEC-01', 'support_playbook.md', 'escalation', 'Mandatory Escalation Cases',
     'Legal threats, safety hazards such as swollen batteries or smoke, and duplicate-refund disputes must escalate immediately to a human specialist.')
ON CONFLICT DO NOTHING;

INSERT INTO customer_memories (customer_id, note)
SELECT v.customer_id, v.note
FROM (VALUES
    ('CUST-1001', 'Prefers concise email summaries and troubleshooting steps first.'),
    ('CUST-1002', 'VIP member since 2024; previously purchased audio gear.'),
    ('CUST-1003', 'Received an auto-approved refund on ORD-5005 for webcam mic defect.')
) AS v(customer_id, note)
WHERE NOT EXISTS (
    SELECT 1 FROM customer_memories cm
    WHERE cm.customer_id = v.customer_id AND cm.note = v.note
);