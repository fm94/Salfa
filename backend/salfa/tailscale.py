"""Trusted HTTPS for Salfa on a Tailscale tailnet, without any per-device TLS setup.

When Salfa listens on a non-loopback address and the machine is on a tailnet with MagicDNS and
HTTPS Certificates enabled, Salfa configures ``tailscale serve`` to publish itself at the
machine's trusted ``https://<host>.<tailnet>.ts.net`` address. Tailscale terminates TLS with a
publicly trusted Let's Encrypt certificate and renews it automatically; phones and Macs need
no certificate installation and browser microphone capture works on the trusted origin.

Plain HTTP stays the default listener (localhost, LAN, tailnet IP) so the desktop app and local
agents keep working exactly as before. If HTTPS Certificates are not enabled for the tailnet
``tailscale serve`` prints a one-time admin enable link; Salfa surfaces it in the banner and
``/api/health`` and a background watcher configures Serve as soon as it is enabled.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ADMIN_DNS_URL = "https://login.tailscale.com/admin/dns"
_ENABLE_LINK_RE = re.compile(r"https://login\.tailscale\.com/[^\s\"'<>]+")
_URL_RE = re.compile(r"https://[^\s\"'<>]+")
CANDIDATE_PORTS = (443, 8443, 9443)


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


def _tailscale_binary() -> str | None:
    env = os.environ.get("SALFA_TAILSCALE_BIN", "").strip()
    if env and Path(env).is_file():
        return env
    found = shutil.which("tailscale") or shutil.which("tailscale.exe")
    if found:
        return found
    candidates: list[Path] = []
    if sys.platform == "darwin":
        candidates.append(Path("/Applications/Tailscale.app/Contents/MacOS/Tailscale"))
    elif sys.platform.startswith("win"):
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
            if base:
                candidates.append(Path(base) / "Tailscale" / "tailscale.exe")
    else:
        candidates += [Path("/usr/bin/tailscale"), Path("/usr/local/bin/tailscale"), Path("/snap/bin/tailscale")]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def _run(binary: str, args: list[str], timeout: float = 6.0):
    try:
        return subprocess.run(
            [binary, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return None


@dataclass(frozen=True)
class TailscaleInfo:
    installed: bool = False
    running: bool = False
    fqdn: str = ""
    node_id: str = ""
    magic_dns: bool = False
    cert_domains: tuple[str, ...] = ()
    error: str = ""

    @property
    def https_enabled(self) -> bool:
        if not self.fqdn or not self.cert_domains:
            return False
        fqdn = self.fqdn.lower()
        return any(fqdn == d or fqdn.endswith("." + d) for d in self.cert_domains)

    @property
    def enable_url(self) -> str:
        if self.node_id:
            return f"https://login.tailscale.com/f/serve?node={self.node_id}"
        return ADMIN_DNS_URL


@dataclass
class ServeResult:
    configured: bool = False
    url: str = ""
    enable_url: str = ""
    fqdn: str = ""
    message: str = ""


def probe(binary: str | None = None) -> TailscaleInfo:
    bin_path = binary or _tailscale_binary()
    if not bin_path:
        return TailscaleInfo()
    res = _run(bin_path, ["status", "--json"], timeout=5.0)
    if res is None:
        return TailscaleInfo(installed=True, error="tailscale status timed out")
    if res.returncode != 0:
        return TailscaleInfo(installed=True, error=(res.stderr or res.stdout or "tailscale status failed").strip()[:200])
    try:
        data = json.loads(res.stdout or "{}")
    except json.JSONDecodeError:
        return TailscaleInfo(installed=True, error="invalid JSON from tailscale status")
    self_info = data.get("Self") or {}
    tailnet = data.get("CurrentTailnet") or {}
    fqdn = str(self_info.get("DNSName") or "").strip().rstrip(".").lower()
    cert_domains = tuple(str(d).strip().rstrip(".").lower() for d in (data.get("CertDomains") or []) if str(d).strip())
    return TailscaleInfo(
        installed=True,
        running=data.get("BackendState") == "Running",
        fqdn=fqdn,
        node_id=str(self_info.get("ID") or ""),
        magic_dns=bool(tailnet.get("MagicDNSEnabled")),
        cert_domains=cert_domains,
    )


def _url_for(fqdn: str, port: int) -> str:
    return f"https://{fqdn}/" if port == 443 else f"https://{fqdn}:{port}/"


def _contains_proxy(value, target: str) -> bool:
    want = target.rstrip("/").lower()
    if isinstance(value, dict):
        return any(_contains_proxy(v, target) for v in value.values())
    if isinstance(value, list):
        return any(_contains_proxy(v, target) for v in value)
    if isinstance(value, str):
        return value.rstrip("/").lower() == want
    return False


def _read_serve_config(binary: str) -> dict:
    res = _run(binary, ["serve", "status", "--json"], timeout=4.0)
    if res is None or res.returncode != 0:
        return {}
    try:
        data = json.loads(res.stdout or "{}")
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _parse_hostport(key: str) -> tuple[str, int] | None:
    host, sep, port_text = str(key).rpartition(":")
    if not sep or not host:
        return None
    try:
        port = int(port_text)
    except ValueError:
        return None
    return host.lower().rstrip("."), port


def _existing_serve(data: dict, fqdn: str, target: str) -> tuple[int | None, set[int]]:
    """Return (port already proxying our target, ports occupied on this fqdn)."""
    ours: int | None = None
    occupied: set[int] = set()
    web = data.get("Web")
    if isinstance(web, dict):
        for key, val in web.items():
            parsed = _parse_hostport(str(key))
            if not parsed:
                continue
            host, port = parsed
            if host != fqdn:
                continue
            if ours is None and _contains_proxy(val, target):
                ours = port
            else:
                occupied.add(port)
    tcp = data.get("TCP")
    if isinstance(tcp, dict):
        for key in tcp:
            text = str(key)
            if ":" in text:
                try:
                    occupied.add(int(text.rsplit(":", 1)[1]))
                except ValueError:
                    pass
    if ours is not None:
        occupied.discard(ours)
    return ours, occupied


def ensure_serve(port: int, binary: str | None = None) -> ServeResult:
    """Ensure Tailscale Serve proxies a trusted HTTPS tailnet URL to 127.0.0.1:<port>."""
    bin_path = binary or _tailscale_binary()
    if not bin_path:
        return ServeResult()
    info = probe(bin_path)
    if not info.installed or not info.running:
        return ServeResult(message=info.error)
    if not info.fqdn:
        return ServeResult(enable_url=info.enable_url, message="Tailscale MagicDNS is off for this tailnet")
    if not info.https_enabled:
        return ServeResult(
            enable_url=info.enable_url, fqdn=info.fqdn,
            message="Tailscale HTTPS Certificates are off for this tailnet",
        )
    target = f"http://127.0.0.1:{int(port)}"
    config = _read_serve_config(bin_path)
    ours, occupied = _existing_serve(config, info.fqdn, target)
    if ours is not None:
        return ServeResult(configured=True, url=_url_for(info.fqdn, ours), fqdn=info.fqdn, message="already served by Tailscale")
    candidates = [p for p in CANDIDATE_PORTS if p not in occupied]
    if not candidates:
        return ServeResult(fqdn=info.fqdn, message="no free Tailscale Serve HTTPS port (443/8443/9443 are in use)")
    for https_port in candidates:
        res = _run(bin_path, ["serve", "--bg", "--yes", f"--https={https_port}", target], timeout=8.0)
        if res is None:
            return ServeResult(fqdn=info.fqdn, message="tailscale serve timed out")
        output = f"{res.stdout or ''}\n{res.stderr or ''}".strip()
        enable_match = _ENABLE_LINK_RE.search(output)
        if enable_match:
            return ServeResult(enable_url=enable_match.group(0), fqdn=info.fqdn, message=output.splitlines()[0][:200])
        if res.returncode != 0:
            low = output.lower()
            if "not enabled" in low or "not configured" in low:
                return ServeResult(enable_url=info.enable_url, fqdn=info.fqdn, message="Tailscale Serve is off for this tailnet")
            # Port might have been taken between status and serve; try the next candidate.
            if "in use" in low or "already" in low or "conflict" in low:
                continue
            return ServeResult(fqdn=info.fqdn, message=(output or "tailscale serve failed")[:200])
        url = _url_for(info.fqdn, https_port)
        url_match = _URL_RE.search(output)
        if url_match and "login.tailscale.com" not in url_match.group(0):
            candidate_url = url_match.group(0).rstrip(".,)")
            if info.fqdn in candidate_url.lower():
                url = candidate_url
        return ServeResult(configured=True, url=url, fqdn=info.fqdn, message="published via Tailscale Serve")
    return ServeResult(fqdn=info.fqdn, message="could not publish on any Tailscale Serve HTTPS port")
