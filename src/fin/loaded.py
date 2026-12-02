"""Where a file's content is loaded in a company database, by its sha256: as a document
(statements), a diligence source file (`fin ingest --kind`), an operating figures load
(`fin figures load`) or plain tables (`--kind table`). Ingest skips content loaded as any of them
(E105), and an inbox file waits on the Files screen only while its content is loaded as none of
them (`fin.status`)."""

import duckdb

LOADED = """
SELECT sha256, 'doc_id ' || max(doc_id) AS loaded_as FROM documents GROUP BY sha256
UNION ALL
SELECT sha256, 'a ' || replace(any_value(kind), '_', ' ') || ' file (source file_id '
    || max(file_id) || ')' FROM source_files GROUP BY sha256
UNION ALL
SELECT sha256, 'operating figures (load ' || max(file_id) || ')' FROM operating_files
GROUP BY sha256
UNION ALL
SELECT sha256, 'a table (table load ' || max(file_id) || ')' FROM table_files GROUP BY sha256
"""


def loaded_content(con: duckdb.DuckDBPyConnection) -> dict[str, str]:
    """sha256 -> what holds it ('doc_id 3', 'a payroll file (source file_id 2)', ...)."""
    return {sha: what for sha, what in con.execute(LOADED).fetchall()}
