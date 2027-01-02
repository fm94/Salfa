"""Local dictation (TinyASR) settings, model manager and STT API."""

from __future__ import annotations

import gzip
import hashlib
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from salfa import stt as stt_mod
from salfa.config import Settings, STTSettings
from salfa.server.app import create_app
from conftest import mock_runtime

H = {"x-salfa-token": "test-token"}


def make_client(rt) -> httpx.AsyncClient:
    app = create_app(rt, dist_dir=None)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


def test_stt_settings_default_on_and_validates_language():
    cfg = Settings()
    assert cfg.stt.enabled is True and cfg.stt.language == "en"
    with pytest.raises(ValidationError):
        Settings.model_validate({"stt": {"language": "de"}})
    assert STTSettings().model_dump() == {"enabled": True, "language": "en"}


async def test_stt_manager_downloads_verifies_and_reports(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    raw = {"en.tzf": b"tiny model", "silero_vad.onnx": b"tiny vad"}
    gz = {name: gzip.compress(content, mtime=0) for name, content in raw.items()}
    assets = [
        stt_mod.Asset(name=name, url=f"https://example.invalid/{name}.gz", raw_sha256=hashlib.sha256(raw[name]).hexdigest(), raw_size=len(raw[name]))
        for name in ("en.tzf", "silero_vad.onnx")
    ]
    monkeypatch.setattr(stt_mod, "ASSETS", tuple(assets))
    monkeypatch.setattr(stt_mod, "ASSET_BY_NAME", {a.name: a for a in assets})
    monkeypatch.setattr(stt_mod, "DOWNLOAD_BYTES", 2_000_000)
    mgr = stt_mod.STTManager(tmp_path)

    async def fake_download(self, asset, dest):  # noqa: ANN001
        dest.write_bytes(gz[asset.name])
        self._bytes += len(gz[asset.name])

    monkeypatch.setattr(stt_mod.STTManager, "_download", fake_download)
    assert mgr.status(enabled=True)["installed"] is False
    assert mgr.status(enabled=True)["download_mb"] > 0
    await mgr.ensure_models()
    st = mgr.status(enabled=True)
    assert st["installed"] is True and st["downloading"] is False and st["error"] == ""
    assert (tmp_path / "stt" / "tinyasr" / "en.tzf").read_bytes() == raw["en.tzf"]
    assert (tmp_path / "stt" / "tinyasr" / "silero_vad.onnx").read_bytes() == raw["silero_vad.onnx"]
    assert mgr.asset_path("en.tzf") == tmp_path / "stt" / "tinyasr" / "en.tzf"
    assert mgr.asset_path("nope") is None
    # A second ensure is a no-op (no download call).
    calls = 0

    async def counting(self, asset, dest):  # noqa: ANN001
        nonlocal calls
        calls += 1

    monkeypatch.setattr(stt_mod.STTManager, "_download", counting)
    await mgr.ensure_models()
    assert calls == 0


async def test_stt_manager_rejects_corrupted_download(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    raw = b"real content"
    gz = gzip.compress(raw, mtime=0)
    assets = [
        stt_mod.Asset("en.tzf", "https://example.invalid/en.tzf.gz", raw_sha256="0" * 64, raw_size=len(raw)),
        stt_mod.Asset("silero_vad.onnx", "https://example.invalid/vad.gz", raw_sha256="0" * 64, raw_size=4),
    ]
    monkeypatch.setattr(stt_mod, "ASSETS", tuple(assets))
    monkeypatch.setattr(stt_mod, "ASSET_BY_NAME", {a.name: a for a in assets})
    monkeypatch.setattr(stt_mod, "DOWNLOAD_BYTES", len(gz))
    mgr = stt_mod.STTManager(tmp_path)

    async def fake_download(self, asset, dest):  # noqa: ANN001
        dest.write_bytes(gz)

    monkeypatch.setattr(stt_mod.STTManager, "_download", fake_download)
    with pytest.raises(RuntimeError, match="verification"):
        await mgr.ensure_models()
    st = mgr.status(enabled=True)
    assert st["installed"] is False and st["downloading"] is False and "verification" in st["error"]
    assert not (tmp_path / "stt" / "tinyasr" / "en.tzf").exists()


async def test_stt_api_status_toggle_and_assets(home: Path, monkeypatch: pytest.MonkeyPatch):
    raw = {"en.tzf": b"asr bytes", "silero_vad.onnx": b"vad"}
    assets = [
        stt_mod.Asset(name=name, url=f"https://example.invalid/{name}", raw_sha256=hashlib.sha256(raw[name]).hexdigest(), raw_size=len(raw[name]))
        for name in raw
    ]
    monkeypatch.setattr(stt_mod, "ASSETS", tuple(assets))
    monkeypatch.setattr(stt_mod, "ASSET_BY_NAME", {a.name: a for a in assets})
    rt = mock_runtime(home)
    async with make_client(rt) as c:
        r = await c.get("/api/stt/status", headers=H)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
        st = r.json()
        assert st["enabled"] is True and st["installed"] is False and st["language"] == "en"
        assert st["model"].startswith("TinyASR") and st["download_mb"] > 0
        r = await c.get("/api/stt/asset/nope", headers=H)
        assert r.status_code == 404
        # Installed model files are served as opaque binary bytes with auth.
        rt.stt.dir.mkdir(parents=True, exist_ok=True)
        for name, content in raw.items():
            (rt.stt.dir / name).write_bytes(content)
        r = await c.get("/api/stt/asset/en.tzf", headers=H)
        assert r.status_code == 200 and r.content == raw["en.tzf"]
        assert r.headers["content-type"].startswith("application/octet-stream")
        # Turning dictation off hides assets and reports enabled=false.
        r = await c.patch("/api/settings", headers=H, json={"stt": {"enabled": False}})
        assert r.status_code == 200 and r.json()["stt"]["enabled"] is False
        r = await c.get("/api/stt/status", headers=H)
        assert r.json()["enabled"] is False and r.json()["installed"] is True
        r = await c.get("/api/stt/asset/en.tzf", headers=H)
        assert r.status_code == 403
        r = await c.post("/api/stt/install", headers=H)
        assert r.status_code == 400
        r = await c.get("/api/stt/status")
        assert r.status_code == 401


def test_stt_assets_are_pinned_and_within_size_limit():
    assert len(stt_mod.ASSETS) == 2
    assert stt_mod.EN_MODEL.name == "en.tzf" and stt_mod.SILERO_VAD.name == "silero_vad.onnx"
    assert stt_mod.TINYASR_COMMIT in stt_mod.EN_MODEL.url
    assert stt_mod.EN_MODEL.raw_size < 50_000_000  # ~40 MB English model
    assert all(a.url.startswith("https://raw.githubusercontent.com/dkaraush/tinyasr/") for a in stt_mod.ASSETS)
