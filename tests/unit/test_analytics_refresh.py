"""ST-6: a command that changed one company refreshes that company's rows of shared/analytics.duckdb
only; the others stay as they were, and a deleted company's rows are removed."""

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
    ensure_database(analytics_db_path(root), "analytics")
    acme, beta, gone = Run("acme", {}, root), Run("beta", {}, root), Run("gone", {}, root)

    acme_only = refresh_analytics(acme, ["acme"])
    after_acme = companies(root)
    beta_only = refresh_analytics(beta, ["beta"])
    after_beta = companies(root)
    company_db_path(root, "beta").unlink()
    without_beta = refresh_analytics(gone, ["beta"])

    assert after_acme == [("acme", acme.run_id)]
    assert after_beta == [("acme", acme.run_id), ("beta", beta.run_id)]
    assert companies(root) == [("acme", acme.run_id)]
    assert (acme_only, beta_only, without_beta) == (Refresh(1, 0), Refresh(2, 0), Refresh(1, 0))
