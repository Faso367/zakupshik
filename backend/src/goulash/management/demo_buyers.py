"""Provision demo buyers after migration with python -m goulash.management.demo_buyers."""

import os

from sqlalchemy.orm import Session

from goulash.application.session import MAX_PASSWORD_LENGTH
from goulash.bootstrap import Settings, create_db_engine
from goulash.infrastructure.postgres.session import PostgresSessionStore

DEMO_BUYERS = (("anna", "Анна"), ("boris", "Борис"))


def provision(db: Session, anna_password: str, boris_password: str) -> None:
    passwords = (anna_password, boris_password)
    if not all(12 <= len(password) <= MAX_PASSWORD_LENGTH for password in passwords):
        raise ValueError(f"Demo passwords must contain 12–{MAX_PASSWORD_LENGTH} characters")
    if anna_password == boris_password:
        raise ValueError("Demo passwords must be different")
    store = PostgresSessionStore(db)
    with db.begin():
        for (username, name), password in zip(DEMO_BUYERS, passwords, strict=True):
            store.provision_buyer(username, name, password)


def main() -> None:
    try:
        settings = Settings.from_env()
        anna_password = os.environ["GOULASH_DEMO_ANNA_PASSWORD"]
        boris_password = os.environ["GOULASH_DEMO_BORIS_PASSWORD"]
    except KeyError as exc:
        raise SystemExit(f"Missing environment variable {exc.args[0]}") from None
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    engine = create_db_engine(settings.database_url)
    try:
        with Session(engine) as db:
            provision(db, anna_password, boris_password)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    finally:
        engine.dispose()
    print("Demo buyers provisioned")


if __name__ == "__main__":
    main()
