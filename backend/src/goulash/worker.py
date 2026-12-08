"""Run the PostgreSQL-backed collector, or submit and wait for a weekly run."""

import argparse
import json
import logging
import os
import signal
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from datetime import timedelta
from threading import Event
from time import monotonic, sleep
from typing import cast
from uuid import UUID, uuid4

from sqlalchemy.orm import Session, sessionmaker

from goulash.application.import_catalog import (
    Adapter, Binding, DiscoveryAdapter, Page, PageClient, Snapshot, SourceError, prepare_import, persist_import,
)
from goulash.application.refresh import (
    BindingTarget, CollectionFailure, JobState, Lease, SourceResult, SourceTarget,
)
from goulash.bootstrap import Settings, create_db_engine, create_session_factory
from goulash.infrastructure.postgres.catalog_models import SourceBindingKey
from goulash.infrastructure.postgres.jobs import ACTIVE_STATES, PostgresRefreshJobs
from goulash.infrastructure.postgres.jobs_observations import binding_facts, fact_outcomes, public_facts
from goulash.infrastructure.postgres.jobs_models import DedupReview
from goulash.infrastructure.postgres.merge import DiscoveryMatches, record_review, resolve_company_id
from goulash.infrastructure.postgres.source_store import SourceStore, lock_source_imports
from goulash.infrastructure.postgres.weekly import PostgresWeeklyRuns, configure_discovery
from goulash.infrastructure.sources.http import HttpClient
from goulash.infrastructure.sources.pilot import PILOT_ADAPTERS
from goulash.infrastructure.sources.productcenter import ProductCenter, SPEC as PRODUCTCENTER_SPEC

logger = logging.getLogger(__name__)
MAX_DISCOVERY_PROFILES = 180
MAX_DISCOVERY_SEEDS = 6
MAX_DISCOVERY_PAGES = MAX_DISCOVERY_PROFILES + MAX_DISCOVERY_SEEDS
DISCOVERY_HTTP_BUDGET = MAX_DISCOVERY_PAGES * 4 + 4
DISCOVERY_INLINE_PAUSE = 30
PRODUCTCENTER_SEED = (
    "https://productcenter.ru/producers/r-svierdlovskaia-obl-209/catalog-produkty-pitaniia-45"
)
ADAPTERS: Mapping[str, Adapter] = {**PILOT_ADAPTERS, PRODUCTCENTER_SPEC.adapter: ProductCenter()}


@dataclass(frozen=True)
class Collected:
    snapshots: tuple[Snapshot, ...] = ()
    failures: tuple[CollectionFailure, ...] = ()


def _failure(error: SourceError, url: str | None = None) -> CollectionFailure:
    retry = None
    status = error.http_status
    if error.code in ("timeout", "network_error") or status == 429 or (status is not None and 500 <= status < 600):
        retry = error.retry_after if error.retry_after is not None else timedelta(seconds=2)
    code = "source_unavailable" if status is not None and 500 <= status < 600 else error.code
    return CollectionFailure(code, retry, status, url)


def _default_client(source: SourceTarget) -> PageClient:
    if source.discovery_url is not None:
        return HttpClient(source.allowed_hosts, max_requests=DISCOVERY_HTTP_BUDGET)
    return HttpClient(source.allowed_hosts)


class LeaseEnded(Exception):
    pass


class DiscoveryBudgetExceeded(Exception):
    pass


class DiscoveryDeferred(Exception):
    pass


class DiscoveryPages:
    """Keep the most recent discovery response for parsing without another request."""

    def __init__(self, client: PageClient, renew: Callable[[], bool]):
        self.client = client
        self.renew = renew
        self.last_url: str | None = None
        self.last_page: Page | None = None
        self.pages_fetched = 0
        self.pause_until = 0.0

    def fetch(self, url: str) -> Page:
        if self.last_page is not None and url in (self.last_url, self.last_page.url):
            return self.last_page
        if self.pages_fetched >= MAX_DISCOVERY_PAGES:
            raise DiscoveryBudgetExceeded
        while (pause := self.pause_until - monotonic()) > 0:
            if pause > DISCOVERY_INLINE_PAUSE:
                # The failed HTTP response already carries the server's wait interval.
                raise DiscoveryDeferred
            self._check_lease()
            sleep(min(pause, 15))
        self._check_lease()
        self.pages_fetched += 1
        try:
            self.last_page = self.client.fetch(url)
        except SourceError as exc:
            if exc.http_status == 429 and exc.retry_after is not None:
                self.pause_until = monotonic() + exc.retry_after.total_seconds()
            raise
        self.last_url = url
        return self.last_page

    def _check_lease(self) -> None:
        if not self.renew():
            raise LeaseEnded


