"""Local HTTPS for Salfa: a private CA plus a server certificate covering this machine's
hostname and IP addresses.

Browsers only allow microphones (``getUserMedia``) on secure origins. When Salfa listens on a
non-loopback interface (``--host 0.0.0.0`` or a LAN IP) it serves HTTPS by default with a
local certificate so Macs and phones can connect directly by IP — no external service or
account needed. Clients install/trust the public CA once (downloadable
from ``/tls/ca.crt``); the CA key never leaves ``<Salfa home>/tls`` (0600).
"""

from __future__ import annotations

import datetime as _dt
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

CA_VALID_DAYS = 3650
# Apple's TLS server requirements: leaf <= 398 days, SAN required, RSA >= 2048 / ECDSA P-256.
LEAF_VALID_DAYS = 365
RENEW_MARGIN = _dt.timedelta(days=30)


@dataclass(frozen=True)
class LocalTLS:
    home: Path
    certfile: Path
    keyfile: Path
    cafile: Path
    dns_names: tuple[str, ...]
    ip_addresses: tuple[str, ...]


def is_loopback_bind(host: str) -> bool:
    name = (host or "").strip().strip("[]").lower()
    if not name or name == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        return False
    if getattr(ip, "ipv4_mapped", None) is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback


def resolve_tls_mode(server_https: bool, host: str, *, force_https: bool = False, force_http: bool = False) -> bool:
    """Decide whether the server listens with TLS.

    ``server.https`` (default true) enables HTTPS for any non-loopback bind; loopback binds
    stay HTTP so the desktop app and local CLI keep working. ``--https`` / ``--http`` force
    the choice explicitly.
    """
    if force_https and force_http:
        raise ValueError("--https and --http are mutually exclusive")
    if force_http:
        return False
    if force_https:
        return True
    return bool(server_https) and not is_loopback_bind(host)


def tls_dir(home: Path) -> Path:
    return Path(home) / "tls"


def ca_cert_path(home: Path) -> Path:
    return tls_dir(home) / "ca.crt"


def local_server_verify(home: Path):
    """SSLContext trusting this Salfa home's local CA (for local CLI/API calls over HTTPS)."""
    import ssl

    cafile = ca_cert_path(home)
    if not cafile.is_file():
        return None
    try:
        return ssl.create_default_context(cafile=str(cafile))
    except (OSError, ValueError):
        return None


def _utcnow() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def _not_after(cert: x509.Certificate) -> _dt.datetime:
    value = getattr(cert, "not_valid_after_utc", None)
    if value is not None:
        return value
    return cert.not_valid_after.replace(tzinfo=_dt.timezone.utc)  # pragma: no cover - older cryptography


def _cert_time_ok(cert: x509.Certificate, margin: _dt.timedelta) -> bool:
    now = _utcnow()
    return cert.not_valid_before_utc <= now and _not_after(cert) - now > margin


def _load_cert(path: Path) -> x509.Certificate | None:
    try:
        return x509.load_pem_x509_certificate(path.read_bytes())
    except (OSError, ValueError):
        return None


def _load_key(path: Path):
    try:
        return serialization.load_pem_private_key(path.read_bytes(), password=None)
    except (OSError, ValueError, TypeError):
        return None


def _write_atomic(path: Path, data: bytes, mode: int) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    try:
        os.chmod(tmp, mode)
    except OSError:
        pass
    tmp.replace(path)


def _write_cert(path: Path, cert: x509.Certificate, mode: int = 0o644) -> None:
    _write_atomic(path, cert.public_bytes(serialization.Encoding.PEM), mode)


def _write_key(path: Path, key, mode: int = 0o600) -> None:
    data = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    _write_atomic(path, data, mode)


