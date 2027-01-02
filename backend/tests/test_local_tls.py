"""Local HTTPS: local CA + leaf certificate for direct IP access, CLI modes and TLS routes."""

from __future__ import annotations

import datetime as dt
import os
import stat
import ssl
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.x509.oid import ExtendedKeyUsageOID
from fastapi.testclient import TestClient

from salfa import local_tls
from salfa.config import Settings
from salfa.server.app import create_app
from conftest import mock_runtime


def test_resolve_tls_mode_auto_https_for_non_loopback():
    assert Settings().server.https is True
    assert local_tls.resolve_tls_mode(True, "0.0.0.0") is True
    assert local_tls.resolve_tls_mode(True, "192.168.1.50") is True
    assert local_tls.resolve_tls_mode(True, "127.0.0.1") is False
    assert local_tls.resolve_tls_mode(True, "localhost") is False
    assert local_tls.resolve_tls_mode(True, "::1") is False
    assert local_tls.resolve_tls_mode(False, "0.0.0.0") is False
    assert local_tls.resolve_tls_mode(False, "127.0.0.1", force_https=True) is True
    assert local_tls.resolve_tls_mode(True, "0.0.0.0", force_http=True) is False
    with pytest.raises(ValueError):
        local_tls.resolve_tls_mode(True, "0.0.0.0", force_https=True, force_http=True)


def _load(path: Path) -> x509.Certificate:
    return x509.load_pem_x509_certificate(path.read_bytes())


def test_local_tls_generates_ca_and_valid_leaf_for_ips(tmp_path: Path):
    home = tmp_path / "home"
    tls = local_tls.ensure_local_tls(home, ["10.20.30.40", "0.0.0.0"])
    assert tls.certfile.is_file() and tls.keyfile.is_file() and tls.cafile.is_file()
    cert = _load(tls.certfile)
    ca = _load(tls.cafile)
    # CA constraints and key protection (0600 keys, 0700 dir).
    assert ca.extensions.get_extension_for_class(x509.BasicConstraints).value.ca is True
    assert cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca is False
    if os.name != "nt":
        assert stat.S_IMODE(tls.keyfile.stat().st_mode) == 0o600
        assert stat.S_IMODE((home / "tls" / "ca.key").stat().st_mode) == 0o600
        assert stat.S_IMODE((home / "tls").stat().st_mode) == 0o700
    # Leaf is issued by the CA, valid <= 398 days (Apple requirement), SAN covers hostname + IPs.
    cert.verify_directly_issued_by(ca)
    now = dt.datetime.now(dt.timezone.utc)
    assert (cert.not_valid_after_utc - now) <= dt.timedelta(days=398)
    assert (cert.not_valid_after_utc - now) > dt.timedelta(days=300)
    eku = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    assert ExtendedKeyUsageOID.SERVER_AUTH in eku
    san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    dns = set(san.get_values_for_type(x509.DNSName))
    ips = {str(ip) for ip in san.get_values_for_type(x509.IPAddress)}
    assert "localhost" in dns and "127.0.0.1" in ips and "::1" in ips
    assert "10.20.30.40" in ips
    assert "0.0.0.0" not in ips  # wildcard bind is not a SAN
    assert tls.certfile.stat().st_size > 500
    # Second call is stable: same CA, same leaf serial.
    tls2 = local_tls.ensure_local_tls(home, ["10.20.30.40"])
    assert tls2.cafile.read_bytes() == tls.cafile.read_bytes()
    assert _load(tls2.certfile).serial_number == cert.serial_number
    # A new IP refreshes the leaf (new SAN) while keeping the trusted CA.
    tls3 = local_tls.ensure_local_tls(home, ["10.20.30.40", "10.20.30.41"])
    assert tls3.cafile.read_bytes() == tls.cafile.read_bytes()
    leaf3 = _load(tls3.certfile)
    assert leaf3.serial_number != cert.serial_number
    ips3 = {str(ip) for ip in leaf3.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.IPAddress)}
    assert {"10.20.30.40", "10.20.30.41"} <= ips3
    leaf3.verify_directly_issued_by(ca)


def test_local_tls_repairs_missing_or_corrupt_files(tmp_path: Path):
    home = tmp_path / "home"
    tls = local_tls.ensure_local_tls(home)
    (home / "tls" / "server.crt").write_text("garbage", encoding="utf-8")
    tls2 = local_tls.ensure_local_tls(home)
    assert _load(tls2.certfile).serial_number != 0
    # CA private key is still valid; context loads it.
    ctx = local_tls.local_server_verify(home)
    assert isinstance(ctx, ssl.SSLContext)
    assert local_tls.ca_cert_path(home) == tls.cafile
    assert local_tls.local_server_verify(tmp_path / "other") is None


def test_tls_certificate_routes_serve_public_ca_and_help_page(home: Path):
    rt = mock_runtime(home)
    app = create_app(rt, dist_dir=None)
    client = TestClient(app)
    # Before HTTPS has been enabled there is nothing to download.
    assert client.get("/tls/ca.crt").status_code == 404
    assert client.get("/tls").status_code == 404
    tls = local_tls.ensure_local_tls(rt.paths.home)
    r = client.get("/tls/ca.crt")  # no auth: the CA certificate is public
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/x-x509-ca-cert")
    assert "salfa-ca.crt" in r.headers["content-disposition"]
    assert r.content == tls.cafile.read_bytes()
    r = client.get("/tls")
    assert r.status_code == 200 and "Download Salfa CA certificate" in r.text
    assert "Certificate Trust Settings" in r.text and "/tls/ca.crt" in r.text
    assert "default-src 'self'" in r.headers["content-security-policy"]


def test_spawn_restart_preserves_tls_scheme(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from salfa import update as update_mod

    def argv_for(tls: str | None) -> list[str]:
        captured: dict = {}
        monkeypatch.setattr(update_mod, "_detached_popen", lambda argv, **kw: captured.update(argv=argv))
        update_mod.spawn_restart(str(tmp_path), "0.0.0.0", 8788, tls=tls)
        return captured["argv"]

    assert "--https" in argv_for("https")
    assert "--http" in argv_for("http")
    plain = argv_for(None)
    assert "--https" not in plain and "--http" not in plain


def test_describe_private_keys_never_serialized_in_help():
    # Sanity guard for the onboarding page: it must not link the CA key or server key.
    from salfa.server.app import TLS_HELP_HTML

    assert "ca.key" in TLS_HELP_HTML  # only as an explanatory note
    assert 'href="/tls/ca.key"' not in TLS_HELP_HTML and 'href="/tls/server.key"' not in TLS_HELP_HTML
