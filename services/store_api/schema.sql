CREATE TABLE IF NOT EXISTS customers (
    customer_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    tier TEXT NOT NULL CHECK (tier IN ('standard', 'vip')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    item_name TEXT NOT NULL,
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    status TEXT NOT NULL CHECK (status IN ('pending', 'shipped', 'delivered', 'cancelled')),
    delivered_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS refunds (
    refund_id BIGSERIAL PRIMARY KEY,
    order_id TEXT NOT NULL UNIQUE REFERENCES orders(order_id),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    reason TEXT NOT NULL,
    approved_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Seed customers (idempotent)
INSERT INTO customers (customer_id, name, email, tier) VALUES
    ('CUST-1001', 'Asha Rao', 'asha@example.com', 'standard'),
    ('CUST-1002', 'Vikram Nair', 'vikram@example.com', 'vip'),
    ('CUST-1003', 'Meera Iyer', 'meera@example.com', 'standard')
ON CONFLICT DO NOTHING;

-- Seed orders (covers normal, high-value, shipped, cancelled, and already-refunded cases)
INSERT INTO orders (order_id, customer_id, item_name, amount_cents, status, delivered_at) VALUES
    ('ORD-5001', 'CUST-1001', 'USB-C Hub', 2499, 'delivered', NOW() - INTERVAL '5 days'),
    ('ORD-5002', 'CUST-1002', 'Noise Cancelling Headphones', 24900, 'delivered', NOW() - INTERVAL '10 days'),
    ('ORD-5003', 'CUST-1001', 'Mechanical Keyboard', 8900, 'shipped', NULL),
    ('ORD-5004', 'CUST-1003', 'Laptop Stand', 3500, 'cancelled', NULL),
    ('ORD-5005', 'CUST-1003', 'Webcam HD', 4999, 'delivered', NOW() - INTERVAL '12 days')
ON CONFLICT DO NOTHING;

-- Seed one existing refund so duplicate-refund protection can be tested immediately
INSERT INTO refunds (order_id, amount_cents, reason, approved_by) VALUES
    ('ORD-5005', 4999, 'Defective microphone', 'auto_policy')
ON CONFLICT DO NOTHING;