"""The connectors of this worker (ADR-0011)."""

from studio_worker.connectors.ai import AiConnector
from studio_worker.connectors.files import FilesConnector
from studio_worker.connectors.mail import EmailConnector
from studio_worker.connectors.microsoft365 import Microsoft365Connector
from studio_worker.connectors.sdk import Connector
from studio_worker.connectors.sftp import SftpConnector
from studio_worker.connectors.sql import SqlConnector

CONNECTORS: dict[str, Connector] = {c.key: c for c in (
    SqlConnector(), EmailConnector(), Microsoft365Connector(), SftpConnector(), AiConnector(), FilesConnector())}
