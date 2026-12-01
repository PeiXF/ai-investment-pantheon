import socket

import pytest


@pytest.fixture(autouse=True)
def block_outbound_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("离线测试禁止联网")

    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.delenv("PANTHEON_SKILL_ROOT", raising=False)
    monkeypatch.delenv("PONDUX_SKILL_ROOT", raising=False)
    monkeypatch.delenv("BUFFETT_SKILL_ROOT", raising=False)
