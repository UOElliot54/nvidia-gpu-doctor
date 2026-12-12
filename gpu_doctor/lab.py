"""Opt-in lab automation. The operator installs and enables the systemd unit."""

import os
import re
import stat
from pathlib import Path

UNIT = "nvidia-gpu-doctor-resume.service"
UNIT_PATH = f"/etc/systemd/system/{UNIT}"
INSTALL = "/opt/nvidia-gpu-doctor"
ROOT_UID = 0


def _trusted(path, directory=False):
    info = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(info.st_mode) or info.st_uid != ROOT_UID or info.st_mode & 0o022:
        raise ValueError(f"Expected a root-owned, protected path without symlinks at {path}.")


def _installation(probe):
    root = probe.path(INSTALL)
    if Path(__file__).absolute() != root / "gpu_doctor/lab.py":
        raise ValueError(f"Launch automatic cycles with {INSTALL}/gpu-doctor. See docs/LAB.md.")
    try:
        for name in ("/", "/opt", INSTALL, "/etc", "/etc/systemd", "/etc/systemd/system"):
            _trusted(probe.path(name), directory=True)
        _trusted(root / "gpu-doctor")
        _trusted(probe.path(UNIT_PATH))
        # Check directory ownership before descending. A linked subdirectory also fails.
        pending = [root / "gpu_doctor"]
        while pending:
            directory = pending.pop()
            _trusted(directory, directory=True)
            for item in directory.iterdir():
                if item.is_dir():
                    pending.append(item)
                else:
                    _trusted(item)
    except OSError as exc:
        raise ValueError(f"Cannot verify the lab installation. See docs/LAB.md. {exc}") from exc


def _read(probe, key, command, purpose):
    result = probe.run(key, command, purpose)
    if not result.ok or result.truncated or result.stderr.strip():
        raise ValueError(f"{purpose} failed. Inspect systemd and logind before continuing.")
    return result.stdout.strip()


def _check_sessions(probe):
    sessions = _read(probe, "lab_sessions", ["loginctl", "list-sessions", "--no-legend", "--no-pager"],
                     "Check for other logins")
    for line in sessions.splitlines():
        session = line.strip().partition(" ")[0]
        if not re.fullmatch(r"[a-zA-Z0-9]+", session):
            raise ValueError("Unable to identify login sessions. Automation stopped.")
        kind = _read(probe, "lab_session_" + session,
                     ["loginctl", "show-session", session, "--property=Class", "--value"],
                     "Identify login session class")
        # A login screen and systemd user managers can exist on an otherwise idle host.
        if kind not in {"greeter", "manager", "manager-early"}:
            raise ValueError("Another session is present. Stop work and log out before resuming the lab cycle.")


def ready(probe, *, unattended=False):
    """Require a protected install and a persistent unit, including on the initial boot."""
    _installation(probe)
    expected = {"LoadState": "loaded", "UnitFileState": "enabled", "FragmentPath": UNIT_PATH,
                "NeedDaemonReload": "no"}
    keys = [*expected, "MainPID"]
    output = _read(probe, "lab_unit", ["systemctl", "show", UNIT, "--property=" + ",".join(keys)],
                   "Verify the installed GPU Doctor boot unit")
    properties = dict(line.split("=", 1) for line in output.splitlines() if "=" in line)
    if not expected.items() <= properties.items():
        raise ValueError(f"Install, reload and enable {UNIT} as described in docs/LAB.md.")
    if unattended:
        if properties.get("MainPID") != str(os.getpid()):
            raise ValueError("Only the installed boot service can run unattended. Use resume without --service.")
        _check_sessions(probe)


def reboot(probe):
    """Request an ordinary reboot. Never bypass inhibitors or fall back to a forced reset."""
    ready(probe, unattended=True)
    result = probe.run("lab_reboot", ["systemctl", "--check-inhibitors=yes", "--no-ask-password", "reboot"],
                       "Request a normal systemd reboot")
    if not result.ok:
        raise ValueError("Reboot request failed. Check shutdown inhibitors and inspect GPU Doctor status.")
