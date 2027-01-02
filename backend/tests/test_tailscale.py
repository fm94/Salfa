"""Tailscale Serve auto-publishing: trusted tailnet HTTPS without per-device certificates."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from starlette.datastructures import Headers

from salfa import tailscale
from salfa.config import Settings
from salfa.server.app import _can_inject_local_token, _websocket_origin_allowed, create_app
from conftest import mock_runtime


def _cp(stdout: str = "", stderr: str = "", code: int = 0):
    return SimpleNamespace(returncode=code, stdout=stdout, stderr=stderr)


def test_loopback_bind_classification():
    assert Settings().server.tailscale_serve is True
    for host in ("127.0.0.1", "localhost", "::1", "127.0.1.1"):
        assert tailscale.is_loopback_bind(host) is True
    for host in ("0.0.0.0", "100.105.166.1", "192.168.1.4", "::"):
        assert tailscale.is_loopback_bind(host) is False


def test_probe_parses_tailscale_status(monkeypatch: pytest.MonkeyPatch):
    status = {
        "BackendState": "Running",
        "Self": {"DNSName": "Austria-Server-2.tail30504f.ts.net.", "ID": "nhVBnzTxPu11CNTRL"},
        "CurrentTailnet": {"MagicDNSEnabled": True},
        "CertDomains": ["tail30504f.ts.net"],
    }
    monkeypatch.setattr(tailscale, "_binary" if hasattr(tailscale, "_binary") else "_tailscale_binary", lambda: "/usr/bin/tailscale")
    monkeypatch.setattr(tailscale, "_run", lambda bin_, args, timeout=6.0: _cp(json.dumps(status)))
    info = tailscale.probe()
    assert info.installed and info.running and info.magic_dns and info.https_enabled
    assert info.fqdn == "austria-server-2.tail30504f.ts.net"
    assert info.node_id == "nhVBnzTxPu11CNTRL"
    assert info.enable_url == "https://login.tailscale.com/f/serve?node=nhVBnzTxPu11CNTRL"


def test_probe_reports_disabled_https_and_missing_binary(monkeypatch: pytest.MonkeyPatch):
    status = {
        "BackendState": "Running",
        "Self": {"DNSName": "austria-server-2.tail30504f.ts.net.", "ID": "node123"},
        "CurrentTailnet": {"MagicDNSEnabled": False},
        "CertDomains": None,
    }
    monkeypatch.setattr(tailscale, "_tailscale_binary", lambda: "/usr/bin/tailscale")
    monkeypatch.setattr(tailscale, "_run", lambda bin_, args, timeout=6.0: _cp(json.dumps(status)))
    info = tailscale.probe()
    assert info.installed and info.running and not info.https_enabled and not info.magic_dns
    assert info.enable_url.endswith("/f/serve?node=node123")
    # No binary: silent no-op.
    monkeypatch.setattr(tailscale, "_tailscale_binary", lambda: None)
    assert tailscale.probe().installed is False
    assert tailscale.ensure_serve(8788).configured is False


def test_ensure_serve_returns_enable_link_when_https_off(monkeypatch: pytest.MonkeyPatch):
    calls: list[list[str]] = []
    monkeypatch.setattr(tailscale, "_tailscale_binary", lambda: "/usr/bin/tailscale")

    def fake_run(bin_, args, timeout=6.0):
        calls.append(list(args))
        if args[:2] == ["status", "--json"]:
            return _cp(json.dumps({
                "BackendState": "Running",
                "Self": {"DNSName": "austria-server-2.tail30504f.ts.net.", "ID": "node123"},
                "CurrentTailnet": {"MagicDNSEnabled": False},
                "CertDomains": None,
            }))
        raise AssertionError(f"unexpected tailscale call when HTTPS is off: {args}")

    monkeypatch.setattr(tailscale, "_run", fake_run)
    res = tailscale.ensure_serve(8788)
    assert res.configured is False
    assert res.enable_url == "https://login.tailscale.com/f/serve?node=node123"
    assert calls == [["status", "--json"]]


def test_ensure_serve_publishes_on_443_and_reuses_existing(monkeypatch: pytest.MonkeyPatch):
    status = {
        "BackendState": "Running",
        "Self": {"DNSName": "austria-server-2.tail30504f.ts.net.", "ID": "node123"},
        "CurrentTailnet": {"MagicDNSEnabled": True},
        "CertDomains": ["tail30504f.ts.net"],
    }
    calls: list[list[str]] = []
    serve_config: dict = {}

    def fake_run(bin_, args, timeout=6.0):
        calls.append(list(args))
        if args[:2] == ["status", "--json"]:
            return _cp(json.dumps(status))
        if args[:2] == ["serve", "status"]:
            return _cp(json.dumps(serve_config))
        if args[:1] == ["serve"]:
            return _cp("Available within your tailnet:\n\nhttps://austria-server-2.tail30504f.ts.net/\n")
        raise AssertionError(args)

    monkeypatch.setattr(tailscale, "_tailscale_binary", lambda: "/usr/bin/tailscale")
    monkeypatch.setattr(tailscale, "_run", fake_run)
    res = tailscale.ensure_serve(8788)
    assert res.configured is True
    assert res.url == "https://austria-server-2.tail30504f.ts.net/"
    assert ["serve", "--bg", "--yes", "--https=443", "http://127.0.0.1:8788"] in calls

    # If the config already maps the fqdn to our target, no new serve command is issued.
    serve_config = {
        "Web": {
            "austria-server-2.tail30504f.ts.net:443": {
                "Handlers": {"/": {"Proxy": "http://127.0.0.1:8788"}}
            }
        }
    }
    calls.clear()
    res2 = tailscale.ensure_serve(8788)
    assert res2.configured and res2.url == "https://austria-server-2.tail30504f.ts.net/"
    assert not any(c[:1] == ["serve"] and c[1:2] != ["status"] for c in calls)


def test_ensure_serve_avoids_occupied_port_and_parses_enable_link(monkeypatch: pytest.MonkeyPatch):
    status = {
        "BackendState": "Running",
        "Self": {"DNSName": "austria-server-2.tail30504f.ts.net.", "ID": "node123"},
        "CurrentTailnet": {"MagicDNSEnabled": True},
        "CertDomains": ["tail30504f.ts.net"],
    }
    occupied = {
        "Web": {
            "austria-server-2.tail30504f.ts.net:443": {
                "Handlers": {"/": {"Proxy": "http://127.0.0.1:9120"}}
            }
        }
    }
    calls: list[list[str]] = []

    def fake_run(bin_, args, timeout=6.0):
        calls.append(list(args))
        if args[:2] == ["status", "--json"]:
            return _cp(json.dumps(status))
        if args[:2] == ["serve", "status"]:
            return _cp(json.dumps(occupied))
        if args[:1] == ["serve"]:
            return _cp("", "Serve is not enabled on your tailnet.\nTo enable, visit:\n https://login.tailscale.com/f/serve?node=node123\n", code=1)
        raise AssertionError(args)

    monkeypatch.setattr(tailscale, "_tailscale_binary", lambda: "/usr/bin/tailscale")
    monkeypatch.setattr(tailscale, "_run", fake_run)
    res = tailscale.ensure_serve(8788)
    assert res.configured is False
    assert res.enable_url == "https://login.tailscale.com/f/serve?node=node123"
    serve_cmds = [c for c in calls if c[:1] == ["serve"] and c[1:2] != ["status"]]
    assert serve_cmds and "--https=8443" in serve_cmds[0]
    assert "http://127.0.0.1:8788" in serve_cmds[0]

    # On success on 8443 the URL includes the port.
    def fake_run_ok(bin_, args, timeout=6.0):
        if args[:2] == ["status", "--json"]:
            return _cp(json.dumps(status))
        if args[:2] == ["serve", "status"]:
            return _cp(json.dumps(occupied))
        if args[:1] == ["serve"]:
            return _cp("Available within your tailnet: https://austria-server-2.tail30504f.ts.net:8443/\n")
        raise AssertionError(args)

    monkeypatch.setattr(tailscale, "_run", fake_run_ok)
    res = tailscale.ensure_serve(8788)
    assert res.configured and res.url == "https://austria-server-2.tail30504f.ts.net:8443/"


def test_health_exposes_trusted_url_and_enable_link(home: Path):
    rt = mock_runtime(home)
    app = create_app(rt, dist_dir=None)
    client = TestClient(app)
    data = client.get("/api/health").json()
    assert data["ok"] is True and data["trusted_url"] == "" and data["trusted_enable_url"] == ""
    rt.tailscale_url = "https://austria-server-2.tail30504f.ts.net/"
    rt.tailscale_enable_url = "https://login.tailscale.com/f/serve?node=node123"
    data = client.get("/api/health").json()
    assert data["trusted_url"] == "https://austria-server-2.tail30504f.ts.net/"
    assert data["trusted_enable_url"].endswith("node=node123")


def test_proxy_headers_never_receive_local_token_and_allow_ws_origin():
    direct = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers=Headers({"host": "127.0.0.1:8788"}))
    assert _can_inject_local_token(direct) is True
    for name in ("x-forwarded-for", "x-forwarded-host", "forwarded", "x-real-ip"):
        proxied = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers=Headers({"host": "127.0.0.1:8788", name: "100.105.166.1"}))
        assert _can_inject_local_token(proxied) is False, name
    fqdn = "austria-server-2.tail30504f.ts.net"
    ws = SimpleNamespace(
        client=SimpleNamespace(host="127.0.0.1"),
        headers=Headers({"host": "127.0.0.1:8788", "origin": f"https://{fqdn}", "x-forwarded-host": fqdn}),
    )
    assert _websocket_origin_allowed(ws) is True
    ws_no_header = SimpleNamespace(
        client=SimpleNamespace(host="127.0.0.1"),
        headers=Headers({"host": "127.0.0.1:8788", "origin": f"https://{fqdn}"}),
    )
    assert _websocket_origin_allowed(ws_no_header) is False
    ws_direct = SimpleNamespace(
        client=SimpleNamespace(host="100.105.166.1"),
        headers=Headers({"host": fqdn, "origin": f"https://{fqdn}"}),
    )
    assert _websocket_origin_allowed(ws_direct) is True
