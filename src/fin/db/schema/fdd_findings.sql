CREATE SEQUENCE fdd_findings_seq START 1;
CREATE TABLE fdd_findings (
    finding_id INTEGER PRIMARY KEY DEFAULT nextval('fdd_findings_seq'),
    engagement_id INTEGER NOT NULL,
    area VARCHAR NOT NULL CHECK (area IN ('qoe', 'working_capital', 'net_debt', 'revenue', 'walkthroughs',
        'provisions', 'tax', 'contingencies', 'related_parties', 'inquiries', 'forensic', 'other')),
    title VARCHAR NOT NULL,
    observation VARCHAR NOT NULL,
    implication VARCHAR,
    impact_type VARCHAR NOT NULL
        CHECK (impact_type IN ('ebitda', 'net_debt', 'working_capital', 'revenue', 'disclosure', 'none')),
    severity VARCHAR NOT NULL CHECK (severity IN ('high', 'medium', 'low')),
    deal_consideration VARCHAR NOT NULL CHECK (deal_consideration IN
        ('price', 'spa_protection', 'condition_precedent', 'further_work', 'none')),
    evidence VARCHAR NOT NULL,
    adj_id INTEGER,
    netdebt_item_id INTEGER,
    recon_id INTEGER,
    query_id INTEGER,
    status VARCHAR NOT NULL CHECK (status IN ('draft', 'final', 'dropped')),
    created_run_id VARCHAR NOT NULL,
    created_at TIMESTAMP NOT NULL,
    status_run_id VARCHAR NOT NULL,
    status_at TIMESTAMP NOT NULL,
    final_amount DECIMAL(38, 2),
    final_amount_source VARCHAR,
    final_link_status VARCHAR,
    final_response VARCHAR,
    final_response_source VARCHAR,
    evidence_class VARCHAR CHECK (evidence_class IN ('inference', 'open')),
    CHECK ((adj_id IS NOT NULL)::INTEGER + (netdebt_item_id IS NOT NULL)::INTEGER
        + (recon_id IS NOT NULL)::INTEGER <= 1)
);

CREATE TABLE fdd_finding_flags (
    finding_id INTEGER NOT NULL,
    flag_id INTEGER NOT NULL,
    PRIMARY KEY (finding_id, flag_id)
);

