"""Run a private PostgreSQL 16 cluster, the real API, and the static Nuxt origin."""

import argparse
import os
import shlex
import signal
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.client import HTTPConnection
from pathlib import Path
from threading import Event, Thread
from time import monotonic, sleep

import sqlalchemy as sa
import uvicorn
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import Engine, URL
from sqlalchemy.orm import Session

from goulash.application.session import MAX_PASSWORD_LENGTH, hash_password
from goulash.bootstrap import create_db_engine
from goulash.main import create_app

from .demo_data import ROOT, load_demo_data, seed
from .origin import origin_server

PUBLIC_DIR = ROOT / "frontend/.output/public"


def demo_passwords() -> dict[str, str]:
    keys = {"anna": "GOULASH_DEMO_ANNA_PASSWORD", "boris": "GOULASH_DEMO_BORIS_PASSWORD"}
    passwords = {login: os.environ.get(key, "") for login, key in keys.items()}
    for login, password in passwords.items():
        if not 12 <= len(password) <= MAX_PASSWORD_LENGTH:
            raise ValueError(f"{keys[login]} must contain 12–{MAX_PASSWORD_LENGTH} characters")
    if passwords["anna"] == passwords["boris"]:
        raise ValueError("Demo passwords must be different")
    return passwords


@contextmanager
def private_database() -> Iterator[Engine]:
    pg_config = os.environ.get("GOULASH_E2E_PG_CONFIG", "pg_config")
    bindir = Path(subprocess.check_output([pg_config, "--bindir"], text=True).strip())
    version = subprocess.check_output([bindir / "postgres", "--version"], text=True).strip()
    if not version.startswith("postgres (PostgreSQL) 16."):
        raise ValueError(f"PostgreSQL 16 is required, found {version}")

    # The short directory also fits the Unix-socket path limit on macOS.
    with tempfile.TemporaryDirectory(prefix="goulash-e2e-", dir="/tmp") as directory:
        cluster = Path(directory) / "db"
        log = Path(directory) / "postgres.log"
        pg_env = {key: value for key, value in os.environ.items() if not key.startswith("PG")}

        def pg(tool, *args):
            subprocess.run([bindir / tool, *args], env=pg_env, check=True)

        pg("initdb", "-D", cluster, "--username=goulash_e2e", "--auth-local=trust",
           "--auth-host=reject", "--encoding=UTF8", "--no-locale", "--no-instructions")
        options = shlex.join(["-h", "", "-k", directory, "-p", "5432", "-c", "unix_socket_permissions=0700"])
        try:
            pg("pg_ctl", "-D", cluster, "-l", log, "-o", options, "-w", "-t", "20", "start")
            pg("createdb", "--host", directory, "--port", "5432", "--username", "goulash_e2e", "goulash_e2e")
            url = URL.create("postgresql+psycopg", username="goulash_e2e", port=5432,
                             database="goulash_e2e", query={"host": directory})
            engine = create_db_engine(url)
            try:
                with engine.connect() as connection:
                    socket_dir = connection.scalar(sa.text("SHOW unix_socket_directories"))
                    if socket_dir != directory:
                        raise RuntimeError("The connection did not reach the private PostgreSQL server")
                    config = Config(str(ROOT / "backend/alembic.ini"))
                    config.attributes["connection"] = connection
                    connection.rollback()
                    command.upgrade(config, "head")
                yield engine
            finally:
                engine.dispose()
        finally:
            if (cluster / "postmaster.pid").exists():
                pg("pg_ctl", "-D", cluster, "-m", "fast", "-w", "-t", "20", "stop")


@contextmanager
def private_api(engine: Engine) -> Iterator[int]:
    config = uvicorn.Config(create_app(engine=engine), host="127.0.0.1", port=0,
                            proxy_headers=False, access_log=False, log_level="warning")
    server = uvicorn.Server(config)
    with config.bind_socket() as listener:
        worker = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            deadline = monotonic() + 10
            while not server.started and worker.is_alive() and monotonic() < deadline:
                sleep(0.02)
            if not server.started:
                raise RuntimeError("FastAPI startup failed")
            yield listener.getsockname()[1]
        finally:
            server.should_exit = True
            worker.join(timeout=10)


@dataclass
class Stand:
    base_url: str
    database_url: str = field(repr=False)
    data: dict
    passwords: dict[str, str] = field(repr=False)
    _engine: Engine = field(repr=False)
    _password_hashes: dict[str, bytes] = field(repr=False)

    def reset(self) -> None:
        with Session(self._engine) as session, session.begin():
            connection = session.connection()
            tables = sa.inspect(connection).get_table_names(schema="public")
            quote = connection.dialect.identifier_preparer.quote
            settings = {"alembic_version", "public_rate_limit_settings", "purchase_units"}
            names = ", ".join(f"public.{quote(name)}" for name in tables if name not in settings)
            # Keep the migration-owned units while removing the orders that reference them.
            connection.exec_driver_sql(f"TRUNCATE {names} RESTART IDENTITY")
            seed(session, self.data, self._password_hashes)


@contextmanager
def open_stand(public_dir: Path = PUBLIC_DIR, port: int = 0) -> Iterator[Stand]:
    public_dir = public_dir.resolve()
    if not all((public_dir / name).is_file() for name in ("index.html", "200.html")):
        raise ValueError(f"Run npm run generate first. Nuxt files are missing in {public_dir}")
    passwords = demo_passwords()
    hashes = {login: hash_password(password) for login, password in passwords.items()}
    with private_database() as engine, private_api(engine) as api_port, origin_server(public_dir, api_port, port) as origin:
        stand = Stand(f"http://127.0.0.1:{origin.server_port}", engine.url.render_as_string(), load_demo_data(),
                      passwords, engine, hashes)
        stand.reset()
        worker = Thread(target=origin.serve_forever, daemon=True)
        worker.start()
        try:
            ready = HTTPConnection("127.0.0.1", origin.server_port, timeout=10)
            try:
                ready.request("GET", "/api/ready")
                reply = ready.getresponse()
                if reply.status != 200:
                    raise RuntimeError(f"FastAPI /api/ready returned {reply.status}: {reply.read().decode()}")
            finally:
                ready.close()
            yield stand
        finally:
            origin.shutdown()
            worker.join()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=0, help="Local origin port (default: choose a free port)")
    parser.add_argument("--public-dir", type=Path, default=PUBLIC_DIR)
    args = parser.parse_args()
    stop = Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    try:
        with open_stand(args.public_dir, args.port) as stand:
            print(stand.base_url, flush=True)
            stop.wait()
    except KeyboardInterrupt:
        pass
    except (ValueError, FileNotFoundError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
