"""Runner configuration: the server it serves, and the token that proves who it is."""
from __future__ import annotations

import json
import os
import stat
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass
class RunnerConfig:
    server_url: str
    runner_id: str
    runner_token: str
    #: Explicit LTspice.exe, when discovery would otherwise pick the wrong one
    #: (several versions installed) or find nothing.
    ltspice_path: str | None = None
    #: The same, for the other simulators. discovery._explicit_path reads
    #: `<name>_path`, so each registered simulator needs a field here or its
    #: pin in the config file is silently dropped by load().
    altium_path: str | None = None
    ngspice_path: str | None = None
    work_dir: str = "work"
    #: Long enough that an idle runner is nearly always already waiting when a
    #: job appears, so pickup looks instant. Must stay under the server's cap.
    poll_wait: float = 25.0
    timeout: float = 120.0


def load(path) -> RunnerConfig | None:
    p = Path(path)
    if not p.exists():
        return None
    data = json.loads(p.read_text(encoding="utf-8"))
    # Tolerate keys from a newer build rather than refusing to start: a runner
    # that will not launch after an upgrade is worse than one ignoring a field.
    known = {f for f in RunnerConfig.__dataclass_fields__}
    return RunnerConfig(**{k: v for k, v in data.items() if k in known})


def save(path, cfg: RunnerConfig) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(asdict(cfg), indent=2), encoding="utf-8")
    # The file holds a bearer token. On POSIX this actually restricts it; on
    # Windows it is a no-op and the ACL of %LOCALAPPDATA% is what protects it.
    if os.name != "nt":
        try:
            p.chmod(stat.S_IRUSR | stat.S_IWUSR)
        except OSError:                                          # noqa: BLE001
            pass
