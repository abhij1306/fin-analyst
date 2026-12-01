CREATE SEQUENCE data_templates_seq START 1;

CREATE TABLE data_templates (
    template_id INTEGER PRIMARY KEY DEFAULT nextval('data_templates_seq'),
    name VARCHAR NOT NULL CHECK (name IN ('health', 'diligence', 'fdd', 'data_pack', 'inquiries')),
    text VARCHAR NOT NULL,
    sha256 VARCHAR NOT NULL,
    status VARCHAR NOT NULL CHECK (status IN ('proposed', 'confirmed', 'rejected', 'withdrawn')),
    actor VARCHAR NOT NULL,
    on_request BOOLEAN NOT NULL,
    run_id VARCHAR NOT NULL,
    created_at TIMESTAMP NOT NULL,
    decided_run_id VARCHAR,
    decided_at TIMESTAMP
);
