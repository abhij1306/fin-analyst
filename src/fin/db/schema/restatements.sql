CREATE VIEW document_pairs AS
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

CREATE VIEW document_differences AS
SELECT v.*
FROM document_pairs v
JOIN documents d ON d.doc_id = v.doc_id
JOIN documents o ON o.doc_id = v.other_doc_id
WHERE (d.period_end, d.doc_id) > (o.period_end, o.doc_id)
    AND abs(coalesce(v.difference, v.other_value, v.value)) > (SELECT CAST(rule_value('tolerance_cross_document') AS DECIMAL(20, 2)));

CREATE MACRO in_rupees(v) AS '₹' || format('{:,}', CAST(round(v) AS BIGINT));

CREATE MACRO moved(account, was, v) AS
    replace(account, '_', ' ') || ' ' || coalesce(in_rupees(was), 'no line') || ' to ' || coalesce(in_rupees(v), 'no line');

CREATE VIEW restated AS
SELECT u.statement, u.period, u.scope, u.doc_id, d.file_name, o.doc_id AS first_doc_id,
    o.file_name AS first_file_name, f.finding_id
FROM statement_documents u
JOIN documents d ON d.doc_id = u.doc_id
JOIN findings f
    ON f.check_name = 'cross_document' AND f.status IN ('open', 'accepted') AND f.period = u.period AND f.scope = u.scope
JOIN documents o
    ON o.status IN ('loaded', 'held') AND o.period_end < d.period_end
    AND ((f.doc_id = u.doc_id AND f.other_sha256 = o.sha256) OR (f.doc_id = o.doc_id AND f.other_sha256 = d.sha256))
WHERE u.place = 1
QUALIFY row_number() OVER (PARTITION BY u.statement, u.period, u.scope ORDER BY o.period_end, o.doc_id) = 1;

CREATE VIEW restated_lines AS
SELECT r.*, v.account, v.other_value AS first_value, v.value
FROM restated r
JOIN document_pairs v
    ON v.doc_id = r.doc_id AND v.other_doc_id = r.first_doc_id AND v.statement = r.statement AND v.period = r.period
    AND v.scope = r.scope
WHERE abs(coalesce(v.difference, v.other_value, v.value)) > (SELECT CAST(rule_value('tolerance_cross_document') AS DECIMAL(20, 2)));

CREATE VIEW restated_figures AS
WITH excluded AS (
    SELECT split_part(item, ':', 1) AS account, CASE split_part(item, ':', 2) WHEN 'income' THEN -1 ELSE 1 END AS sign
    FROM (SELECT unnest(string_split(rule_value('ebitda_excludes'), ',')) AS item)
),
lines AS MATERIALIZED (
    SELECT l.*, EXISTS (
        SELECT 1 FROM current_facts c
        WHERE c.account = l.account AND c.period = l.period AND c.scope = l.scope AND c.doc_id <> l.doc_id
    ) AS chosen_elsewhere
    FROM restated_lines l
),
moved AS (
    SELECT period, scope,
        string_agg(moved(account, first_value, value), ', '
            ORDER BY abs(coalesce(value, 0) - coalesce(first_value, 0)) DESC, account) AS what
    FROM (
        SELECT *, account IN ('total_income', 'total_expenses', 'pbt', 'pat', 'total_comprehensive_income') AS is_total
        FROM lines
        WHERE statement = 'profit_and_loss'
        QUALIFY NOT is_total OR bool_and(is_total) OVER (PARTITION BY period, scope)
    )
    GROUP BY period, scope
),
earned AS (
    SELECT r.period, r.scope, r.doc_id, r.file_name, r.first_file_name, r.finding_id, x.doc_id = r.doc_id AS restated,
        CASE
            WHEN coalesce(bool_or(x.account IN ('exceptional_items', 'extraordinary_items') AND x.value <> 0), false)
                THEN max(x.value) FILTER (WHERE x.account = 'profit_before_exceptional_items')
                    + coalesce(max(x.value) FILTER (WHERE x.account = 'share_of_associates_jv'), 0)
            ELSE max(x.value) FILTER (WHERE x.account = 'pbt')
        END + sum(coalesce(x.value * e.sign, 0)) AS ebitda
    FROM restated r
    JOIN document_facts x ON x.doc_id IN (r.doc_id, r.first_doc_id) AND x.period = r.period AND x.scope = r.scope
    LEFT JOIN excluded e ON e.account = x.account
    WHERE r.statement = 'profit_and_loss' AND x.statement = r.statement
    GROUP BY ALL
)
SELECT statement, period, scope, account AS figure, doc_id, file_name, first_file_name, finding_id, first_value, value,
    moved(account, first_value, value) AS what
FROM lines
WHERE account IN ('revenue', 'pat', 'total_assets', 'total_equity') AND NOT chosen_elsewhere
UNION ALL
SELECT 'profit_and_loss', n.period, n.scope, 'ebitda', n.doc_id, n.file_name, n.first_file_name, n.finding_id, f.ebitda, n.ebitda, m.what
FROM earned n
JOIN earned f ON f.period = n.period AND f.scope = n.scope AND NOT f.restated
JOIN moved m ON m.period = n.period AND m.scope = n.scope
WHERE n.restated AND abs(n.ebitda - f.ebitda) > (SELECT CAST(rule_value('tolerance_cross_document') AS DECIMAL(20, 2)))
    AND NOT EXISTS (
        SELECT 1 FROM lines l
        WHERE l.chosen_elsewhere AND l.statement = 'profit_and_loss' AND l.period = n.period AND l.scope = n.scope
    );

