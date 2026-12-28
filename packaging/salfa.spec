# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the standalone Salfa binary (one self-contained executable).

Build from the repository root, after the built web UI has been copied into the package
(``backend/salfa/web_dist`` — done by ``scripts/build-release.sh`` and the release workflow):

    python -m PyInstaller packaging/salfa.spec --noconfirm --distpath dist-bin --workpath build/pyinstaller
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).parent  # noqa: F821 - SPECPATH is injected by PyInstaller
BACKEND = ROOT / "backend"
PKG = BACKEND / "salfa"

if not (PKG / "web_dist" / "index.html").is_file():
    raise SystemExit(
        "backend/salfa/web_dist/index.html is missing — build the frontend and copy frontend/dist "
        "to backend/salfa/web_dist first (see scripts/build-release.sh)."
    )

# salfa itself is collected completely (providers/skills/tools are imported lazily in places);
# uvicorn/ddgs resolve submodules dynamically at runtime. Some packages (mcp.cli) call
# sys.exit() when imported without their optional extras, so collection failures are tolerated
# and the mcp modules salfa actually imports are listed explicitly.
def _collect(pkg: str) -> list[str]:
    try:
        return collect_submodules(pkg)
    except BaseException as exc:  # noqa: BLE001
        print(f"salfa.spec: skipping collect_submodules({pkg!r}): {exc}")
        return []


hiddenimports = (
    _collect("salfa")
    + _collect("uvicorn")
    + _collect("ddgs")
    + ["mcp", "mcp.client.streamable_http"]
)

datas = [
    (str(PKG / "builtin_skills"), "salfa/builtin_skills"),
    (str(PKG / "web_dist"), "salfa/web_dist"),
]

a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(BACKEND)],
    binaries=[],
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
