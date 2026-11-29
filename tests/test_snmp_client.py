"""SNMP walk strategy must respect the protocol version."""

import pytest

from app.snmp_client import SnmpClient, SnmpResponseError


ROOT = "1.3.6.1.2.1.2.2.1"


def test_snmpv1_walk_uses_getnext_without_attempting_getbulk(monkeypatch):
    client = SnmpClient("192.0.2.1", version=1)
    calls = []
    expected = {f"{ROOT}.1": "ether1"}

    def getnext(root, max_rows):
        calls.append(("next", root, max_rows))
        return expected

    monkeypatch.setattr(client, "_walk_bulk", lambda *_: pytest.fail("SNMPv1 must not use GETBULK"))
    monkeypatch.setattr(client, "_walk_next", getnext)

    assert client.walk(ROOT, max_rows=64) == expected
    assert calls == [("next", ROOT, 64)]


def test_snmpv2c_walk_uses_getbulk(monkeypatch):
    client = SnmpClient("192.0.2.1", version=2)
    calls = []
    expected = {f"{ROOT}.1": "ether1"}

    def bulk(root, max_rows):
        calls.append(("bulk", root, max_rows))
        return expected

    monkeypatch.setattr(client, "_walk_bulk", bulk)
    monkeypatch.setattr(client, "_walk_next", lambda *_: pytest.fail("v2c should use GETBULK first"))

    assert client.walk(ROOT, max_rows=64) == expected
    assert calls == [("bulk", ROOT, 64)]


def test_snmpv2c_walk_falls_back_to_getnext_when_getbulk_is_rejected(monkeypatch):
    client = SnmpClient("192.0.2.1", version=2)
    calls = []
    expected = {f"{ROOT}.1": "ether1"}

    def rejected_bulk(root, max_rows):
        calls.append(("bulk", root, max_rows))
        raise SnmpResponseError("SNMP error genErr")

    def getnext(root, max_rows):
        calls.append(("next", root, max_rows))
        return expected

    monkeypatch.setattr(client, "_walk_bulk", rejected_bulk)
    monkeypatch.setattr(client, "_walk_next", getnext)

    assert client.walk(ROOT, max_rows=64) == expected
    assert calls == [("bulk", ROOT, 64), ("next", ROOT, 64)]
