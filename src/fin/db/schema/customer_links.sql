CREATE SEQUENCE customer_merges_seq START 1;
CREATE TABLE customer_merges (
    merge_id INTEGER PRIMARY KEY DEFAULT nextval('customer_merges_seq'),
    customer VARCHAR NOT NULL UNIQUE,
    into_customer VARCHAR NOT NULL,
    reason VARCHAR NOT NULL,
    status VARCHAR NOT NULL CHECK (status IN ('proposed', 'confirmed', 'rejected')),
    run_id VARCHAR NOT NULL,
    changed_at TIMESTAMP NOT NULL,
    CHECK (customer <> into_customer)
);

CREATE SEQUENCE customer_groups_seq START 1;
CREATE TABLE customer_groups (
    group_link_id INTEGER PRIMARY KEY DEFAULT nextval('customer_groups_seq'),
    customer VARCHAR NOT NULL UNIQUE,
    group_token VARCHAR NOT NULL,
    status VARCHAR NOT NULL CHECK (status IN ('proposed', 'confirmed', 'rejected')),
    confidence DOUBLE NOT NULL,
    reason VARCHAR NOT NULL,
    source VARCHAR NOT NULL,
    run_id VARCHAR NOT NULL,
    changed_at TIMESTAMP NOT NULL
);

CREATE MACRO merge_map(with_proposed) AS TABLE
WITH RECURSIVE edges AS (
    SELECT customer, into_customer FROM customer_merges
    WHERE status = 'confirmed' OR (with_proposed AND status = 'proposed')
),
walk(customer, into_customer, depth) AS (
    SELECT customer, into_customer, 1 FROM edges
    UNION ALL
    SELECT w.customer, e.into_customer, w.depth + 1
    FROM walk w
    JOIN edges e ON e.customer = w.into_customer
    WHERE w.depth < 100
)
SELECT customer, arg_max(into_customer, depth) AS into_customer FROM walk GROUP BY customer;

CREATE VIEW customer_merge_map AS SELECT * FROM merge_map(false);
