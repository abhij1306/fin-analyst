"""ST-6: a command that changed one company refreshes that company's rows of shared/analytics.duckdb
and those of any company changed since its rows were read; the others stay as they were, and a
deleted company's rows are removed."""

from pathlib import Path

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

    acme_only = refresh_analytics(acme, ["acme"])
    after_acme = companies(root)
    company_db_path(root, "beta").unlink()
    without_beta = refresh_analytics(gone, ["beta"])

    assert after_acme == [("acme", acme.run_id), ("beta", first.run_id)]
    assert companies(root) == [("acme", acme.run_id)]
    assert (acme_only, without_beta) == (Refresh(2, 0), Refresh(1, 0))


def test_a_company_changed_by_a_command_that_did_not_refresh_is_refreshed_next_time(
    tmp_path: Path,
) -> None:
    root = engagement_root(tmp_path)
    ensure_database(company_db_path(root, "beta"), "company")
    first = Run("first", {}, root)
    refresh_analytics(first)
    with connect(company_db_path(root, "beta"), write=True) as con:
        con.execute("CREATE TABLE written_elsewhere (n INTEGER)")
    later = Run("later", {}, root)

    refresh_analytics(later, [])

    assert companies(root) == [("acme", first.run_id), ("beta", later.run_id)]
