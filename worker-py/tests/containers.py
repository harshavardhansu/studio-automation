"""Real servers for the connector tests, in containers. Set STUDIO_CONNECTOR_TESTS=all (as CI does) to
make every one of them mandatory. Otherwise tests are skipped where Docker is missing, and large images
are downloaded only when they are named, for example STUDIO_CONNECTOR_TESTS=mysql,sqlserver."""

import datetime
import hashlib
import ipaddress
import os
import time
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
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


# An open model (Qwen2.5 1.5B Instruct, Apache License 2.0) on the server of the llama.cpp project (MIT
# License). Everything runs on this machine. The model file is kept in .models, outside version control.
_MODEL = "qwen2.5-1.5b-instruct-q4_k_m.gguf"
_MODEL_SHA256 = "6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e"
_MODEL_URL = ("https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/"
              f"91cad51170dc346986eccefdc2dd33a9da36ead9/{_MODEL}")
_MODEL_SERVER = "ghcr.io/ggml-org/llama.cpp:server"
MODEL_KEY = "model-key-123"


def _model_file() -> Path:
    file = Path(os.environ.get("STUDIO_MODEL_DIR") or Path(__file__).parents[2] / ".models") / _MODEL
    if not file.exists():
        file.parent.mkdir(exist_ok=True)
        part = file.with_suffix(".part")
        urllib.request.urlretrieve(_MODEL_URL, part)
        with part.open("rb") as content:
            assert hashlib.file_digest(content, "sha256").hexdigest() == _MODEL_SHA256, "not the expected model"
        part.replace(file)
    return file


@contextmanager
def local_model() -> Iterator[tuple[int, str]]:
    """The port and name of a real model that answers the same way every time."""
    need_large_image("ai")
    container = (DockerContainer(_MODEL_SERVER).with_volume_mapping(str(_model_file().parent), "/models", "ro")
                 .with_command(f"-m /models/{_MODEL} --alias qwen2.5-1.5b --host 0.0.0.0 --port 8080 --jinja "
                               f"--api-key {MODEL_KEY} --ctx-size 8192 --parallel 1 --temp 0 --seed 1")
                 .with_exposed_ports(8080))

    def ready(c: DockerContainer) -> None:
        with urllib.request.urlopen(f"http://localhost:{c.get_exposed_port(8080)}/health", timeout=2) as answer:
            assert answer.status == 200

    with server(container, ready) as c:
        yield int(c.get_exposed_port(8080)), "qwen2.5-1.5b"
