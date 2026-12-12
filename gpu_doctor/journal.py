"""Host-local driver job state. Callers serialize changes with recovery_lock."""

import json
import os
import re
import stat
import uuid
from datetime import datetime, timezone
from pathlib import Path

from gpu_doctor.reporting import write_json

ROOT = Path("/var/lib/nvidia-gpu-doctor")
PENDING = {"applying", "checking", "awaiting-reboot"}


def now():
    return datetime.now(timezone.utc).isoformat()


def durable_write(path, data):
    write_json(path, data)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Journal:
    """Keep summary and private evidence per run. No writable path from CLI input."""

    def __init__(self):
        self.root = ROOT
        self.pointer = self.root / "current.json"
        self.marker = self.root / "auto.json"

    def _secure(self):
        info = self.root.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError(f"{self.root} must be a private directory owned by root (mode 0700).")

    def read(self):
        try:
            self._secure()
            data = json.loads(self.pointer.read_text())
        except FileNotFoundError:
            return None
        folder = data["run"]
        if not re.fullmatch("[0-9a-f]{32}", folder):
            raise ValueError("Invalid driver job ID.")
        self.path = self.root / folder
        job = json.loads((self.path / "results.json").read_text())
        if job["schema"] != 1 or job["run"] != folder:
            raise ValueError("Incompatible driver job. Check the installed GPU Doctor version.")
        return job

    def require_idle(self):
        old = self.read()
        if old and old["phase"] in PENDING:
            raise ValueError("Driver work is pending. Run sudo ./gpu-doctor status, then resume or cancel.")

    def begin(self, job):
        self.root.mkdir(mode=0o700, exist_ok=True)
        self._secure()
        self.require_idle()
        self.disarm()
        run = uuid.uuid4().hex
        self.path = self.root / run
        self.path.mkdir(mode=0o700)
        job.update(schema=1, run=run, directory=str(self.path), started=now())
        self.save(job)
        durable_write(self.pointer, {"run": run})

    def save(self, job):
        job["updated"] = now()
        durable_write(self.path / "results.json", job)

    def record(self, name, data):
        durable_write(self.path / name, data)

    def arm(self, job):
        durable_write(self.marker, {"run": job["run"], "boot": job["boot"]})

    def disarm(self):
        self.marker.unlink(missing_ok=True)

    def consume(self, job):
        try:
            token = json.loads(self.marker.read_text())
        finally:
            self.disarm()
        if token != {"run": job["run"], "boot": job["boot"]}:
            raise ValueError("Invalid automatic resume token. Inspect status at the console.")
