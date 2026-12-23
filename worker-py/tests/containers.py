"""Real servers for the connector tests, in containers. Set STUDIO_CONNECTOR_TESTS=all (as CI does) to
make every one of them mandatory. Otherwise tests are skipped where Docker is missing, and large images
are downloaded only when they are named, for example STUDIO_CONNECTOR_TESTS=mysql,sqlserver."""

import datetime
import ipaddress
import os
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import docker
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID
from testcontainers.core.container import DockerContainer

_CHOSEN = os.environ.get("STUDIO_CONNECTOR_TESTS", "").split(",")
ALL = "all" in _CHOSEN


def need_large_image(name: str) -> None:
    if not ALL and name not in _CHOSEN:
        pytest.skip(f"the {name} image is downloaded only with STUDIO_CONNECTOR_TESTS={name} or all")
    need_docker()


def need_docker() -> None:
    """Call this before creating a container: without Docker, creating one already fails."""
    try:
        docker.from_env().ping()
    except Exception as e:
        if ALL:
            raise
        pytest.skip(f"no Docker: {type(e).__name__}")


@contextmanager
def server(container: DockerContainer, ready: Callable[[DockerContainer], Any]) -> Iterator[DockerContainer]:
    try:
        container.start()
    except Exception as e:
        if ALL:
            raise
        pytest.skip(f"no Docker: {type(e).__name__}")
    try:
        for _ in range(240):
            try:
                ready(container)
                break
            except Exception:
                container.get_wrapped_container().reload()
                if container.get_wrapped_container().status == "exited":
                    pytest.fail(f"the server ended: {container.get_logs()}")
                time.sleep(0.5)
        else:
            pytest.fail(f"the server did not start: {container.get_logs()}")
        yield container
    finally:
        container.stop()


def certificate(use_rsa: bool = False) -> tuple[str, str]:
    """A self-made authority's certificate for localhost, and its key, as PEM."""
    key = rsa.generate_private_key(65537, 2048) if use_rsa else ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Connector test")])
    now = datetime.datetime.now(datetime.UTC)
    made = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=2))
            .add_extension(x509.SubjectAlternativeName([
                x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .sign(key, hashes.SHA256()))
    return (made.public_bytes(serialization.Encoding.PEM).decode(),
            key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                              serialization.NoEncryption()).decode())
