"""Outbound HTTPS trust configuration shared by every Salfa HTTP client.

Why this module exists: Python's ``httpx`` defaults to the fixed *certifi* CA bundle, which
only contains public root CAs. On a corporate Windows/macOS machine behind a TLS-inspecting
proxy, the company root CA lives in the **operating system trust store** — certifi never sees
it, so every request fails with::

    [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed:
    unable to get local issuer certificate (_ssl.c:1006)

:func:`httpx_verify` returns the ``verify=`` value for httpx that trusts the OS store through
``truststore`` (Windows CryptoAPI / macOS Keychain / Linux system OpenSSL store). Overrides:

* ``SALFA_CA_BUNDLE`` (or the standard ``SSL_CERT_FILE`` / ``REQUESTS_CA_BUNDLE``) — path to a
  PEM file with additional root CA(s); loaded on top of the default context.
* ``SALFA_INSECURE_TLS=1`` — opt-in, skips certificate verification (last resort for proxies
  whose root CA cannot be exported; never enabled by default).
"""

from __future__ import annotations

import logging
import os
import ssl
import threading
from pathlib import Path

logger = logging.getLogger("salfa.tls")

_TRUTHY = ("1", "true", "yes", "on")
_CA_ENV_VARS = ("SALFA_CA_BUNDLE", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE")

_cache_lock = threading.Lock()
_cached_key: tuple[str, ...] | None = None
_cached_verify: ssl.SSLContext | bool | None = None


def _env_key() -> tuple[str, ...]:
    return tuple((os.environ.get(name) or "").strip() for name in (*_CA_ENV_VARS, "SALFA_INSECURE_TLS"))


def _ca_bundles() -> list[str]:
    bundles: list[str] = []
    for var in _CA_ENV_VARS:
        raw = (os.environ.get(var) or "").strip().strip('"').strip("'")
        if not raw:
            continue
        path = Path(raw).expanduser()
        if not path.is_file():
            if var == "SALFA_CA_BUNDLE":
                logger.warning("%s points to a file that does not exist: %s", var, path)
            continue
        resolved = str(path.resolve())
        if resolved not in bundles:
            bundles.append(resolved)
    return bundles


def _system_context() -> ssl.SSLContext | bool:
    """Context backed by the OS trust store (truststore), or ``True`` (httpx/certifi default)."""
    try:
        import truststore

        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except Exception as exc:  # noqa: BLE001 - optional optimisation; fall back to certifi
        logger.debug("truststore unavailable, using httpx/certifi defaults: %s", exc)
        return True


def _build_verify() -> ssl.SSLContext | bool:
    if (os.environ.get("SALFA_INSECURE_TLS") or "").strip().lower() in _TRUTHY:
        logger.warning("SALFA_INSECURE_TLS is set — TLS certificate verification is DISABLED for outbound requests")
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    bundles = _ca_bundles()
    if bundles:
        ctx = ssl.create_default_context()
        loaded = 0
        for bundle in bundles:
            try:
                ctx.load_verify_locations(cafile=bundle)
                loaded += 1
            except (OSError, ssl.SSLError) as exc:
                logger.warning("could not load CA bundle %s: %s", bundle, exc)
        if loaded:
            return ctx
    return _system_context()


def httpx_verify() -> ssl.SSLContext | bool:
    """The ``verify=`` argument for every ``httpx`` client (cached per environment config)."""
    global _cached_key, _cached_verify
    key = _env_key()
    with _cache_lock:
        if _cached_verify is not None and _cached_key == key:
            return _cached_verify
        verify = _build_verify()
        _cached_key = key
        _cached_verify = verify
        return verify


def reset_cache() -> None:
    """Forget the cached context (tests / after changing the environment in-process)."""
    global _cached_key, _cached_verify
    with _cache_lock:
        _cached_key = None
        _cached_verify = None


def ssl_hint(exc: BaseException) -> str:
    """Actionable suffix for certificate-verification failures; empty string otherwise."""
    seen: set[int] = set()
    parts: list[str] = []
    cert_error = False
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        parts.append(str(cur))
        if isinstance(cur, ssl.SSLCertVerificationError):
            cert_error = True
        cur = cur.__cause__ or cur.__context__
    text = " ".join(parts).lower()
    if not cert_error and not any(
        needle in text
        for needle in (
            "certificate_verify_failed",
            "certificate verify failed",
            "unable to get local issuer certificate",
            "self-signed certificate",
            "self signed certificate",
        )
    ):
        return ""
    return (
        " TLS certificate verification failed. If this computer uses a corporate proxy or TLS"
        " inspection, add the proxy's root CA to the system trust store (Windows: Trusted Root"
        " Certification Authorities) or set SALFA_CA_BUNDLE to the CA's .pem file, then restart Salfa."
    )


def with_ssl_hint(message: str, exc: BaseException) -> str:
    return message + ssl_hint(exc)
