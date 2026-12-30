"""Filesystem layout for a Salfa home directory (default ``~/.salfa``)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def get_salfa_home() -> Path:
    raw = os.environ.get("SALFA_HOME")
    if raw:
        return Path(raw).expanduser().resolve()
    return (Path.home() / ".salfa").resolve()


@dataclass(frozen=True)
class Paths:
    home: Path

    @classmethod
    def from_env(cls) -> "Paths":
        return cls(home=get_salfa_home())

    # --- top-level files -------------------------------------------------
    @property
    def config(self) -> Path:
        return self.home / "config.yaml"

    @property
    def env_file(self) -> Path:
        return self.home / ".env"

    @property
    def db(self) -> Path:
        return self.home / "state.db"

    @property
    def token_file(self) -> Path:
        return self.home / "token"

    # --- directories -----------------------------------------------------
    @property
    def agents_dir(self) -> Path:
        return self.home / "agents"

    @property
    def tools_dir(self) -> Path:
        return self.home / "tools"

    @property
    def skills_dir(self) -> Path:
        return self.home / "skills"

    @property
    def memory_dir(self) -> Path:
        return self.home / "memory"

    @property
    def snapshots_dir(self) -> Path:
        return self.home / "snapshots"

    @property
    def bin_dir(self) -> Path:
        return self.home / "bin"

    @property
    def logs_dir(self) -> Path:
        return self.home / "logs"

    @property
    def attachments_dir(self) -> Path:
        return self.home / "attachments"

    def ensure(self) -> "Paths":
        for d in (
            self.home,
            self.agents_dir,
            self.tools_dir,
            self.skills_dir,
            self.memory_dir,
            self.snapshots_dir,
            self.attachments_dir,
            self.bin_dir,
            self.logs_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)
            if os.name != "nt":
                try:
                    os.chmod(d, 0o700)  # state, snapshots and config live here — keep it private
                except OSError:
                    pass
        return self
