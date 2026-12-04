"""Public fact changes grouped by offer and binding."""

from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session, selectinload

from goulash.application.catalog import DisputedFact, Evidence
from goulash.application.refresh import ConfirmedFact, FactOutcome
from goulash.infrastructure.postgres.catalog_models import Fact, FactEvidence
from goulash.infrastructure.postgres.catalog_store import active_disputes

FactKey = tuple[str, str, UUID | None]
FactState = ConfirmedFact | DisputedFact


def _confirmed(fact: Fact, witness: FactEvidence) -> ConfirmedFact:
    return ConfirmedFact(fact.value, witness.observed_at, Evidence(witness.url, witness.excerpt, witness.observed_at))


def public_facts(session: Session, offer_id: UUID | None) -> dict[FactKey, FactState]:
    if offer_id is None:
        return {}
    facts = session.scalars(sa.select(Fact).where(
        Fact.offer_id == offer_id, Fact.status.in_(("current", "disputed")),
    ).options(selectinload(Fact.active_evidence)).execution_options(populate_existing=True)).all()
    disputes = active_disputes(session, [fact for fact in facts if fact.status == "disputed"])
    results = {}
    for fact in facts:
        key = fact.kind, fact.scope_key, fact.delivery_rule_id
        if fact.id in disputes:
            results[key] = disputes[fact.id]
        elif fact.active_evidence:
            results[key] = _confirmed(fact, fact.active_evidence[0])
        elif fact.last_confirmed_at is not None:
            results[key] = ConfirmedFact(fact.value, fact.last_confirmed_at)
    return results


def binding_facts(
    session: Session, binding_id: UUID, offer_id: UUID | None, last_success_at: datetime | None,
    public: dict[FactKey, FactState],
) -> dict[FactKey, FactState]:
    if offer_id is None or last_success_at is None:
        return {}
    rows = session.execute(
        sa.select(Fact, FactEvidence)
        .join(FactEvidence, FactEvidence.fact_id == Fact.id)
        .where(
            Fact.offer_id == offer_id, FactEvidence.source_binding_id == binding_id,
            FactEvidence.observed_at == last_success_at,
        ),
    )
    results = {}
    for fact, witness in rows:
        key = fact.kind, fact.scope_key, fact.delivery_rule_id
        status = public.get(key)
        results[key] = status if isinstance(status, DisputedFact) else _confirmed(fact, witness)
    return results


def fact_outcomes(
    offer_id: UUID | None,
    url: str,
    before: dict[FactKey, FactState],
    after: dict[FactKey, FactState],
    observed_at: datetime | None,
) -> tuple[FactOutcome, ...]:
    if offer_id is None:
        return ()
    result = []
    for key in sorted(before.keys() | after.keys(), key=str):
        previous, current = before.get(key), after.get(key)
        prior_confirmation = previous if isinstance(previous, ConfirmedFact) else None
        if isinstance(current, DisputedFact):
            if observed_at is None or current != previous:
                result.append(FactOutcome(offer_id, key[0], url, "disputed", None, prior_confirmation, current))
        elif observed_at is None and current is not None:
            result.append(FactOutcome(offer_id, key[0], url, "stale", current))
        elif previous is not None and current is None:
            result.append(FactOutcome(offer_id, key[0], url, "withdrawn", None, prior_confirmation))
        elif current is not None and (prior_confirmation is None or current.value != prior_confirmation.value):
            result.append(FactOutcome(offer_id, key[0], url, "changed", current))
        elif current is not None and (current.last_confirmed_at == observed_at or current != previous):
            result.append(FactOutcome(offer_id, key[0], url, "confirmed", current))
    return tuple(result)