def _ip_from_text(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    raw = (text or "").strip().strip("[]").split("%", 1)[0]
    if not raw:
        return None
    try:
        return ipaddress.ip_address(raw)
    except ValueError:
        return None


def discover_names(extra_hosts: list[str] | tuple[str, ...] = ()) -> tuple[set[str], set[ipaddress.IPv4Address | ipaddress.IPv6Address]]:
    """Hostnames and IP addresses this machine is reachable at (certificate SAN entries)."""
    dns: set[str] = {"localhost"}
    ips: set[ipaddress.IPv4Address | ipaddress.IPv6Address] = {
        ipaddress.ip_address("127.0.0.1"),
        ipaddress.ip_address("::1"),
    }
    hostname = (socket.gethostname() or "localhost").strip().rstrip(".")
    if hostname:
        dns.add(hostname.lower())
        bare = hostname.split(".", 1)[0].lower()
        if bare:
            dns.add(bare)
            if "." not in hostname:
                dns.add(f"{bare}.local")

    def add_host(text: str) -> None:
        raw = (text or "").strip().strip("[]")
        if not raw or raw in ("0.0.0.0", "::", "*"):
            return
        ip = _ip_from_text(raw)
        if ip is not None:
            ips.add(ip)
        elif re.fullmatch(r"[A-Za-z0-9._-]+", raw):
            dns.add(raw.lower())

    for extra in extra_hosts:
        add_host(str(extra))

    # Resolve the hostname (returns interface addresses on macOS/Linux/Windows in most setups).
    try:
        for info in socket.getaddrinfo(hostname, None, socket.AF_UNSPEC, socket.SOCK_STREAM):
            addr = info[4][0]
            ip = _ip_from_text(addr)
            if ip is not None:
                ips.add(ip)
    except OSError:
        pass
    try:
        _, _, addrs = socket.gethostbyname_ex(hostname)
        for addr in addrs:
            ip = _ip_from_text(addr)
            if ip is not None:
                ips.add(ip)
    except OSError:
        pass

    # Default-route source address (UDP connect sends no packets).
    for target in ("8.8.8.8", "1.1.1.1"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((target, 80))
                ip = _ip_from_text(s.getsockname()[0])
                if ip is not None:
                    ips.add(ip)
            break
        except OSError:
            continue

    # Interface lists (needed on Linux where the hostname may only resolve to 127.0.1.1).
    if sys.platform.startswith("linux"):
        if shutil.which("hostname"):
            try:
                out = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=2).stdout
                for token in out.split():
                    ip = _ip_from_text(token)
                    if ip is not None:
                        ips.add(ip)
            except (OSError, subprocess.SubprocessError):
                pass
        if shutil.which("ip"):
            try:
                out = subprocess.run(["ip", "-o", "addr", "show"], capture_output=True, text=True, timeout=2).stdout
                for token in re.findall(r"\binet6?\s+([0-9a-fA-F:.]+)/\d+", out):
                    ip = _ip_from_text(token)
                    if ip is not None:
                        ips.add(ip)
            except (OSError, subprocess.SubprocessError):
                pass
    elif sys.platform == "darwin" and shutil.which("ifconfig"):
        try:
            out = subprocess.run(["ifconfig"], capture_output=True, text=True, timeout=2).stdout
            for token in re.findall(r"\binet6?\s+(?:addr:)?([0-9a-fA-F:.]+)", out):
                ip = _ip_from_text(token)
                if ip is not None:
                    ips.add(ip)
        except (OSError, subprocess.SubprocessError):
            pass
    elif sys.platform.startswith("win") and shutil.which("ipconfig"):
        try:
            out = subprocess.run(["ipconfig"], capture_output=True, text=True, timeout=3).stdout
            for token in re.findall(r"(?:IPv4 Address|IPv6 Address)[^\n:]*:\s*([0-9a-fA-F:.]+)", out):
                ip = _ip_from_text(token)
                if ip is not None:
                    ips.add(ip)
        except (OSError, subprocess.SubprocessError):
            pass

    return dns, ips


def _new_ca(hostname: str):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Salfa"),
        x509.NameAttribute(NameOID.COMMON_NAME, f"Salfa Local CA ({hostname})"),
    ])
    now = _utcnow()
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - _dt.timedelta(minutes=5))
        .not_valid_after(now + _dt.timedelta(days=CA_VALID_DAYS))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, content_commitment=False, key_encipherment=False,
                data_encipherment=False, key_agreement=False, key_cert_sign=True, crl_sign=True,
                encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    return key, cert


