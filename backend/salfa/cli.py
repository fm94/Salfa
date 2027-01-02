"""`salfa` command line: serve, doctor, and the agent-facing bridge (tool / skill / learn)."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import sys
import time
import webbrowser
from pathlib import Path

from . import __version__
from .paths import get_salfa_home

BANNER = "\n".join([
    "",
    "  ┌─────────────────────────────────────────────┐",
    "  │   Salfa — cache-first agent framework       │",
    "  └─────────────────────────────────────────────┘",
    "",
])


def ensure_cli_shim(paths) -> None:
    """Put a `salfa` launcher in <SALFA_HOME>/bin so agent shells can call the CLI."""
    try:
        paths.bin_dir.mkdir(parents=True, exist_ok=True)
        sh = paths.bin_dir / "salfa"
        cmd = paths.bin_dir / "salfa.cmd"
        if getattr(sys, "frozen", False):
            # standalone (PyInstaller) binary: the shim runs this executable itself — there is
            # no Python interpreter to run `-m salfa` with
            exe = str(Path(sys.executable).resolve())
            sh.write_text(f'#!/bin/sh\nexec "{exe}" "$@"\n', encoding="utf-8")
            cmd.write_text(f'@"{exe}" %*\r\n', encoding="utf-8", newline="")
        else:
            py = sys.executable
            sh.write_text(f'#!/bin/sh\nexec "{py}" -m salfa "$@"\n', encoding="utf-8")
            cmd.write_text(f'@"{py}" -m salfa %*\r\n', encoding="utf-8", newline="")
        try:
            os.chmod(sh, 0o755)
        except OSError:
            pass
    except OSError:
        pass


# ---------------------------------------------------------------------------
# HTTP bridge (runs inside agent shells; talks to the Salfa server)
# ---------------------------------------------------------------------------

def _bridge_env() -> tuple[str, str, str]:
    base = (os.environ.get("SALFA_SERVER_URL") or "").rstrip("/")
    token = os.environ.get("SALFA_TOKEN") or ""
    task_id = os.environ.get("SALFA_TASK_ID") or ""
    if not base or not token:
        print("salfa: this command needs a running Salfa server (SALFA_SERVER_URL / SALFA_TOKEN are not set).", file=sys.stderr)
        raise SystemExit(2)
    return base, token, task_id


def _bridge_request(method: str, path: str, body: dict | None = None, *, timeout: float = 1800.0) -> dict:
    import httpx

    from .tls import httpx_verify

    base, token, _ = _bridge_env()
    try:
        verify = httpx_verify()
        if base.startswith("https://"):
            from urllib.parse import urlsplit

            from .local_tls import is_loopback_bind, local_server_verify

            home = Path(os.environ.get("SALFA_HOME") or get_salfa_home())
            if is_loopback_bind(urlsplit(base).hostname or ""):
                local_verify = local_server_verify(home)
                if local_verify is not None:
                    verify = local_verify
        resp = httpx.request(method, base + path, headers={"x-salfa-token": token}, json=body, timeout=timeout, verify=verify)
    except httpx.HTTPError as exc:
        print(f"salfa: could not reach the Salfa server at {base}: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    try:
        data = resp.json()
    except ValueError:
        data = {"error": resp.text[:500]}
    if resp.status_code >= 400:
        detail = data.get("detail") if isinstance(data, dict) else str(data)
        print(f"salfa: {detail or resp.status_code}", file=sys.stderr)
        raise SystemExit(1)
    return data


def cmd_tool(args: argparse.Namespace) -> int:
    base, token, task_id = _bridge_env()
    if args.tool_cmd == "list":
        data = _bridge_request("GET", f"/api/tools/catalog?task_id={task_id}")
        tools = data.get("tools") or []
        if not tools:
            print("(no tools available)")
            return 0
        for t in tools:
            flags = []
            if t.get("source") != "builtin":
                flags.append("read-only" if t.get("read_only") else "needs approval")
            suffix = f" [{' · '.join(flags)}]" if flags else ""
            print(f"{t['name']}{suffix}\n    {t.get('description', '').strip()}")
        return 0
    if args.tool_cmd == "schema":
        data = _bridge_request("GET", f"/api/tools/catalog?task_id={task_id}")
        for t in data.get("tools") or []:
            if t["name"] == args.name:
                print(json.dumps(t.get("input_schema") or {}, indent=2, ensure_ascii=False))
                return 0
        print(f"salfa: unknown tool: {args.name}", file=sys.stderr)
        return 1
    if args.tool_cmd == "call":
        raw = args.json or "{}"
        if raw == "-":
            raw = sys.stdin.read()
        try:
            call_args = json.loads(raw) if raw.strip() else {}
        except ValueError as exc:
            print(f"salfa: arguments must be a JSON object: {exc}", file=sys.stderr)
            return 2
        if not isinstance(call_args, dict):
            print("salfa: arguments must be a JSON object", file=sys.stderr)
            return 2
        data = _bridge_request("POST", "/api/tools/call", {"task_id": task_id, "tool": args.name, "args": call_args})
        print(data.get("content") or "")
        return 0 if data.get("ok") else 1
    return 2


def cmd_learn(args: argparse.Namespace) -> int:
    base, token, task_id = _bridge_env()
    if not task_id:
        print("salfa: `salfa learn` needs SALFA_TASK_ID (run it inside a task shell).", file=sys.stderr)
        return 2
    data = _bridge_request("POST", f"/api/tasks/{task_id}/learn", {})
    print(json.dumps(data, indent=2, ensure_ascii=False))
    return 0


# ---------------------------------------------------------------------------
# local skill commands (read/write <SALFA_HOME>/skills directly)
# ---------------------------------------------------------------------------

def _skill_store():
    from .config import SettingsManager
    from .paths import Paths
    from .skills.store import SkillStore

    paths = Paths.from_env().ensure()
    sm = SettingsManager(paths)
    try:
        sm.load()
    except Exception:  # noqa: BLE001
        pass
    store = SkillStore(paths.skills_dir)
    return store, sm


def _read_text_arg(value: str | None) -> str:
    if value is None:
        return ""
    if value == "-":
        return sys.stdin.read()
    if value.startswith("@"):
        return Path(value[1:]).expanduser().read_text(encoding="utf-8")
    return value


def cmd_skill(args: argparse.Namespace) -> int:
    store, sm = _skill_store()
    disabled = sm.settings.skills.disabled
    sub = args.skill_cmd
    try:
        if sub == "list":
            skills = store.list(disabled)
            if not skills:
                print("(no skills installed)")
                return 0
            for s in skills:
                state = "" if s.enabled else " (disabled)"
                print(f"{s.name}  [{s.origin}{state}]  {s.description}")
            return 0
        if sub == "view":
            data = store.view(args.name, args.file, disabled=disabled)
            print(data.get("content") or "")
            return 0
        if sub == "create":
            description = args.description or ""
            body = _read_text_arg(args.body_file) if args.body_file else (args.body or "")
            if not description and body:
                # first non-heading line as description fallback
                for line in body.splitlines():
                    line = line.strip().lstrip("#").strip()
                    if line:
                        description = line[:140]
                        break
            sk = store.create(args.name, description, body, category=args.category, origin="user")
            print(f"Created skill '{sk.name}' at {sk.path}")
            return 0
        if sub == "patch":
            old = _read_text_arg(args.old_file) if args.old_file else (args.old or "")
            new = _read_text_arg(args.new_file) if args.new_file else (args.new or "")
            if not old or not new:
                print("salfa: patch needs --old/--new or --old-file/--new-file (use '-' to read stdin)", file=sys.stderr)
                return 2
            store.patch(args.name, old, new)
            print(f"Patched skill '{args.name}'")
            return 0
        if sub == "delete":
            store.delete(args.name)
            print(f"Deleted skill '{args.name}'")
            return 0
        if sub == "install":
            if args.git:
                installed = store.install("git", args.git)
            elif args.zip:
                installed = store.install("zip", args.zip)
            elif args.path:
                installed = store.install("path", args.path)
            else:
                print("salfa: give --git URL, --zip FILE or --path DIR", file=sys.stderr)
                return 2
            print("Installed: " + (", ".join(installed) if installed else "(none)"))
            return 0
    except Exception as exc:  # noqa: BLE001
        print(f"salfa: {exc}", file=sys.stderr)
        return 1
    return 2


# ---------------------------------------------------------------------------
# serve / doctor / version
# ---------------------------------------------------------------------------

def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .cli_boot import build_runtime
    from .local_tls import LocalTLS, ensure_local_tls, is_loopback_bind, local_server_verify, reachable_ips, resolve_tls_mode
    from .server.app import create_app

    rt, token = build_runtime(home=args.home, server_url=None, port_override=(args.host, args.port))
    ensure_cli_shim(rt.paths)
    host = args.host or rt.settings.server.host
    port = args.port or rt.settings.server.port
    try:
        tls_enabled = resolve_tls_mode(
            bool(rt.settings.server.https), str(host),
            force_https=bool(getattr(args, "https", False)),
            force_http=bool(getattr(args, "http", False)),
        )
    except ValueError as exc:
        print(f"salfa: {exc}", file=sys.stderr)
        return 2
    tls: LocalTLS | None = None
    if tls_enabled:
        try:
            tls = ensure_local_tls(rt.paths.home, [str(host)])
        except Exception as exc:  # noqa: BLE001 - certificate generation failed; refuse to start half-configured
            print(f"salfa: could not prepare the local HTTPS certificate: {exc}", file=sys.stderr)
            return 1
    scheme = "https" if tls else "http"
    rt.server_url = f"{scheme}://127.0.0.1:{port}"
    rt.tls_enabled = tls is not None
    rt.serve_host_port = (host, port)  # remembered for self-update restarts
    app = create_app(rt)
    local_url = f"{scheme}://127.0.0.1:{port}/"
    print(BANNER)
    print(f"  Salfa {__version__} — backend {rt.paths.home}")
    print(f"  Open:  {local_url}")
    if os.environ.get("SALFA_DESKTOP") or os.environ.get("SALFA_HIDE_TOKEN"):
        # The desktop shell redirects stdout/stderr into its log file; never write the token there.
        print(f"  Token: (hidden — stored in {rt.paths.token_file})")
    else:
        print(f"  Token: {token}")
    if tls is not None:
        # Local trust helper for curl / scripts: the CA cert path is printed; retry once with
        # `curl --cacert <cafile> https://127.0.0.1:<port>/api/health` if needed.
        _ = local_server_verify(rt.paths.home)
        print(f"  HTTPS: enabled — local CA: {tls.cafile}")
        if is_loopback_bind(host):
            urls = [local_url]
        elif host in ("0.0.0.0", "::", "*"):
            urls = [f"https://{ip}:{port}/" for ip in reachable_ips(tls)] or [local_url]
        else:
            urls = [f"https://{host}:{port}/"] + [f"https://{ip}:{port}/" for ip in reachable_ips(tls) if ip != host]
        for url in urls[:8]:
            print(f"  Open:  {url}")
        if host not in ("127.0.0.1", "localhost", "::1"):
            print(f"  Trust the CA once on phones/Macs: open {urls[0].rstrip('/')}/tls and download the certificate,")
            print("  or open /tls/ca.crt (first visit shows a certificate warning until the CA is trusted).")
    if host not in ("127.0.0.1", "localhost", "::1"):
        if tls is None:
            print(f"  Listening on {host}:{port} (remote clients sign in with the token above)")
            print("  Security: this is plain HTTP — use a trusted network/VPN or a TLS reverse proxy;")
            print("            anyone with the token can read files and run commands on this host.")
            print("  Dictation: browsers only allow microphones on HTTPS/localhost — serve HTTPS for phones/Mac")
            print("             (remove --http / set server.https: true) or use the desktop app.")
        else:
            print(f"  Listening on {host}:{port} over HTTPS (remote clients sign in with the token above)")
            print("  Security: anyone with the token and a trusted CA can read files and run commands on this host.")
    print()
    if not args.no_open and not os.environ.get("SALFA_NO_OPEN"):
        try:
            webbrowser.open(local_url)
        except Exception:  # noqa: BLE001
            pass
    # Standalone binaries use the stdlib asyncio loop: uvloop's compiled extension is the most
    # fragile piece of a frozen bundle across macOS/Windows (and plain asyncio is plenty fast
    # for a local single-user server).
    loop = "asyncio" if getattr(sys, "frozen", False) else "auto"
    uvicorn.run(
        app, host=host, port=int(port), log_level=args.log_level, access_log=False, loop=loop,
        ssl_certfile=str(tls.certfile) if tls else None,
        ssl_keyfile=str(tls.keyfile) if tls else None,
    )
    return 0


def cmd_web_worker(args: argparse.Namespace) -> int:
    """Internal: stdin/stdout JSON worker for ddgs web search (runs in a disposable subprocess)."""
    from .web_worker import main as worker_main

    return worker_main()


def cmd_doctor(args: argparse.Namespace) -> int:
    from .config import SettingsManager
    from .paths import Paths
    from .providers.registry import fetch_models  # noqa: F401

    paths = Paths.from_env().ensure()
    sm = SettingsManager(paths)
    print(f"Salfa {__version__}")
    print(f"home:      {paths.home}")
    if getattr(sys, "frozen", False):
        print(f"binary:    {sys.executable} (standalone, Python {sys.version.split()[0]})")
    else:
        print(f"python:    {sys.executable} ({sys.version.split()[0]})")
    print(f"platform:  {sys.platform}")
    print(f"git:       {shutil.which('git') or 'NOT FOUND'}")
    dist = None
    try:
        from .server.app import find_frontend_dist

        dist = find_frontend_dist()
    except Exception:  # noqa: BLE001
        pass
    print(f"frontend:  {dist or 'not built (cd frontend && npm install && npm run build)'}")
    try:
        sm.load()
        print(f"config:    {paths.config}")
        print(f"token:     {'set' if paths.token_file.exists() else 'will be created on first serve'}")
        if not sm.settings.providers:
            print("providers: none configured yet — add one in Settings → Providers")
        for pid, p in sm.settings.providers.items():
            key = sm.resolve_secret(p.api_key)
            print(f"provider:  {pid} ({p.type}) {p.base_url} — key {'set' if key else 'missing'} — {len(p.models)} model(s)")
    except Exception as exc:  # noqa: BLE001
        print(f"config error: {exc}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="salfa", description="Salfa — cache-first agent framework")
    parser.add_argument("--version", action="version", version=f"salfa {__version__}")
    sub = parser.add_subparsers(dest="cmd")

    p_serve = sub.add_parser("serve", help="start the backend + web UI")
    p_serve.add_argument("--host", default=None)
    p_serve.add_argument("--port", type=int, default=None)
    p_serve.add_argument("--home", default=None, help="override SALFA_HOME")
    p_serve.add_argument("--no-open", action="store_true")
    p_serve.add_argument("--https", action="store_true", help="force HTTPS (local CA certificate) even on loopback")
    p_serve.add_argument("--http", action="store_true", help="force plain HTTP even for non-loopback hosts (e.g. behind a TLS reverse proxy)")
    p_serve.add_argument("--log-level", default="warning")
    p_serve.set_defaults(func=cmd_serve)

    sub.add_parser("version", help="print the version").set_defaults(func=lambda a: (print(__version__), 0)[1])
    p_doc = sub.add_parser("doctor", help="check the local installation")
    p_doc.set_defaults(func=cmd_doctor)

    p_tool = sub.add_parser("tool", help="extra tools (MCP + custom) via the running server")
    tsub = p_tool.add_subparsers(dest="tool_cmd", required=True)
    tsub.add_parser("list", help="list available extra tools")
    t_schema = tsub.add_parser("schema", help="print a tool's JSON Schema")
    t_schema.add_argument("name")
    t_call = tsub.add_parser("call", help="call a tool with JSON arguments")
    t_call.add_argument("name")
    t_call.add_argument("json", nargs="?", default="{}", help="JSON object, or '-' to read stdin")
    p_tool.set_defaults(func=cmd_tool)

    p_skill = sub.add_parser("skill", help="manage skills in SALFA_HOME/skills")
    ssub = p_skill.add_subparsers(dest="skill_cmd", required=True)
    ssub.add_parser("list")
    s_view = ssub.add_parser("view")
    s_view.add_argument("name")
    s_view.add_argument("--file", default=None)
    s_create = ssub.add_parser("create")
    s_create.add_argument("--name", required=True)
    s_create.add_argument("--description", default="")
    s_create.add_argument("--body", default="")
    s_create.add_argument("--body-file", default=None, help="path, '-' for stdin, or @path")
    s_create.add_argument("--category", default=None)
    s_patch = ssub.add_parser("patch")
    s_patch.add_argument("name")
    s_patch.add_argument("--old", default=None)
    s_patch.add_argument("--new", default=None)
    s_patch.add_argument("--old-file", default=None)
    s_patch.add_argument("--new-file", default=None)
    s_del = ssub.add_parser("delete")
    s_del.add_argument("name")
    s_install = ssub.add_parser("install")
    s_install.add_argument("--git", default=None)
    s_install.add_argument("--zip", default=None)
    s_install.add_argument("--path", default=None)
    p_skill.set_defaults(func=cmd_skill)

    p_learn = sub.add_parser("learn", help="ask the server to run a reflection over this task now")
    p_learn.set_defaults(func=cmd_learn)
    return parser


def reconfigure_stdio(streams=None) -> None:
    """Force UTF-8 on stdout/stderr (Windows consoles and redirected logs default to cp1252).

    The startup banner and other CLI output contain box-drawing/em dash characters; without
    this, `salfa serve` crashes with UnicodeEncodeError when output is redirected to a file.
    """
    for stream in (streams or (sys.stdout, sys.stderr)):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001 - StringIO / closed streams have no reconfigure
            pass


def _wait_for_port_release(host: str, port: int, timeout: float = 25.0) -> None:
    """Wait until the old server stops listening on ``host:port`` (bounded).

    A fixed delay is not enough under the desktop shell: active tasks can take a moment to
    stop, and a Windows socket can linger. The replacement waits for the port to refuse
    connections before uvicorn tries to bind, so the fresh process never dies with
    EADDRINUSE right after an update.
    """
    probe = "127.0.0.1" if (not host or host in ("0.0.0.0", "*")) else ("::1" if host == "::" else host)
    deadline = time.monotonic() + max(0.0, min(float(timeout), 60.0))
    while True:
        try:
            with socket.create_connection((probe, int(port)), timeout=0.25):
                pass
        except OSError:
            return  # nothing is listening — safe to bind
        if time.monotonic() >= deadline:
            return
        time.sleep(0.25)


def _apply_restart_delay() -> None:
    """Honour ``SALFA_RESTART_*`` env vars set by the self-updater on the fresh process.

    Waiting a moment lets the old server release its port before the new one binds — this
    also works for the frozen binary, which has no Python launcher process. The port wait
    polls until the previous process actually closed the socket (robust on slow shutdowns
    and Windows), then clears the env so child tools never inherit it.
    """
    raw = (os.environ.pop("SALFA_RESTART_DELAY", "") or "").strip()
    if raw:
        try:
            time.sleep(max(0.0, min(float(raw), 30.0)))
        except ValueError:
            pass
    host = (os.environ.pop("SALFA_RESTART_WAIT_HOST", "") or "").strip()
    port_raw = (os.environ.pop("SALFA_RESTART_WAIT_PORT", "") or "").strip()
    if host and port_raw.isdigit():
        _wait_for_port_release(host, int(port_raw))


def main(argv: list[str] | None = None) -> int:
    reconfigure_stdio()
    _apply_restart_delay()
    args_list = list(sys.argv[1:] if argv is None else argv)
    # internal entry point for web.py's disposable ddgs worker (frozen binary re-enters itself
    # with this command instead of `-m salfa.web_worker`); kept out of the visible --help
    if args_list[:1] == ["web-worker"]:
        return cmd_web_worker(argparse.Namespace())
    parser = build_parser()
    args = parser.parse_args(args_list)
    if not getattr(args, "cmd", None):
        parser.print_help()
        return 0
    os.environ.setdefault("SALFA_HOME", str(get_salfa_home()))
    result = args.func(args)
    return int(result or 0)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
