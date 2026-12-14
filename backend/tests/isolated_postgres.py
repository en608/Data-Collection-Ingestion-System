"""Create a disposable local PostgreSQL 16 instance for the opt-in tests."""
import os
import secrets
import subprocess
import time
from contextlib import contextmanager

import psycopg


def _docker(*args, **kwargs):
    return subprocess.check_output(["docker", *args], text=True, **kwargs).strip()


@contextmanager
def isolated_postgres():
    # Never accept a caller-provided database URL or use a remote Docker context.
    endpoint = _docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    if not (os.environ.get("DOCKER_HOST") or endpoint).startswith(("unix://", "npipe://")):
        raise RuntimeError("PostgreSQL tests require a local Docker socket")

    token = secrets.token_hex(12)
    database = f"zhiyu_test_{token}"
    password = secrets.token_hex(30)
    container = _docker(
        "create", "--pull=never", "--platform=linux/amd64", "--name", f"zhiyu-test-{token}",
        "-p", "127.0.0.1::5432", "--tmpfs", "/var/lib/postgresql/data:rw,noexec,nosuid,size=256m",
        "-e", "POSTGRES_DB", "-e", "POSTGRES_PASSWORD", "postgres:16-alpine",
        "-c", "statement_timeout=20000",
        env={**os.environ, "POSTGRES_DB": database, "POSTGRES_PASSWORD": password},
    )
    try:
        _docker("start", container)
        host, port = _docker("port", container, "5432/tcp").split(":")
        if host != "127.0.0.1" or not port.isdigit():
            raise RuntimeError("Expected a single loopback PostgreSQL port")
        deadline = time.monotonic() + 60
        while True:
            try:
                with psycopg.connect(host=host, hostaddr=host, port=port, user="postgres",
                                     password=password, dbname=database, connect_timeout=2) as conn:
                    name, version = conn.execute("SELECT current_database(), current_setting('server_version_num')").fetchone()
                    if name != database or int(version) // 10000 != 16:
                        raise RuntimeError("Unexpected PostgreSQL test instance")
                break
            except psycopg.OperationalError:
                if time.monotonic() > deadline:
                    raise RuntimeError("Temporary PostgreSQL instance did not start") from None
                time.sleep(0.25)
        yield f"postgresql+psycopg://postgres:{password}@{host}:{port}/{database}?hostaddr={host}"
    finally:
        _docker("rm", "-f", "-v", container)
