"""ST-6: the dashboard's refresh rebuilds the rows of shared/analytics.duckdb of each company whose
database changed since its rows were read; the others stay as they were, and a deleted company's
rows are removed. An analytics file whose tables differ from analytics.sql is refused like any
database (E002), not made again."""

from pathlib import Path

import pytest

from fin.audit.errors import DependencyVersionMismatch
from fin.audit.logger import Run
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.metrics.export import Refresh, refresh_analytics
from fin.paths import analytics_db_path, company_db_path
from tests.engagement_root import engagement_root


def companies(root: Path) -> list[tuple[str, str]]:
    with connect(analytics_db_path(root)) as con:
        return con.execute("SELECT company, run_id FROM companies ORDER BY company").fetchall()


def test_only_the_changed_company_is_refreshed_and_a_deleted_one_is_removed(
    tmp_path: Path,
) -> None:
    root = engagement_root(tmp_path)
    ensure_database(company_db_path(root, "beta"), "company")
    first, acme, gone = Run("first", {}, root), Run("acme", {}, root), Run("gone", {}, root)
    refresh_analytics(first)
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("CREATE TABLE written_elsewhere (n INTEGER)")

    acme_only = refresh_analytics(acme)
    after_acme = companies(root)
    company_db_path(root, "beta").unlink()
    without_beta = refresh_analytics(gone)

    assert after_acme == [("acme", acme.run_id), ("beta", first.run_id)]
    assert companies(root) == [("acme", acme.run_id)]
    assert (acme_only, without_beta) == (Refresh(2, 0), Refresh(1, 0))


def test_an_analytics_file_with_a_table_missing_is_e002_and_kept(tmp_path: Path) -> None:
    root = engagement_root(tmp_path)
    refresh_analytics(Run("first", {}, root))
    with connect(analytics_db_path(root), write=True) as con:
        con.execute("DROP TABLE coverage")

    with pytest.raises(DependencyVersionMismatch) as error:
        refresh_analytics(Run("again", {}, root))

    assert error.value.code == "E002"
    with connect(analytics_db_path(root)) as con:
        assert con.execute("SELECT count(*) FROM companies").fetchone() == (1,)
