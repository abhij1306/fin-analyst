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

CREATE VIEW fact_classes AS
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

CREATE VIEW metric_classes AS
SELECT
    i.metric, f.period, f.scope,
    class_name(max(class_rank(f.class))) AS class,
    string_agg(DISTINCT f.class_basis, '; ' ORDER BY f.class_basis) AS class_basis
FROM metric_input_accounts i
JOIN fact_classes f ON f.account = i.account
WHERE i.input_period = 'same' AND i.shift = 'same'
GROUP BY i.metric, f.period, f.scope;

CREATE VIEW document_differences AS
WITH live AS MATERIALIZED (
    SELECT x.doc_id, x.statement, x.period, x.scope, x.account, x.value, x.fact_ids
    FROM document_facts x
    JOIN documents d ON d.doc_id = x.doc_id
    WHERE d.status IN ('loaded', 'held')
),
parts AS (SELECT DISTINCT doc_id, statement, period, scope FROM live),
pairs AS (
    SELECT a.doc_id, b.doc_id AS other_doc_id, a.statement, a.period, a.scope
    FROM parts a
    JOIN parts b ON b.statement = a.statement AND b.period = a.period AND b.scope = a.scope AND b.doc_id <> a.doc_id
),
lines AS (
    SELECT DISTINCT p.*, l.account
    FROM pairs p
    JOIN live l ON l.doc_id IN (p.doc_id, p.other_doc_id) AND l.statement = p.statement AND l.period = p.period
        AND l.scope = p.scope
)
SELECT
    l.doc_id, l.other_doc_id, l.statement, l.period, l.scope, l.account, x.value, o.value AS other_value,
    o.value - x.value AS difference, x.fact_ids, o.fact_ids AS other_fact_ids
FROM lines l
LEFT JOIN live x ON x.doc_id = l.doc_id AND x.account = l.account AND x.period = l.period AND x.scope = l.scope
LEFT JOIN live o ON o.doc_id = l.other_doc_id AND o.account = l.account AND o.period = l.period AND o.scope = l.scope
WHERE coalesce(x.value, 0) <> coalesce(o.value, 0);

CREATE VIEW statement_sources AS
WITH differing AS MATERIALIZED (SELECT * FROM document_differences)
SELECT
    u.period, u.scope, u.statement, u.doc_id, d.file_name, coalesce(d.basis, 'basis not stated') AS basis,
    o.doc_id AS other_doc_id, e.file_name AS other_file, coalesce(e.basis, 'basis not stated') AS other_basis,
    count(v.account) FILTER (WHERE v.value IS NOT NULL AND v.other_value IS NOT NULL) AS lines_differ,
    coalesce(list_sort(list(v.account) FILTER (WHERE v.account IS NOT NULL AND v.value IS NULL
        AND ch.choice_id IS NULL)), []) AS only_other,
    (
        SELECT max(f.finding_id) FROM findings f
        WHERE f.check_name IN ('cross_document', 'unit_sanity') AND f.status IN ('open', 'accepted')
            AND f.period = u.period AND f.scope = u.scope AND ((f.doc_id = u.doc_id AND f.other_sha256 = e.sha256)
                OR (f.doc_id = o.doc_id AND f.other_sha256 = d.sha256))
    ) AS finding_id
FROM statement_documents u
JOIN statement_documents o
    ON o.place > 1 AND o.statement = u.statement AND o.period = u.period AND o.scope = u.scope
JOIN documents d ON d.doc_id = u.doc_id
JOIN documents e ON e.doc_id = o.doc_id
LEFT JOIN differing v
    ON v.doc_id = u.doc_id AND v.other_doc_id = o.doc_id AND v.statement = u.statement AND v.period = u.period
    AND v.scope = u.scope
LEFT JOIN source_choices ch
    ON ch.status = 'in_force' AND ch.doc_id = o.doc_id AND ch.account = v.account AND ch.period = u.period
    AND ch.scope = u.scope
WHERE u.place = 1
GROUP BY u.period, u.scope, u.statement, u.doc_id, d.file_name, d.basis, d.sha256, o.doc_id, e.file_name, e.basis,
    e.sha256;
