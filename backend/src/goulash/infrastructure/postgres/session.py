from datetime import timedelta
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from goulash.application.session import (
    SESSION_LIFETIME,
    Buyer,
    Credentials,
    hash_password,
    verify_password,
)
from goulash.infrastructure.postgres.rate_limits import RateLimitWindows

LOGIN_WINDOW = timedelta(minutes=5)
LOGIN_CLIENT_ATTEMPTS = 12
LOGIN_ACCOUNT_ATTEMPTS = 5

metadata = sa.MetaData()

buyers = sa.Table(
    "buyers",
    metadata,
    sa.Column("id", sa.Uuid, primary_key=True),
    sa.Column("username", sa.String(80), nullable=False, unique=True),
    sa.Column("display_name", sa.String(160), nullable=False),
    sa.Column("password_hash", sa.LargeBinary, nullable=False),
)

buyer_sessions = sa.Table(
    "buyer_sessions",
    metadata,
    sa.Column("token_digest", sa.String(64), primary_key=True),
    sa.Column("buyer_id", sa.Uuid, sa.ForeignKey("buyers.id", ondelete="CASCADE"), nullable=False, index=True),
    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
)


class PostgresSessionStore:
    def __init__(self, db: Session):
        self.db = db

    def record_login_attempt(self, client: str, account: str) -> int:
        # The request session has only read CSRF/session state at this point.
        # End the counter transaction before looking up or verifying credentials.
        windows = RateLimitWindows(self.db)
        client_retry = windows.record("login_client", client, LOGIN_WINDOW, LOGIN_CLIENT_ATTEMPTS)
        account_retry = windows.record("login_account", account, LOGIN_WINDOW, LOGIN_ACCOUNT_ATTEMPTS)
        windows.prune_expired()
        self.db.commit()
        return max(client_retry, account_retry)

    def credentials(self, username: str) -> Credentials | None:
        row = self.db.execute(
            sa.select(buyers).where(buyers.c.username == username).with_for_update(read=True)
        ).one_or_none()
        if row is None:
            return None
        return Credentials(Buyer(row.id, row.display_name), row.password_hash)

    def buyer_for_token(self, digest: str) -> Buyer | None:
        row = self.db.execute(
            sa.select(buyers.c.id, buyers.c.display_name)
            .join(buyer_sessions, buyer_sessions.c.buyer_id == buyers.c.id)
            .where(buyer_sessions.c.token_digest == digest, buyer_sessions.c.expires_at > sa.func.now())
        ).one_or_none()
        return Buyer(row.id, row.display_name) if row is not None else None

    def replace_token(self, previous: str | None, digest: str, buyer_id: UUID) -> bool:
        if previous is not None and not self._delete_token(previous):
            return False
        self.db.execute(
            buyer_sessions.delete().where(
                buyer_sessions.c.buyer_id == buyer_id,
                buyer_sessions.c.expires_at <= sa.func.now(),
            )
        )
        self.db.execute(
            buyer_sessions.insert().values(
                token_digest=digest,
                buyer_id=buyer_id,
                expires_at=sa.func.now() + SESSION_LIFETIME,
            )
        )
        self.db.commit()
        return True

    def _delete_token(self, digest: str) -> bool:
        deleted = self.db.scalar(
            buyer_sessions.delete()
            .where(buyer_sessions.c.token_digest == digest)
            .returning(buyer_sessions.c.token_digest)
        )
        return deleted is not None

    def revoke_token(self, digest: str) -> None:
        self._delete_token(digest)
        self.db.commit()

    def provision_buyer(self, username: str, display_name: str, password: str) -> Buyer:
        new_id = uuid4()
        created = self.db.scalar(
            insert(buyers)
            .values(id=new_id, username=username, display_name=display_name, password_hash=hash_password(password))
            .on_conflict_do_nothing(index_elements=[buyers.c.username])
            .returning(buyers.c.id)
        )
        if created is not None:
            return Buyer(created, display_name)

        row = self.db.execute(
            sa.select(buyers).where(buyers.c.username == username).with_for_update()
        ).one()
        if not verify_password(password, row.password_hash):
            self.db.execute(
                buyers.update().where(buyers.c.id == row.id).values(password_hash=hash_password(password))
            )
            self.db.execute(buyer_sessions.delete().where(buyer_sessions.c.buyer_id == row.id))
        if row.display_name != display_name:
            self.db.execute(buyers.update().where(buyers.c.id == row.id).values(display_name=display_name))
        return Buyer(row.id, display_name)
