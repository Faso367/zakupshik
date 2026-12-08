"""Map source observations to the catalog using the caller's synchronous Session."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, selectinload

from goulash.application.import_catalog import (
    Binding, DeliveryObservation, Imported, Observation, Snapshot, SourceError, SourceSpec,
)
from goulash.domain.legal_identifiers import valid_identifier
from goulash.infrastructure.postgres import catalog_models as db
from goulash.infrastructure.postgres.catalog_store import normalize_category_name

_TERRITORIES = {
    "ru": ("Россия", "country", None),
    "sverdlovsk-oblast": ("Свердловская область", "region", "ru"),
    "ekaterinburg": ("Екатеринбург", "city", "sverdlovsk-oblast"),
}


def lock_source_imports(session: Session) -> None:
    """Serialize identity and fact writes across imports and confirmed merges."""
    session.execute(text("SELECT pg_advisory_xact_lock(647992911, 5)"))


class SourceStore:
    def __init__(
        self, session: Session, spec: SourceSpec | None = None, *, confirmed_company_id: UUID | None = None,
    ):
        self.session = session
        self.spec = spec
        self.confirmed_company_id = confirmed_company_id

    def known_bindings(self, company_id: UUID) -> tuple[Binding, ...]:
        """Read only the registered bindings for the open company."""
        rows = self.session.execute(
            select(db.SourceBinding, db.Source.code)
            .join(db.Source)
            .outerjoin(db.Offer)
            .outerjoin(db.SupplierProduct)
            .where(
                or_(db.SourceBinding.company_id == company_id, db.SupplierProduct.company_id == company_id),
                db.Source.crawl_mode != "disabled",
            )
            .options(selectinload(db.SourceBinding.keys))
            .order_by(db.Source.code, db.SourceBinding.id)
        )
        bindings = []
        for row, code in rows:
            if row.keys:
                external_key = next(
                    (key.external_key for key in row.keys if not key.external_key.startswith("url:")),
                    row.keys[0].external_key,
                )
                bindings.append(Binding(code, external_key, row.current_url, row.id))
        return tuple(bindings)

    def mark_failure(self, binding: Binding, attempted_at: datetime, error: SourceError) -> None:
        """Record a failed attempt while leaving all confirmed observations intact."""
        if binding.binding_id is None:
            return
        row = self.session.get(db.SourceBinding, binding.binding_id, with_for_update=True)
        if row is not None and (row.last_attempt_at is None or attempted_at >= row.last_attempt_at):
            row.last_attempt_at = attempted_at
            row.last_attempt_result = error.code

    def persist(self, snapshot: Snapshot) -> Imported:
        # Serialize importer identity and fact changes across sources. The caller opens
        # this short transaction after fetch/parse and may publish the job result in it.
        lock_source_imports(self.session)
        source = self._source(snapshot.binding.source_code)
        row = self._binding(source.id, snapshot.binding.external_key)
        if snapshot.binding.binding_id is not None and (row is None or row.id != snapshot.binding.binding_id):
            raise SourceError("identity_mismatch", "The registered binding no longer matches the observation")
        # A profile can provide evidence for multiple independently keyed offers.
        # Only the fallback key for entries without a stable ID is URL-unique.

        company, product, offer, company_created, offer_created = self._resolve_offer(source, row, snapshot)
        binding_created = row is None
        if row is None:
            row = db.SourceBinding(source_id=source.id, offer_id=offer.id, current_url=snapshot.page_url, previous_urls=[])
            self.session.add(row)
            self.session.flush()
            self.session.add(db.SourceBindingKey(source_id=source.id, binding_id=row.id, external_key=snapshot.binding.external_key))
        elif row.last_success_at is not None and snapshot.observed_at <= row.last_success_at:
            return Imported(company.id, product.id, offer.id, row.id)

        if row.current_url != snapshot.page_url:
            row.previous_urls = list(dict.fromkeys([*row.previous_urls, row.current_url]))
            row.current_url = snapshot.page_url

        metadata_changed = False
        if snapshot.offer_binding_key is None:
            if not offer_created:
                category_id = self._category(snapshot.category_name)
                if offer.category_id != category_id:
                    offer.category_id = category_id
                    metadata_changed = True
            if company.name != snapshot.company_name:
                company.name = snapshot.company_name
                metadata_changed = True
            if snapshot.legal_name and company.legal_name != snapshot.legal_name:
                company.legal_name = snapshot.legal_name
                metadata_changed = True
            if product.name != snapshot.product_name:
                product.name = snapshot.product_name
                metadata_changed = True
        if snapshot.warehouse is not None and offer.warehouse != snapshot.warehouse:
            offer.warehouse = snapshot.warehouse
            metadata_changed = True

        contacts_changed = self._contacts(company, row, snapshot)
        changed, withdrawn = self._facts(company.id, offer.id, row, snapshot)
        self._save_identity(company, snapshot)
        row.last_success_at = snapshot.observed_at
        if row.last_attempt_at is None or snapshot.observed_at >= row.last_attempt_at:
            row.last_attempt_at = snapshot.observed_at
            row.last_attempt_result = "succeeded"
        self.session.flush()
        return Imported(
            company.id, product.id, offer.id, row.id, company_created=company_created,
            company_changed=not company_created and bool(
                offer_created or binding_created or metadata_changed or contacts_changed or changed or withdrawn
            ),
            offer_created=offer_created, binding_created=binding_created,
            changed_facts=tuple(sorted(changed)), withdrawn_facts=tuple(sorted(withdrawn)),
        )

    def _source(self, code: str) -> db.Source:
        source = self.session.scalar(select(db.Source).where(db.Source.code == code))
        if source is not None:
            if self.spec is not None and (
                self.spec.code != code
                or self.spec.adapter != source.adapter
                or set(self.spec.allowed_hosts) != set(source.allowed_hosts)
            ):
                raise SourceError("identity_mismatch", "Configured source does not match the stored registration")
            return source
        if self.spec is None or self.spec.code != code:
            raise SourceError("source_not_registered", "No configuration for this source")
        source = db.Source(
            code=code, adapter=self.spec.adapter, allowed_hosts=list(self.spec.allowed_hosts),
            kind=self.spec.kind, crawl_mode=self.spec.crawl_mode,
        )
        self.session.add(source)
        self.session.flush()
        return source

    def _binding(self, source_id: UUID, key: str) -> db.SourceBinding | None:
        binding_key = self.session.get(db.SourceBindingKey, (source_id, key))
        return self.session.get(db.SourceBinding, binding_key.binding_id) if binding_key else None

    def _resolve_offer(self, source: db.Source, row: db.SourceBinding | None, snapshot: Snapshot):
        owner = self._identified_company(snapshot)
        if self.confirmed_company_id is not None:
            if owner is not None and owner != self.confirmed_company_id:
                raise SourceError("identity_mismatch", "The page conflicts with the confirmed company")
            owner = self.confirmed_company_id
        primary = self._binding(source.id, snapshot.offer_binding_key) if snapshot.offer_binding_key else row
        if snapshot.offer_binding_key and primary is None:
            raise SourceError("missing_primary_binding", "Import the primary page before its supporting page")
        if primary is not None:
            offer = self.session.get(db.Offer, primary.offer_id)
            if offer is None or (row is not None and row.offer_id != offer.id):
                raise SourceError("identity_mismatch", "The source binding does not match the expected offer")
            product = offer.supplier_product
            company = product.company
            if company.publication_status == "merged" or (owner is not None and owner != company.id):
                raise SourceError("identity_mismatch", "The source reports a different legal identity")
            return company, product, offer, False, False

        company = self.session.get(db.Company, owner) if owner is not None else None
        if self.confirmed_company_id is not None and (company is None or company.publication_status != "published"):
            raise SourceError("identity_mismatch", "The confirmed company is unavailable")
        created = company is None
        if company is None:
            company = db.Company(
                name=snapshot.company_name, legal_name=snapshot.legal_name, publication_status="published",
                verification_status="verified", origin="source",
            )
            self.session.add(company)
            self.session.flush()
        elif company.publication_status == "merged":
            raise SourceError("identity_mismatch", "The verified identifier belongs to a merged company")
        category = self._category(snapshot.category_name)
        product = db.SupplierProduct(company_id=company.id, name=snapshot.product_name)
        self.session.add(product)
        self.session.flush()
        offer = db.Offer(
            supplier_product_id=product.id, category_id=category, warehouse=snapshot.warehouse,
        )
        self.session.add(offer)
        self.session.flush()
        return company, product, offer, created, True

    def _identified_company(self, snapshot: Snapshot) -> UUID | None:
        owners = set()
        for identifier in snapshot.identifiers:
            if not valid_identifier(identifier.kind, identifier.value) or identifier.value not in identifier.excerpt:
                raise SourceError("identity_mismatch", "The source reported an invalid or unsupported legal identifier")
            record = self.session.get(db.CompanyIdentifier, (identifier.kind, identifier.value))
            if record is not None:
                owners.add(record.company_id)
        if len(owners) > 1:
            raise SourceError("identity_mismatch", "Verified identifiers point to different companies")
        return next(iter(owners), None)

    def _save_identity(self, company: db.Company, snapshot: Snapshot) -> None:
        for identifier in snapshot.identifiers:
            if self.session.get(db.CompanyIdentifier, (identifier.kind, identifier.value)) is None:
                other = self.session.scalar(select(db.CompanyIdentifier).where(
                    db.CompanyIdentifier.company_id == company.id, db.CompanyIdentifier.kind == identifier.kind,
                ))
                if other is not None:
                    raise SourceError("identity_mismatch", "The source changed a verified legal identifier")
                self.session.add(db.CompanyIdentifier(kind=identifier.kind, value=identifier.value, company_id=company.id))

    def _category(self, name: str) -> UUID:
        normalized = normalize_category_name(name)
        self.session.execute(
            insert(db.Category).values(name=name, normalized_name=normalized).on_conflict_do_nothing(
                index_elements=[db.Category.normalized_name],
            )
        )
        return self.session.scalar(select(db.Category.id).where(db.Category.normalized_name == normalized))

    def _territory(self, code: str | None) -> UUID | None:
        if code is None:
            return None
        territory = self.session.scalar(select(db.Territory.id).where(db.Territory.code == code))
        if territory is not None:
            return territory
        if code not in _TERRITORIES:
            raise SourceError("unknown_territory", f"Unregistered territory: {code}")
        name, kind, parent_code = _TERRITORIES[code]
        parent = self._territory(parent_code)
        self.session.execute(
            insert(db.Territory).values(code=code, name=name, kind=kind, parent_id=parent)
            .on_conflict_do_nothing(index_elements=[db.Territory.code])
        )
        return self.session.scalar(select(db.Territory.id).where(db.Territory.code == code))

    def _delivery_rule(self, offer_id: UUID, area: DeliveryObservation) -> UUID:
        territory = self._territory(area.territory_code)
        rule = self.session.scalar(select(db.DeliveryRule).where(
            db.DeliveryRule.offer_id == offer_id, db.DeliveryRule.territory_id == territory,
            db.DeliveryRule.method == area.method, db.DeliveryRule.is_excluded == area.is_excluded,
            db.DeliveryRule.parent_rule_id.is_(None),
            db.DeliveryRule.dispatch_location == area.dispatch_location,
            db.DeliveryRule.address_exceptions == list(area.address_exceptions),
        ).order_by(db.DeliveryRule.id))
        if rule is None:
            rule = db.DeliveryRule(
                offer_id=offer_id, territory_id=territory, method=area.method, is_excluded=area.is_excluded,
                dispatch_location=area.dispatch_location, address_exceptions=list(area.address_exceptions),
            )
            self.session.add(rule)
            self.session.flush()
        return rule.id

    def _contacts(self, company: db.Company, row: db.SourceBinding, snapshot: Snapshot) -> bool:
        stored = {
            (contact.kind, contact.value): contact
            for contact in self.session.scalars(select(db.Contact).where(db.Contact.source_binding_id == row.id))
        }
        seen = {(contact.kind, contact.value) for contact in snapshot.contacts}
        for kind, value in seen:
            contact = stored.get((kind, value))
            if contact is None:
                contact = db.Contact(company_id=company.id, source_binding_id=row.id, kind=kind, value=value)
                self.session.add(contact)
            contact.source_url = snapshot.page_url
            contact.observed_at = snapshot.observed_at
        for key in stored.keys() - seen:
            self.session.delete(stored[key])
        return seen != stored.keys()

    def _facts(self, company_id: UUID, offer_id: UUID, row: db.SourceBinding, snapshot: Snapshot):
        incoming = {}

        def add(subject, rule_id, observations):
            for fact in observations:
                key = subject, rule_id, fact.kind, fact.scope_key
                if key in incoming or not fact.excerpt.strip() or fact.value is None:
                    raise SourceError("parse_error", "The source returned duplicate or unsupported observations", http_status=200)
                incoming[key] = fact

        add("company", None, snapshot.company_facts)
        for identifier in snapshot.identifiers:
            add("company", None, (Observation("identifier", identifier.value, identifier.excerpt, identifier.kind),))
        add("offer", None, snapshot.facts)
        for area in snapshot.delivery:
            add("offer", self._delivery_rule(offer_id, area), area.facts)

        subject = or_(db.Fact.company_id == company_id, db.Fact.offer_id == offer_id)

        def fact_key(fact):
            owner = "company" if fact.company_id is not None else "offer"
            return owner, fact.delivery_rule_id, fact.kind, fact.scope_key

        active_facts = {
            fact_key(fact): fact for fact in self.session.scalars(
                select(db.Fact).where(subject, db.Fact.status.in_(("current", "disputed")))
            )
        }
        evidence = {}
        observations = self.session.execute(
            select(db.Fact, db.FactEvidence)
            .join(db.FactEvidence, db.FactEvidence.fact_id == db.Fact.id)
            .join(db.SourceBinding, db.FactEvidence.source_binding_id == db.SourceBinding.id)
            .where(subject, db.FactEvidence.observed_at == db.SourceBinding.last_success_at)
            .order_by(db.FactEvidence.id)
        )
        for fact, witness in observations:
            evidence.setdefault(fact_key(fact), {}).setdefault(witness.source_binding_id, (fact, witness))

        changed, withdrawn = set(), set()
        keys = incoming.keys() | {key for key, witnesses in evidence.items() if row.id in witnesses}
        for key in keys:
            active = active_facts.get(key)
            remaining = evidence.get(key, {})
            prior_observation = remaining.pop(row.id, None)
            peers = sorted(
                remaining.values(), key=lambda pair: (pair[1].observed_at, pair[1].url, pair[1].id), reverse=True,
            )
            observed = incoming.get(key)
            if observed is None and not peers:
                if active is not None and active.origin == "source":
                    active.status = "withdrawn"
                    withdrawn.add(key[2])
                continue
            if active is not None and active.origin == "manual" and observed is None:
                continue

            value = observed.value if observed is not None else peers[0][0].value
            disputed = any(fact.value != value for fact, _ in peers)
            status = "disputed" if disputed else "current"
            old_state = (active.value, active.status) if active is not None else None
            if active is not None and active.value == value and active.origin == "source":
                fact = active
            else:
                if active is not None:
                    active.status = "superseded"
                    self.session.flush()
                fact = next((fact for fact, _ in peers if fact.value == value), None)
                if fact is None:
                    subject, rule_id, kind, scope = key
                    fact = db.Fact(
                        company_id=company_id if subject == "company" else None,
                        offer_id=offer_id if subject == "offer" else None, delivery_rule_id=rule_id,
                        kind=kind, scope_key=scope, value=value, origin="source", status=status,
                    )
                    self.session.add(fact)
            fact.status = status
            latest = max(
                ((witness.observed_at, witness.excerpt) for item, witness in peers if item.value == value),
                default=None,
            )
            if observed is not None:
                if latest is None or snapshot.observed_at >= latest[0]:
                    latest = snapshot.observed_at, observed.excerpt
                self.session.flush()
                self.session.add(db.FactEvidence(
                    fact_id=fact.id, source_binding_id=row.id, url=snapshot.page_url,
                    excerpt=observed.excerpt, observed_at=snapshot.observed_at, adapter_version=snapshot.adapter_version,
                ))
            assert latest is not None
            fact.last_confirmed_at, fact.original_text = latest
            previous_value = prior_observation[0].value if prior_observation is not None else None
            observed_value = observed.value if observed is not None else None
            if old_state != (value, status) or (disputed and previous_value != observed_value):
                changed.add(key[2])
        return changed, withdrawn