def _new_leaf(ca_key, ca_cert: x509.Certificate, hostname: str, dns: set[str], ips: set):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Salfa"),
        x509.NameAttribute(NameOID.COMMON_NAME, hostname),
    ])
    san = x509.SubjectAlternativeName(
        [x509.DNSName(name) for name in sorted(dns)] + [x509.IPAddress(ip) for ip in sorted(ips, key=str)]
    )
    now = _utcnow()
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - _dt.timedelta(minutes=5))
        .not_valid_after(now + _dt.timedelta(days=LEAF_VALID_DAYS))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, content_commitment=False, key_encipherment=True,
                data_encipherment=False, key_agreement=False, key_cert_sign=False, crl_sign=False,
                encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
        .add_extension(san, critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    return key, cert


def _leaf_matches(leaf: x509.Certificate, ca_cert: x509.Certificate, dns: set[str], ips: set) -> bool:
    if not _cert_time_ok(leaf, RENEW_MARGIN):
        return False
    try:
        leaf.verify_directly_issued_by(ca_cert)
    except Exception:  # noqa: BLE001 - wrong issuer/signature/key type
        return False
    try:
        san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return False
    cert_dns = {name.lower() for name in san.get_values_for_type(x509.DNSName)}
    cert_ips = set(san.get_values_for_type(x509.IPAddress))
    return cert_dns == dns and cert_ips == ips


def _leaf_meta_path(home: Path) -> Path:
    return tls_dir(home) / "leaf.json"


def _write_leaf_meta(home: Path, dns: set[str], ips: set) -> None:
    data = json.dumps({
        "dns": sorted(dns),
        "ips": sorted(str(ip) for ip in ips),
        "updated_at": _utcnow().isoformat(),
    }, indent=2).encode("utf-8")
    _write_atomic(_leaf_meta_path(home), data, 0o644)


def ensure_local_tls(home: Path, extra_hosts: list[str] | tuple[str, ...] = ()) -> LocalTLS:
    """Create or refresh the local CA and server certificate; returns their paths."""
    home = Path(home)
    tdir = tls_dir(home)
    tdir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(tdir, 0o700)
    except OSError:
        pass
    ca_key_path = tdir / "ca.key"
    ca_crt_path = tdir / "ca.crt"
    srv_key_path = tdir / "server.key"
    srv_crt_path = tdir / "server.crt"

    hostname = (socket.gethostname() or "localhost").strip().rstrip(".") or "localhost"
    dns, ips = discover_names(extra_hosts)

    ca_key = _load_key(ca_key_path)
    ca_cert = _load_cert(ca_crt_path)
    if ca_key is None or ca_cert is None or not _cert_time_ok(ca_cert, RENEW_MARGIN):
        ca_key, ca_cert = _new_ca(hostname)
        _write_key(ca_key_path, ca_key, 0o600)
        _write_cert(ca_crt_path, ca_cert, 0o644)

    leaf_key = _load_key(srv_key_path)
    leaf_cert = _load_cert(srv_crt_path)
    if leaf_key is None or leaf_cert is None or not _leaf_matches(leaf_cert, ca_cert, dns, ips):
        leaf_key, leaf_cert = _new_leaf(ca_key, ca_cert, hostname, dns, ips)
        _write_key(srv_key_path, leaf_key, 0o600)
        _write_cert(srv_crt_path, leaf_cert, 0o644)
        _write_leaf_meta(home, dns, ips)

    return LocalTLS(
        home=home,
        certfile=srv_crt_path,
        keyfile=srv_key_path,
        cafile=ca_crt_path,
        dns_names=tuple(sorted(dns)),
        ip_addresses=tuple(sorted((str(ip) for ip in ips), key=str)),
    )


def reachable_ips(tls: LocalTLS) -> list[str]:
    """Non-loopback IPv4 addresses first (for CLI banners and docs)."""
    v4: list[str] = []
    v6: list[str] = []
    for raw in tls.ip_addresses:
        ip = _ip_from_text(raw)
        if ip is None or ip.is_loopback or ip.is_link_local:
            continue
        if isinstance(ip, ipaddress.IPv4Address):
            v4.append(raw)
        else:
            v6.append(raw)
    return v4 + v6
