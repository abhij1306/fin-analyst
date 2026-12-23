CREATE TABLE data_requests (
    engagement_id INTEGER NOT NULL,
    item VARCHAR NOT NULL,
    due_date DATE,
    received BOOLEAN NOT NULL DEFAULT false,
    actor VARCHAR NOT NULL CHECK (actor = 'user' OR actor LIKE 'ai:%'),
    on_request BOOLEAN NOT NULL,
    run_id VARCHAR NOT NULL,
    set_at TIMESTAMP NOT NULL,
    PRIMARY KEY (engagement_id, item)
);
