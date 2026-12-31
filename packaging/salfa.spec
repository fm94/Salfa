# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the standalone Salfa binary (one self-contained executable).

Build from the repository root, after the built web UI has been copied into the package
(``backend/salfa/web_dist`` — done by ``scripts/build-release.sh`` and the release workflow):

    python -m PyInstaller packaging/salfa.spec --noconfirm --distpath dist-bin --workpath build/pyinstaller
"""

from pathlib import Path
import sys

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).parent  # noqa: F821 - SPECPATH is injected by PyInstaller
BACKEND = ROOT / "backend"
PKG = BACKEND / "salfa"

if not (PKG / "web_dist" / "index.html").is_file():
    raise SystemExit(
        "backend/salfa/web_dist/index.html is missing — build the frontend and copy frontend/dist "
        "to backend/salfa/web_dist first (see scripts/build-release.sh)."
    )

# salfa itself is collected completely by scanning the package tree: providers/skills/tools are
# imported lazily in places and a module can be missing from a checkout (e.g. a Windows-invalid
# file name), so do not rely on static analysis or collect_submodules alone. Scanning the
# filesystem is deterministic and has no import side effects.
# uvicorn/ddgs resolve submodules dynamically at runtime, and mcp.cli calls sys.exit() when
# imported without its optional extras, so those use the tolerant collector.
def _collect(pkg: str) -> list[str]:
    try:
        return collect_submodules(pkg)
    except BaseException as exc:  # noqa: BLE001
        print(f"salfa.spec: skipping collect_submodules({pkg!r}): {exc}")
        return []


def _salfa_modules() -> list[str]:
    mods: list[str] = []
    for path in sorted(PKG.rglob("*.py")):
        parts = list(path.relative_to(BACKEND).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        mods.append(".".join(parts))
    return mods


hiddenimports = (
    _salfa_modules()
    + _collect("uvicorn")
    + _collect("ddgs")
    + [
        "mcp",
        "mcp.client.streamable_http",
        # truststore picks its OS backend via conditional imports (Windows CryptoAPI, macOS
        # Keychain, Linux OpenSSL); list them explicitly so the frozen binaries can trust
        # corporate root CAs installed in the system store.
        "truststore",
        "truststore._api",
        "truststore._ssl_constants",
        "truststore._openssl",
        "truststore._macos",
        "truststore._windows",
    ]
)

datas = [
    (str(PKG / "builtin_skills"), "salfa/builtin_skills"),
    (str(PKG / "web_dist"), "salfa/web_dist"),
]

# Windows terminals use ConPTY through pywinpty; collect its native DLLs/EXEs and .pyd.
if sys.platform == "win32":
    winpty_binaries, winpty_datas, winpty_imports = collect_all("winpty")
    binaries = list(winpty_binaries)
    datas.extend(winpty_datas)
    hiddenimports.extend(winpty_imports)
else:
    binaries = []

a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(BACKEND)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "pytest"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="salfa",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