CREATE VIEW fdd_finding_rows AS
WITH live AS (
    SELECT f.*,
        CASE
            WHEN f.adj_id IS NOT NULL
                THEN CASE WHEN f.impact_type = 'revenue' THEN nullif(a.revenue_effect, 0) ELSE a.amount END
            WHEN f.netdebt_item_id IS NOT NULL THEN n.amount
            WHEN f.recon_id IS NOT NULL THEN (
                SELECT CASE WHEN count(*) = count(x.amount) THEN sum(abs(x.amount)) END
                FROM (SELECT coalesce(i.amount_inr,
                        CASE WHEN coalesce(i.currency, 'INR') = 'INR' THEN i.difference END) AS amount
                    FROM recon_items i WHERE i.recon_id = f.recon_id AND i.needs_query) x)
            ELSE q.amount
        END AS live_amount,
        CASE
            WHEN f.adj_id IS NOT NULL THEN 'adjustment #' || f.adj_id
                || CASE WHEN f.impact_type = 'revenue' THEN ' revenue effect' ELSE '' END || ' (' || a.status || ')'
            WHEN f.netdebt_item_id IS NOT NULL
                THEN 'net debt item #' || f.netdebt_item_id || ' (' || n.status || ')'
            WHEN f.recon_id IS NOT NULL
                THEN 'reconciliation ' || r.name || ' ' || r.period || ' run #' || f.recon_id
                    || ' (lines at or above the threshold)'
            WHEN q.amount IS NOT NULL THEN 'query #' || f.query_id
        END AS live_amount_source,
        coalesce(a.status, n.status, q.status) AS link_status,
        q.status AS query_status,
        q.answer AS live_response,
        q.answer_source AS live_response_source,
        CASE
            WHEN a.status = 'rejected' THEN 'linked adjustment #' || f.adj_id || ' is rejected'
            WHEN n.status = 'rejected' THEN 'linked net debt item #' || f.netdebt_item_id || ' is rejected'
            WHEN q.status = 'withdrawn' THEN 'linked query #' || f.query_id || ' is withdrawn'
        END AS link_flag,
        (SELECT list(l.flag_id ORDER BY l.flag_id) FROM fdd_finding_flags l
            WHERE l.finding_id = f.finding_id) AS flag_ids,
        (SELECT list(l.flag_id ORDER BY l.flag_id) FROM fdd_finding_flags l
            JOIN forensic_flags g ON g.flag_id = l.flag_id
            JOIN forensic_runs gr ON gr.forensic_run_id = g.forensic_run_id
            WHERE l.finding_id = f.finding_id AND gr.forensic_run_id <> (
                SELECT max(x.forensic_run_id) FROM forensic_runs x
                WHERE x.engagement_id = gr.engagement_id AND x.test = gr.test
                  AND x.period = gr.period)) AS superseded_flag_ids,
        CASE
            WHEN f.adj_id IS NOT NULL AND a.status = 'accepted' THEN coalesce(ae.class, 'open')
            WHEN f.adj_id IS NOT NULL THEN 'inference'
            WHEN f.netdebt_item_id IS NOT NULL AND n.status = 'accepted'
                THEN CASE WHEN n.period = g.stub THEN 'management' ELSE 'confirmed' END
            WHEN f.netdebt_item_id IS NOT NULL THEN 'inference'
            WHEN f.recon_id IS NOT NULL THEN CASE WHEN r.period = g.stub THEN 'management' ELSE 'confirmed' END
        END AS link_class,
        CASE
            WHEN f.adj_id IS NOT NULL AND a.status = 'accepted'
                THEN 'adjustment #' || f.adj_id || ' accepted; ' || coalesce(ae.class_basis, 'reported EBITDA is missing')
            WHEN f.adj_id IS NOT NULL THEN 'adjustment #' || f.adj_id || ' is ' || a.status || ', not confirmed'
            WHEN f.netdebt_item_id IS NOT NULL AND n.status = 'accepted'
                THEN 'net debt item #' || f.netdebt_item_id || ' accepted, ' || n.period
                    || CASE WHEN n.period = g.stub THEN ' (unaudited stub)' ELSE ' (audited period)' END
            WHEN f.netdebt_item_id IS NOT NULL
                THEN 'net debt item #' || f.netdebt_item_id || ' is ' || n.status || ', not confirmed'
            WHEN f.recon_id IS NOT NULL THEN 'reconciliation of the books of ' || r.period
                || CASE WHEN r.period = g.stub THEN ' (unaudited stub)' ELSE ' (audited period)' END
        END AS link_class_basis
    FROM fdd_findings f
    LEFT JOIN engagement g ON g.engagement_id = f.engagement_id
    LEFT JOIN adjustments a ON a.adj_id = f.adj_id
    LEFT JOIN metric_classes ae ON ae.metric = 'ebitda' AND ae.period = a.period AND ae.scope = a.scope
    LEFT JOIN netdebt_items n ON n.item_id = f.netdebt_item_id
    LEFT JOIN recon_runs r ON r.recon_id = f.recon_id
    LEFT JOIN accountant_queries q ON q.query_id = f.query_id
)
SELECT *,
    CASE WHEN status = 'final' THEN final_amount ELSE live_amount END AS amount,
    CASE WHEN status = 'final' THEN final_amount_source ELSE live_amount_source END AS amount_source,
    CASE WHEN status = 'final' THEN final_response ELSE live_response END AS management_response,
    CASE WHEN status = 'final' THEN final_response_source ELSE live_response_source END AS response_source,
    CASE
        WHEN link_class IS NULL AND query_id IS NULL THEN coalesce(evidence_class, 'inference')
        WHEN query_id IS NULL THEN link_class
        ELSE coalesce(weaker_class(link_class, 'management'), 'management')
    END AS class,
    concat_ws('; ', link_class_basis, CASE WHEN query_id IS NOT NULL THEN 'query #' || query_id || ': an amount under question' END,
        CASE WHEN link_class IS NULL AND query_id IS NULL
            THEN 'no amount link: ' || coalesce(evidence_class, 'inference') || ' as proposed' END) AS class_basis,
    status = 'final' AND (live_amount IS DISTINCT FROM final_amount
        OR live_amount_source IS DISTINCT FROM final_amount_source
        OR link_status IS DISTINCT FROM final_link_status
        OR live_response IS DISTINCT FROM final_response) AS changed_since_final
FROM live;
