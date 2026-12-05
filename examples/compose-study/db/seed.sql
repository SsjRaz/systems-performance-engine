CREATE TABLE orders (
    id integer PRIMARY KEY,
    customer_id integer NOT NULL,
    amount_cents integer NOT NULL
);
INSERT INTO orders
SELECT i, i % 1000, (i / 1000) % 100 + 1 FROM generate_series(1, 240000) AS i;
CREATE INDEX orders_by_customer ON orders (customer_id);
ANALYZE orders;