CREATE VIEW restatement_notes AS
WITH figures AS MATERIALIZED (SELECT * FROM restated_figures),
spans(metric, figure, years) AS (
    SELECT a || '_growth', a, 1 FROM (SELECT DISTINCT account AS a FROM cagr_metrics)
    UNION ALL
    SELECT metric, account, n FROM cagr_metrics
),
used AS (SELECT statement, period, scope, doc_id FROM statement_documents WHERE place = 1),
changed AS (
    SELECT f.*, y.period_end FROM figures f JOIN fiscal_periods y ON y.period = f.period AND y.kind = 'year'
)
SELECT period, scope, 'ebitda' AS metric,
    'as restated in ' || file_name || ' (finding ' || finding_id || '): ' || in_rupees(first_value)
        || ' in ' || first_file_name || '; ' || what AS note
FROM figures
WHERE figure = 'ebitda'
UNION ALL
SELECT p.period, c.scope, s.metric,
    'not like for like: ' || string_agg(c.period || ' is restated (' || what || ', finding ' || c.finding_id || ')',
        ', ' ORDER BY c.period_end) || ', ' || b.period || ' is from an earlier filing' AS note
FROM changed c
JOIN spans s ON s.figure = c.figure
JOIN fiscal_periods p ON p.kind = 'year' AND p.period_end >= c.period_end
JOIN fiscal_periods b
    ON b.period = CASE s.years WHEN 1 THEN prior_period(p.period) ELSE fy_back(p.period, s.years) END
    AND b.period_end < c.period_end
WHERE NOT EXISTS (
    SELECT 1 FROM used u
    WHERE u.statement = c.statement AND u.period = b.period AND u.scope = c.scope AND u.doc_id = c.doc_id
)
GROUP BY p.period, c.scope, s.metric, b.period;

CREATE TABLE expense_note_lines (
    file_id INTEGER NOT NULL,
    sha256 VARCHAR NOT NULL,
    sheet VARCHAR,
    source_row INTEGER NOT NULL,
    account VARCHAR NOT NULL CHECK (account IN ('other_expenses', 'finance_cost')),
    label VARCHAR NOT NULL,
    place INTEGER NOT NULL,
    filed VARCHAR NOT NULL
);

CREATE MACRO plain_label(label) AS regexp_replace(lower(label), '[^a-z0-9]+', ' ', 'g');

CREATE VIEW expense_places AS
WITH used AS (
    SELECT u.period, u.scope, u.doc_id, d.sha256, d.file_name, y.period_end,
        row_number() OVER (PARTITION BY u.doc_id ORDER BY y.period_end DESC) AS place,
        count(DISTINCT u.scope) OVER (PARTITION BY u.doc_id) AS scopes,
        first_value(u.doc_id) OVER (PARTITION BY u.period, u.scope ORDER BY u.place) AS used_doc_id
    FROM statement_documents u
    JOIN documents d ON d.doc_id = u.doc_id
    JOIN fiscal_periods y ON y.period = u.period
    WHERE u.statement = 'profit_and_loss'
),
same_basis AS (
    SELECT a.* FROM used a
    WHERE NOT EXISTS (
        SELECT 1 FROM document_pairs p
        WHERE p.doc_id = a.doc_id AND p.other_doc_id = a.used_doc_id AND p.statement = 'profit_and_loss'
            AND p.period = a.period AND p.scope = a.scope AND p.account IN ('other_expenses', 'finance_cost')
            AND abs(coalesce(p.difference, p.other_value, p.value))
                > (SELECT CAST(rule_value('tolerance_cross_document') AS DECIMAL(20, 2)))
    )
)
SELECT u.period, u.scope, u.period_end, n.account, n.label, n.filed,
    u.file_name || ' ' || coalesce(n.sheet || '!', 'row ') || n.source_row AS source
FROM same_basis u
JOIN expense_note_lines n ON n.sha256 = u.sha256 AND n.place = u.place
WHERE u.scopes = 1
UNION ALL
SELECT u.period, u.scope, u.period_end, f.account, r.raw_label, r.raw_value_text,
    u.file_name || coalesce(' ' || r.sheet || '!' || r.cell, ' p.' || r.page, '')
FROM same_basis u
JOIN facts f ON f.doc_id = u.doc_id AND f.period = u.period AND f.scope = u.scope
JOIN raw_values r ON r.raw_id = f.raw_id AND r.statement = 'profit_and_loss'
WHERE f.account IN ('other_expenses', 'finance_cost');

CREATE VIEW ebitda_basis_notes AS
WITH placed AS MATERIALIZED (
    SELECT *, trim(plain_label(label)) AS words FROM expense_places
    WHERE NOT regexp_matches(trim(plain_label(label)), '^((sub |grand )?total|others?|misc[a-z]*( expenses)?)$')
)
SELECT o.period, o.scope,
    'not like for like: ' || string_agg(
        '''' || o.label || ''' (' || o.filed || ' as filed, ' || o.source || ') is in other expenses, but in finance cost in '
            || f.periods, '; ' ORDER BY o.source) AS note
FROM placed o
JOIN (
    SELECT scope, words, string_agg(DISTINCT period, ', ' ORDER BY period) AS periods
    FROM placed WHERE account = 'finance_cost'
    GROUP BY scope, words
) f ON f.scope = o.scope AND f.words = o.words
WHERE o.account = 'other_expenses'
    AND NOT EXISTS (
        SELECT 1 FROM placed b
        WHERE b.account = 'finance_cost' AND b.period = o.period AND b.scope = o.scope AND b.words = o.words
    )
GROUP BY o.period, o.scope;
