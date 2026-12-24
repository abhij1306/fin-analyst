CREATE TABLE intake_folders (
    folder VARCHAR PRIMARY KEY,
    run_id VARCHAR NOT NULL
);
CREATE TABLE intake_files (
    location VARCHAR PRIMARY KEY,
    name VARCHAR NOT NULL,
    size BIGINT NOT NULL,
    mtime_ns BIGINT NOT NULL,
    sha256 VARCHAR,
    kind VARCHAR NOT NULL,
    profile VARCHAR,
    period VARCHAR,
    reason VARCHAR,
    tried VARCHAR NOT NULL,
    failure VARCHAR,
    removed BOOLEAN NOT NULL DEFAULT false,
    run_id VARCHAR NOT NULL
);
CREATE TABLE file_dates (
    sha256 VARCHAR PRIMARY KEY,
    as_on DATE NOT NULL,
    run_id VARCHAR NOT NULL
);