class Worker:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        *,
        adapters: Mapping[str, Adapter] = ADAPTERS,
        client_factory: Callable[[SourceTarget], PageClient] = _default_client,
        productcenter_seeds: tuple[str, ...] = (),
    ):
        self.sessions = sessions
        self.adapters = adapters
        self.client_factory = client_factory
        self.productcenter_seeds = productcenter_seeds
        self.claimed = 0

    def _renew(self, lease: Lease) -> bool:
        with self.sessions.begin() as session:
            return PostgresRefreshJobs(session).renew(lease)

    def collect(self, lease: Lease) -> tuple[Collected, ...] | None:
        clients: dict[UUID, PageClient] = {}
        deferred: dict[UUID, CollectionFailure] = {}
        if lease.discovery_source is not None:
            try:
                return (self._discover(lease.discovery_source, lease),)
            except LeaseEnded:
                return None

        collected = []
        for target in lease.bindings:
            if not self._renew(lease):
                return None
            pause = deferred.get(target.source.id)
            if pause is not None:
                collected.append(Collected(failures=(pause,)))
                continue
            try:
                adapter = self._adapter(target.source)
                if target.source.id not in clients:
                    clients[target.source.id] = self.client_factory(target.source)
                key = next((key for key in target.external_keys if not key.startswith("url:")), None)
                if key is None:
                    key = next(iter(target.external_keys), None)
                if key is None:
                    raise SourceError("identity_mismatch", "The binding has no external identity")
                binding = Binding(target.source.code, key, target.url, target.id)
                snapshot = self._prepare(binding, clients[target.source.id], adapter)
                collected.append(Collected((snapshot,)))
            except SourceError as exc:
                failure = _failure(exc)
                collected.append(Collected(failures=(failure,)))
                if exc.http_status == 429 and exc.retry_after is not None and exc.retry_after > timedelta():
                    deferred[target.source.id] = CollectionFailure(
                        "source_throttled", exc.retry_after, exc.http_status,
                    )
        return tuple(collected)

    def _adapter(self, source: SourceTarget) -> Adapter:
        adapter = self.adapters.get(source.adapter)
        if adapter is None:
            raise SourceError("unknown_adapter", "The configured adapter is unavailable")
        return adapter

    def _prepare(self, binding: Binding, client: PageClient, adapter: Adapter) -> Snapshot:
        snapshot = prepare_import(binding, client, adapter)
        if snapshot.binding != binding:
            raise SourceError("identity_mismatch", "The parser returned a different binding")
        return snapshot

    def _discover(self, source: SourceTarget, lease: Lease) -> Collected:
        snapshots = []
        errors = []
        try:
            adapter = self._adapter(source)
            if not callable(getattr(adapter, "discover", None)):
                raise SourceError("discovery_not_supported", "The configured adapter has no discovery operation")
            client = DiscoveryPages(self.client_factory(source), lambda: self._renew(lease))
            seeds = (source.discovery_url,)
            if source.code == PRODUCTCENTER_SPEC.code and self.productcenter_seeds:
                seeds = tuple(dict.fromkeys(self.productcenter_seeds))
            if len(seeds) > MAX_DISCOVERY_SEEDS:
                raise SourceError("discovery_limit", "Discovery exceeded its seed budget")
            seen = set()
            def on_error(url: str, error: SourceError) -> None:
                errors.append(_failure(error, url))

            bindings = cast(DiscoveryAdapter, adapter).discover(client, seeds, on_error=on_error)
            for binding in bindings:
                if binding.binding_id is not None or binding.source_code != source.code:
                    raise SourceError("identity_mismatch", "Discovery returned an invalid source binding")
                if binding.external_key in seen:
                    continue
                seen.add(binding.external_key)
                try:
                    snapshots.append(self._prepare(binding, client, adapter))
                except SourceError as exc:
                    errors.append(_failure(exc, binding.url))
        except SourceError as exc:
            errors.append(_failure(exc, source.discovery_url))
        except DiscoveryBudgetExceeded:
            errors.append(CollectionFailure("discovery_limit", url=source.discovery_url))
        except DiscoveryDeferred:
            # Keep completed profiles and the failed URL. No more requests to a
            # throttled discovery source are sent during this attempt.
            pass
        return Collected(tuple(snapshots), tuple(errors))

    def apply(self, lease: Lease, collected: tuple[Collected, ...]) -> JobState | None:
        with self.sessions.begin() as session:
            jobs = PostgresRefreshJobs(session)
            job = jobs.lock_live_lease(lease)
            if job is None:
                return None
            # Coordinate lock order with the B05 importer before locking a binding.
            lock_source_imports(session)
            if not jobs.renew(lease):
                return None
            results = []
            retries = []
            if lease.discovery_source is not None:
                self._apply_discovery(session, lease.discovery_source, collected[0], results, retries)
            else:
                for target, result in zip(lease.bindings, collected, strict=True):
                    self._apply_binding(session, target, result, results, retries)
            backoff = timedelta(seconds=2 ** job.attempt_count)
            retry_delay = max(max(retries), backoff) if retries else None
            return jobs.finish(
                job, tuple(results),
                retry_delay=retry_delay,
                error=None if results else "no_registered_source",
            )

    def _apply_binding(self, session, target: BindingTarget, collected: Collected, results, retries) -> None:
        jobs = PostgresRefreshJobs(session)
        row = jobs.lock_binding(target)
        if row is None:
            results.append(SourceResult(target.id, "identity_mismatch", url=target.url))
            return
        before = public_facts(session, target.offer_id)
        failures = list(collected.failures)
        if collected.snapshots:
            snapshot = collected.snapshots[0]
            try:
                with session.begin_nested():
                    imported = persist_import(SourceStore(session), snapshot)
                    if imported.company_id != target.company_id:
                        raise SourceError("identity_mismatch", "The import returned another company")
            except SourceError as exc:
                failures.append(_failure(exc))
            else:
                after = public_facts(session, imported.offer_id)
                results.append(SourceResult(
                    target.id, changed=imported.company_changed, url=row.current_url,
                    last_success_at=row.last_success_at,
                    facts=fact_outcomes(imported.offer_id, row.current_url, before, after, snapshot.observed_at),
                ))
        if failures:
            failure = failures[0]
            last_seen = binding_facts(session, target.id, target.offer_id, row.last_success_at, before)
            row.last_attempt_at = jobs.now()
            row.last_attempt_result = failure.code
            if failure.retry_after is not None:
                retries.append(failure.retry_after)
            results.append(SourceResult(
                target.id, failure.code, url=row.current_url, last_success_at=row.last_success_at,
                http_status=failure.http_status,
                facts=fact_outcomes(target.offer_id, row.current_url, last_seen, last_seen, None),
                retry_after=failure.retry_after,
            ))

    def _apply_discovery(self, session, source: SourceTarget, collected: Collected, results, retries) -> None:
        failures = list(collected.failures)
        matches = DiscoveryMatches(session)
        for snapshot in collected.snapshots:
            external_key = snapshot.binding.external_key
            known = session.get(SourceBindingKey, (source.id, external_key))
            if known is not None:
                # The weekly company job is responsible for known pages.
                results.append(SourceResult(source.id, discovery_key=external_key, url=snapshot.page_url))
                continue
            review = session.get(DedupReview, (source.id, external_key))
            confirmed = None
            if review is not None and review.resolved_company_id is not None:
                confirmed = resolve_company_id(session, review.resolved_company_id)
            if confirmed is None:
                reason = review.reason if review is not None else matches.reason(snapshot)
                if reason is not None:
                    record_review(session, source.id, external_key, reason)
                    results.append(SourceResult(source.id, review_count=1, discovery_key=external_key, url=snapshot.page_url))
                    continue
            try:
                with session.begin_nested():
                    imported = persist_import(SourceStore(session, confirmed_company_id=confirmed), snapshot)
            except SourceError as exc:
                if confirmed is None and exc.code == "identity_mismatch":
                    record_review(session, source.id, external_key, exc.code)
                    results.append(SourceResult(source.id, review_count=1, discovery_key=external_key, url=snapshot.page_url))
                else:
                    failures.append(_failure(exc, snapshot.page_url))
                continue
            matches.remember(imported.company_id, snapshot)
            results.append(SourceResult(
                source.id, changed=imported.company_changed, discovery_key=external_key, url=snapshot.page_url,
                last_success_at=snapshot.observed_at,
                new_company_ids=(imported.company_id,) if imported.company_created else (),
                merged_company_ids=(imported.company_id,) if not imported.company_created and imported.binding_created else (),
            ))
        for failure in failures:
            if failure.retry_after is not None:
                retries.append(failure.retry_after)
            results.append(SourceResult(
                source.id, failure.code, url=failure.url or source.discovery_url, http_status=failure.http_status,
                retry_after=failure.retry_after,
            ))
        if not results:
            results.append(SourceResult(source.id, url=source.discovery_url))

    def run_once(self) -> bool:
        with self.sessions.begin() as session:
            PostgresWeeklyRuns(session).advance()
        with self.sessions.begin() as session:
            lease = PostgresRefreshJobs(session).claim(prefer_weekly=self.claimed % 4 == 3)
        if lease is None:
            return False
        self.claimed += 1
        collected = self.collect(lease)
        if collected is not None:
            self.apply(lease, collected)
        with self.sessions.begin() as session:
            PostgresWeeklyRuns(session).advance()
        return True

    def run_forever(self, stop: Event) -> None:
        while not stop.is_set():
            try:
                if self.run_once():
                    continue
            except Exception:
                logger.exception("Worker iteration failed")
            stop.wait(1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    subcommands.add_parser("serve")
    weekly = subcommands.add_parser("weekly")
    weekly.add_argument("--wait", action="store_true", help="Wait for the running worker to finish the run")
    weekly.add_argument("--timeout", type=float, default=5400, help="Maximum wait in seconds")
    weekly.add_argument("--new-run", action="store_true", help="Request a separate controlled run")
    args = parser.parse_args(argv)
    if args.command == "weekly" and args.timeout <= 0:
        parser.error("--timeout must be positive")

    logging.basicConfig(level=logging.INFO)
    seeds = tuple(os.environ.get("GOULASH_PRODUCTCENTER_SEEDS", PRODUCTCENTER_SEED).split())
    engine = create_db_engine(Settings.from_env().database_url)
    try:
        sessions = create_session_factory(engine)
        if args.command == "serve":
            stop = Event()
            signal.signal(signal.SIGTERM, lambda *_: stop.set())
            signal.signal(signal.SIGINT, lambda *_: stop.set())
            Worker(sessions, productcenter_seeds=seeds).run_forever(stop)
            return 0
        with sessions.begin() as session:
            if seeds:
                configure_discovery(session, PRODUCTCENTER_SPEC, seeds[0])
            run = PostgresWeeklyRuns(session).start(run_key=f"manual-{uuid4()}" if args.new_run else None)
        print(json.dumps(asdict(run), default=str, ensure_ascii=False), flush=True)
        if not args.wait:
            return 0
        deadline = monotonic() + args.timeout
        wait = Event()
        while run.state in ACTIVE_STATES:
            remaining = deadline - monotonic()
            if remaining <= 0:
                logger.error("Weekly run %s exceeded the wait timeout", run.id)
                return 124
            wait.wait(min(remaining, 1))
            with sessions() as session:
                run = PostgresWeeklyRuns(session).get(run.id)
                if run is None:
                    raise RuntimeError("Weekly run disappeared")
        print(json.dumps(asdict(run), default=str, ensure_ascii=False), flush=True)
        return 0 if run.state == JobState.SUCCEEDED else 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
