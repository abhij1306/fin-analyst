CREATE TABLE data_requests (
    engagement_id INTEGER NOT NULL,
    item VARCHAR NOT NULL,
    due_date DATE,
    actor VARCHAR NOT NULL CHECK (actor = 'user' OR actor LIKE 'ai:%'),
    on_request BOOLEAN NOT NULL,
    run_id VARCHAR NOT NULL,
    set_at TIMESTAMP NOT NULL,
    received BOOLEAN NOT NULL DEFAULT false,
    PRIMARY KEY (engagement_id, item)
);
