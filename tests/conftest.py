import socket

import pytest


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path_factory, monkeypatch):
    """Commands run without --data-dir never reach the user's ~/.pantheon research library."""
    monkeypatch.setenv("PANTHEON_DATA_DIR", str(tmp_path_factory.mktemp("pantheon-data")))
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)


@pytest.fixture(autouse=True)
def block_outbound_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("离线测试禁止联网")

    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.delenv("PANTHEON_SKILL_ROOT", raising=False)
