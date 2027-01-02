"""Local dictation: TinyASR English model files managed on disk.

The speech engine itself (TinyASR WebAssembly) runs in the user's browser/Electron renderer,
so audio never leaves the device. The backend only downloads, verifies and serves the pinned
English model (``en.tzf``, 33.7 MiB gzipped) and Silero VAD (``silero_vad.onnx``) once.
"""

from __future__ import annotations

import asyncio
import gzip
import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from .tls import httpx_verify

# Pinned TinyASR upstream revision (Apache-2.0) so the model/runtime stay reproducible.
TINYASR_COMMIT = "8fe38ebb62eb4a3e20956a19eebe41331d333bcf"
TINYASR_REPO_RAW = f"https://raw.githubusercontent.com/dkaraush/tinyasr/{TINYASR_COMMIT}"


@dataclass(frozen=True)
class Asset:
    name: str
    url: str
    raw_sha256: str
    raw_size: int


# English-only for now (33.7 MiB gzipped, ~40 MB on disk).
EN_MODEL = Asset(
    name="en.tzf",
    url=f"{TINYASR_REPO_RAW}/models/en.tzf.gz",
    raw_sha256="23bdcaa1fa8d67162e9445edf5940ab615dd761c69729337292efb5453e732bb",
    raw_size=39_890_767,
)
SILERO_VAD = Asset(
    name="silero_vad.onnx",
    url=f"{TINYASR_REPO_RAW}/models/silero_vad.onnx.gz",
    raw_sha256="f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31",
    raw_size=2_204_103,
)
ASSETS: tuple[Asset, ...] = (EN_MODEL, SILERO_VAD)
ASSET_BY_NAME = {a.name: a for a in ASSETS}

# Download size shown to the user (both .gz files, ~35.4 MB + 1.9 MB).
DOWNLOAD_BYTES = 35_370_459 + 1_936_861
MODEL_LABEL = "TinyASR English"
MODEL_NOTE = "33.7 MiB English model"


class STTManager:
    """Owns the local TinyASR model directory and its one-time download."""

    def __init__(self, home: Path) -> None:
        self.dir = home / "stt" / "tinyasr"
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._downloading = False
        self._bytes = 0
        self._total = 0
        self._error = ""

    # --- state -----------------------------------------------------------
    def asset_path(self, name: str) -> Path | None:
        asset = ASSET_BY_NAME.get(name)
        return self.dir / asset.name if asset else None

    def _asset_ready(self, asset: Asset) -> bool:
        p = self.dir / asset.name
        try:
            return p.is_file() and p.stat().st_size == asset.raw_size
        except OSError:
            return False

    def installed(self) -> bool:
        return all(self._asset_ready(a) for a in ASSETS)

    def status(self, *, enabled: bool) -> dict[str, Any]:
        installed = self.installed()
        return {
            "enabled": bool(enabled),
            "installed": installed,
            "downloading": self._downloading,
            "bytes": self._bytes if self._downloading else (sum(a.raw_size for a in ASSETS) if installed else 0),
            "total": self._total if self._downloading else DOWNLOAD_BYTES,
            "error": self._error,
            "language": "en",
            "model": MODEL_LABEL,
            "note": MODEL_NOTE,
            "download_mb": round(DOWNLOAD_BYTES / 1_000_000, 1),
        }

    def start_install(self) -> None:
        """Kick off the download in the background (idempotent)."""
        if self.installed():
            return
        if self._task is not None and not self._task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        async def run() -> None:
            try:
                await self.ensure_models()
            except Exception:  # noqa: BLE001 - recorded in self._error and reported by status/API
                pass

        self._task = loop.create_task(run())

    def cancel_install(self) -> None:
        """Abort a running model download (e.g. dictation turned off in Settings)."""
        if self._task is not None and not self._task.done():
            self._task.cancel()

    async def shutdown(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._task = None

    # --- install ---------------------------------------------------------
    async def ensure_models(self) -> None:
        if self.installed():
            return
        async with self._lock:
            if self.installed():
                return
            self._error = ""
            self._downloading = True
            self._bytes = 0
            self._total = DOWNLOAD_BYTES
            try:
                self.dir.mkdir(parents=True, exist_ok=True)
                for asset in ASSETS:
                    await self._install_asset(asset)
                if not self.installed():
                    raise RuntimeError("speech model files are incomplete after install")
            except Exception as exc:  # noqa: BLE001
                self._error = str(exc) or exc.__class__.__name__
                raise RuntimeError(self._error) from exc
            finally:
                self._downloading = False

    async def _install_asset(self, asset: Asset) -> None:
        target = self.dir / asset.name
        if self._asset_ready(asset):
            return
        gz_part = target.with_name(target.name + ".gz.part")
        raw_part = target.with_name(target.name + ".part")
        try:
            await self._download(asset, gz_part)
            await asyncio.to_thread(self._unpack_asset, asset, gz_part, raw_part)
            raw_part.replace(target)
        finally:
            for p in (gz_part, raw_part):
                try:
                    p.unlink()
                except OSError:
                    pass

    async def _download(self, asset: Asset, dest: Path) -> None:
        base = self._bytes
        timeout = httpx.Timeout(120.0, connect=20.0)
        async with httpx.AsyncClient(follow_redirects=True, timeout=timeout, verify=httpx_verify()) as client:
            async with client.stream("GET", asset.url) as resp:
                resp.raise_for_status()
                length = int(resp.headers.get("content-length") or 0)
                if length > 0 and base + length > self._total:
                    self._total = base + length
                with dest.open("wb") as fh:
                    async for chunk in resp.aiter_bytes(256 * 1024):
                        if not chunk:
                            continue
                        await asyncio.to_thread(fh.write, chunk)
                        self._bytes += len(chunk)

    @staticmethod
    def _unpack_asset(asset: Asset, gz_path: Path, raw_path: Path) -> None:
        digest = hashlib.sha256()
        size = 0
        with gzip.open(gz_path, "rb") as src, raw_path.open("wb") as dst:
            while True:
                chunk = src.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
                size += len(chunk)
                dst.write(chunk)
        if size != asset.raw_size or digest.hexdigest() != asset.raw_sha256:
            raise RuntimeError(f"{asset.name} failed verification (sha256/size mismatch)")
