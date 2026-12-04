"""Operations for a confirmed company merge."""

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID


class MergeConflict(Exception):
    pass


@dataclass(frozen=True)
class MergedCompany:
    company_id: UUID
    previous_company_id: UUID
    moved_products: int


class CompanyMergeStore(Protocol):
    def merge(self, company_id: UUID, duplicate_id: UUID) -> MergedCompany: ...


def merge_companies(store: CompanyMergeStore, company_id: UUID, duplicate_id: UUID) -> MergedCompany:
    if company_id == duplicate_id:
        raise MergeConflict("identical_company_ids")
    return store.merge(company_id, duplicate_id)
