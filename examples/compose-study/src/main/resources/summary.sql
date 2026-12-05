SELECT count(*) AS orders, sum(amount_cents) AS cents
FROM orders
WHERE customer_id = ?
