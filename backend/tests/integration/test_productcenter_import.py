import runpy
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import sqlalchemy as sa

from goulash.infrastructure.postgres import catalog_models as db

BACKEND = Path(__file__).resolve().parents[2]
FIXTURES = BACKEND / "tests" / "fixtures" / "sources" / "productcenter"


def test_productcenter_updates_only_new_companies_and_is_repeatable(test_engine):
    tools = runpy.run_path(str(BACKEND.parent / "research" / "productcenter" / "replay.py"))
    metrics, batch = tools["collect"](FIXTURES)
    assert metrics["eligible_profiles"] == 3

    initial = tools["apply_batch"](test_engine, batch, expected_database=test_engine.url.database)
    assert len(initial["inserted"]) == 2
    assert [row["reason"] for row in initial["omitted"]] == ["duplicate_verified_identity"]
    assert initial["companies_before"] == 0
    assert initial["companies_after"] == 2

    repeat = tools["apply_batch"](test_engine, batch, expected_database=test_engine.url.database)
    assert len(repeat["inserted"]) == 0
    assert repeat["companies_after"] == 2

    with test_engine.connect() as observer:
        assert observer.scalar(sa.select(sa.func.count()).select_from(db.DeliveryRule)) == 0
        assert observer.scalar(sa.select(sa.func.count()).select_from(db.FactEvidence)) >= 4
        assert set(observer.scalars(sa.select(db.Company.verification_status))) == {"verified"}


def test_concurrent_productcenter_batches_only_insert_once(test_engine):
    tools = runpy.run_path(str(BACKEND.parent / "research" / "productcenter" / "replay.py"))
    _, batch = tools["collect"](FIXTURES)
    start = Barrier(2, timeout=5)

    def apply():
        start.wait()
        return tools["apply_batch"](test_engine, batch, expected_database=test_engine.url.database)

    with ThreadPoolExecutor(max_workers=2) as workers:
        futures = [workers.submit(apply) for _ in range(2)]
        results = [future.result(timeout=15) for future in futures]

    assert sorted(len(result["inserted"]) for result in results) == [0, 2]
    assert all(result["companies_after"] == 2 for result in results)
