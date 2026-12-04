"""Source import boundary shared by the CLI and the refresh workers."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol
from uuid import UUID


class SourceError(Exception):
    """Expected source failure, with a code for the refresh result."""

    def __init__(
        self, code: str, message: str, *, http_status: int | None = None, retry_after: timedelta | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.http_status = http_status
        self.retry_after = retry_after


@dataclass(frozen=True)
class SourceSpec:
    code: str
    adapter: str
    allowed_hosts: tuple[str, ...]
    kind: str = "supplier"
    crawl_mode: str = "known_pages"


@dataclass(frozen=True)
class Binding:
    source_code: str
    external_key: str
    url: str
    binding_id: UUID | None = None


@dataclass(frozen=True)
class Page:
    url: str
    body: bytes
    observed_at: datetime
    charset: str = "utf-8"

    @property
    def text(self) -> str:
        try:
            return self.body.decode(self.charset, errors="strict")
        except (UnicodeError, LookupError) as exc:
            raise SourceError("parse_error", "Unable to decode the source page", http_status=200) from exc


@dataclass(frozen=True)
class Observation:
    kind: str
    value: object
    excerpt: str
    scope_key: str = ""


@dataclass(frozen=True)
class DeliveryObservation:
    territory_code: str | None
    facts: tuple[Observation, ...]
    method: str = "supplier_delivery"
    is_excluded: bool = False
    dispatch_location: str | None = None
    address_exceptions: tuple[str, ...] = ()


@dataclass(frozen=True)
class ObservedContact:
    kind: str
    value: str


@dataclass(frozen=True)
class VerifiedIdentifier:
    kind: str
    value: str
    excerpt: str


@dataclass(frozen=True)
class Snapshot:
    binding: Binding
    page_url: str
    observed_at: datetime
    adapter_version: str
    company_name: str
    product_name: str
    category_name: str
    facts: tuple[Observation, ...] = ()
    delivery: tuple[DeliveryObservation, ...] = ()
    contacts: tuple[ObservedContact, ...] = ()
    company_facts: tuple[Observation, ...] = ()
    warehouse: str | None = None
    legal_name: str | None = None
    identifiers: tuple[VerifiedIdentifier, ...] = ()
    offer_binding_key: str | None = None


@dataclass(frozen=True)
class Imported:
    company_id: UUID
    supplier_product_id: UUID
    offer_id: UUID
    binding_id: UUID
    company_created: bool = False
    company_changed: bool = False
    offer_created: bool = False
    binding_created: bool = False
    changed_facts: tuple[str, ...] = ()
    withdrawn_facts: tuple[str, ...] = ()


class PageClient(Protocol):
    def fetch(self, url: str) -> Page: ...


class Adapter(Protocol):
    def parse(self, binding: Binding, page: Page) -> Snapshot: ...


class DiscoveryAdapter(Adapter, Protocol):
    def discover(
        self, client: PageClient, seeds: tuple[str, ...],
        *, on_error: Callable[[str, SourceError], None] | None = None,
    ) -> Iterable[Binding]: ...


class ImportStore(Protocol):
    def persist(self, snapshot: Snapshot) -> Imported: ...


def prepare_import(binding: Binding, client: PageClient, adapter: Adapter) -> Snapshot:
    """Perform network access and parsing before the caller starts a transaction."""
    return adapter.parse(binding, client.fetch(binding.url))


def persist_import(store: ImportStore, snapshot: Snapshot) -> Imported:
    """Apply a snapshot within the transaction owned by the caller."""
    return store.persist(snapshot)
