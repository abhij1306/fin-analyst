CREATE MACRO class_rank(c) AS list_position(['confirmed', 'management', 'inference', 'open'], c);

CREATE MACRO class_name(r) AS ['confirmed', 'management', 'inference', 'open'][r];

CREATE MACRO weaker_class(a, b) AS class_name(greatest(class_rank(a), class_rank(b)));

CREATE MACRO evidence_class(present, basis, assumption) AS
    CASE
        WHEN NOT coalesce(present, false) THEN 'open'
        WHEN assumption IS NOT NULL THEN 'inference'
        WHEN basis = 'audited' THEN 'confirmed'
        ELSE 'management'
    END;

CREATE MACRO books_basis(p, filed) AS
    CASE WHEN filed = 'audited' AND p IN (
        SELECT d.fiscal_year FROM documents d WHERE d.status = 'loaded' AND d.basis = 'audited'
    ) THEN 'audited' ELSE 'unaudited' END;

CREATE VIEW fact_classes_query AS
SELECT
    c.account, c.period, c.scope, c.doc_id, c.stated_id,
    evidence_class(true, CASE WHEN c.stated_id IS NULL THEN d.basis WHEN s.evidence_class = 'confirmed' THEN 'audited' END,
        NULL) AS class,
    CASE
        WHEN c.stated_id IS NULL THEN coalesce(d.basis, 'basis not stated') || ': ' || d.file_name
        WHEN s.evidence_class = 'confirmed' THEN 'stated by the user from an audited source: ' || s.class_source
        ELSE 'stated by the user'
    END AS class_basis
FROM current_facts c
LEFT JOIN documents d ON d.doc_id = c.doc_id
LEFT JOIN stated_figures s ON s.stated_id = c.stated_id;

CREATE OR REPLACE TABLE fact_classes AS SELECT * FROM fact_classes_query WITH NO DATA;

CREATE VIEW metric_classes_query AS
SELECT
    i.metric, f.period, f.scope,
    class_name(max(class_rank(f.class))) AS class,
    string_agg(DISTINCT f.class_basis, '; ' ORDER BY f.class_basis) AS class_basis
FROM metric_input_accounts i
JOIN fact_classes f ON f.account = i.account
WHERE i.input_period = 'same' AND i.shift = 'same'
GROUP BY i.metric, f.period, f.scope;

CREATE OR REPLACE TABLE metric_classes AS SELECT * FROM metric_classes_query WITH NO DATA;

CREATE VIEW source_conflicts AS
WITH candidates AS (
    SELECT
        x.account, x.period, x.scope, x.doc_id, x.value, d.file_name,
        coalesce(d.basis, 'basis not stated') AS basis, coalesce(d.basis = 'audited', false) AS audited
    FROM document_facts x
    JOIN documents d ON d.doc_id = x.doc_id
    WHERE d.status = 'loaded'
    QUALIFY coalesce(d.basis = 'audited', false)
        = max(coalesce(d.basis = 'audited', false)) OVER (PARTITION BY x.account, x.period, x.scope)
),
cases AS (
    SELECT account, period, scope FROM candidates GROUP BY account, period, scope HAVING count(DISTINCT value) > 1
)
SELECT
    c.account, c.period, c.scope, c.doc_id, c.file_name, c.basis, c.value,
    coalesce(a.conservative, 'lower') AS conservative,
    u.doc_id = c.doc_id AS used,
    CASE WHEN ch.choice_id IS NULL THEN 'conservative' ELSE 'user' END AS chosen_by,
    ch.choice_id, ch.words, ch.actor,
    (
        SELECT max(f.finding_id) FROM findings f
        WHERE f.check_name = 'cross_document' AND f.status IN ('open', 'accepted') AND f.label = c.account
            AND f.period = c.period AND f.scope = c.scope
            AND f.doc_id IN (SELECT k.doc_id FROM candidates k
                WHERE k.account = c.account AND k.period = c.period AND k.scope = c.scope)
    ) AS finding_id
FROM candidates c
JOIN cases s ON s.account = c.account AND s.period = c.period AND s.scope = c.scope
JOIN current_facts u ON u.account = c.account AND u.period = c.period AND u.scope = c.scope
LEFT JOIN account_sides a ON a.account = c.account
LEFT JOIN source_choices ch
    ON ch.status = 'in_force' AND ch.account = c.account AND ch.period = c.period AND ch.scope = c.scope
    AND ch.doc_id = u.doc_id;
