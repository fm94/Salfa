"""Tests for outbound TLS trust configuration (salfa.tls)."""

from __future__ import annotations

import ast
import http.server
import shutil
import ssl
import subprocess
import threading
from pathlib import Path

import certifi
import httpx
import pytest

from salfa import tls
from salfa.providers.base import ChatRequest, ProviderConfig, ProviderError
from salfa.providers.openai_compat import OpenAICompatClient

BACKEND = Path(__file__).resolve().parents[1]
PKG = BACKEND / "salfa"
ENV_VARS = ("SALFA_CA_BUNDLE", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "SALFA_INSECURE_TLS")


@pytest.fixture(autouse=True)
def _clean_tls_env(monkeypatch: pytest.MonkeyPatch):
    for var in ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    tls.reset_cache()
    yield
    tls.reset_cache()


def test_default_verify_uses_os_trust_store():
    ctx = tls.httpx_verify()
    assert ctx is not True, "truststore should provide a system-store SSLContext"
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True
    # cached until the environment changes
    assert tls.httpx_verify() is ctx


async def test_default_context_works_with_httpx():
    # Public TLS endpoint; proves the truststore context is accepted by httpx's async client.
    try:
        async with httpx.AsyncClient(timeout=15.0, verify=tls.httpx_verify()) as client:
            resp = await client.get("https://example.com/")
    except httpx.HTTPError as exc:  # pragma: no cover - network-less CI
        pytest.skip(f"no outbound network: {exc}")
    assert resp.status_code == 200


def test_ca_bundle_env_builds_context(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SALFA_CA_BUNDLE", certifi.where())
    ctx = tls.httpx_verify()
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname is True
    assert not hasattr(ctx, "_ctx"), "a custom bundle uses a plain stdlib SSLContext"
    assert tls.httpx_verify() is ctx


def test_ssl_cert_file_env_is_honoured(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SSL_CERT_FILE", certifi.where())
    ctx = tls.httpx_verify()
    assert isinstance(ctx, ssl.SSLContext)
    assert not hasattr(ctx, "_ctx")


def test_missing_ca_bundle_warns_and_falls_back(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture):
    missing = tmp_path / "nope.pem"
    monkeypatch.setenv("SALFA_CA_BUNDLE", str(missing))
    with caplog.at_level("WARNING", logger="salfa.tls"):
        ctx = tls.httpx_verify()
    assert "SALFA_CA_BUNDLE" in caplog.text
    assert isinstance(ctx, ssl.SSLContext) and ctx.verify_mode == ssl.CERT_REQUIRED
    assert hasattr(ctx, "_ctx"), "falls back to the OS trust store context"


def test_insecure_env_disables_verification(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SALFA_INSECURE_TLS", "1")
    ctx = tls.httpx_verify()
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.verify_mode == ssl.CERT_NONE
    assert ctx.check_hostname is False


def test_ssl_hint_detects_certificate_failures():
    verify_exc = httpx.ConnectError(
        "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get local issuer certificate (_ssl.c:1006)"
    )
    hint = tls.ssl_hint(verify_exc)
    assert "corporate proxy" in hint and "SALFA_CA_BUNDLE" in hint
    assert tls.ssl_hint(ValueError("plain failure")) == ""

    wrapped = ProviderError("outer")
    wrapped.__cause__ = verify_exc
    assert "system trust store" in tls.ssl_hint(wrapped)


async def test_provider_connection_error_includes_ssl_hint():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(
            "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get local issuer certificate (_ssl.c:1006)",
            request=request,
        )

    cfg = ProviderConfig(
        id="commandcode",
        name="Command Code",
        base_url="https://api.commandcode.ai/provider/v1",
        api_key="test-key",
        models=[{"id": "deepseek/deepseek-v4.1-flash", "context_window": 128000, "max_tokens": 8000, "reasoning": "none"}],
    )
    client = OpenAICompatClient(cfg, transport=httpx.MockTransport(handler))
    req = ChatRequest(system="test", messages=[{"role": "user", "content": "hi"}], tools=[], effort="off", max_tokens=16)
    with pytest.raises(ProviderError) as info:
        await client.complete(cfg.models[0], req)
    message = info.value.message
    assert message.startswith("Could not reach Command Code: ")
    assert "SALFA_CA_BUNDLE" in message and "corporate proxy" in message


@pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl CLI not available")
def test_custom_ca_bundle_verifies_private_ca(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    cert = tmp_path / "ca.pem"
    key = tmp_path / "ca.key"
    subprocess.run(
        [
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
            "-keyout", str(key), "-out", str(cert), "-days", "1",
            "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - stdlib naming
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *args) -> None:  # noqa: ANN002
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ctx.load_cert_chain(certfile=str(cert), keyfile=str(key))
    server.socket = server_ctx.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"https://127.0.0.1:{server.server_port}/"
    try:
        # Without the private CA, verification fails (the corporate-proxy situation).
        with pytest.raises(httpx.HTTPError):
            httpx.get(url, timeout=5.0, verify=True)
        # With SALFA_CA_BUNDLE pointing at the CA, httpx trusts it through salfa.tls.
        monkeypatch.setenv("SALFA_CA_BUNDLE", str(cert))
        resp = httpx.get(url, timeout=5.0, verify=tls.httpx_verify())
        assert resp.status_code == 200 and resp.text == "ok"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_every_httpx_call_passes_verify():
    """Regression guard: new outbound HTTP code must use tls.httpx_verify()."""
    calls = {"AsyncClient", "Client", "get", "post", "put", "patch", "delete", "head", "request", "stream"}
    offenders: list[str] = []
    for path in sorted(PKG.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            owner = node.func.value
            if isinstance(owner, ast.Name) and owner.id == "httpx" and node.func.attr in calls:
                if "verify" not in {kw.arg for kw in node.keywords}:
                    offenders.append(f"{path.relative_to(BACKEND)}:{node.lineno} httpx.{node.func.attr}()")
    assert not offenders, "httpx calls without verify=httpx_verify(): " + ", ".join(offenders)
