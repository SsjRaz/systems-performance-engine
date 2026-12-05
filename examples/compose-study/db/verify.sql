SELECT encode(sha256(convert_to(string_agg(id || ':' || customer_id || ':' || amount_cents, ',' ORDER BY id), 'UTF8')), 'hex')
FROM orders;
