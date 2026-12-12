"""Bounded, observable command execution with no shell interpolation."""

import errno
import os
import selectors
import shlex
import shutil
import signal
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass
class Result:
    argv: list[str]
    status: str
    code: int | None = None
    stdout: str = ""
    stderr: str = ""
    truncated: bool = False

    @property
    def ok(self):
        return self.status == "ok"

    def record(self):
        return asdict(self)


class Probe:
    def __init__(self, progress=None, root=Path("/")):
        self.progress = progress or (lambda message: None)
        self.root = root
        self.results = {}
        self.env = dict(os.environ, LC_ALL="C", LANG="C", DEBIAN_FRONTEND="noninteractive")
        self.env.pop("APT_CONFIG", None)
        self.env["PATH"] = "/usr/sbin:/usr/bin:/sbin:/bin"

    def path(self, name):
        return self.root / name.lstrip("/")

    def read(self, name, limit=131072):
        try:
            with self.path(name).open("rb") as stream:
                return stream.read(limit).decode(errors="replace").strip()
        except OSError:
            return None

    def list(self, name, pattern="*"):
        try:
            return sorted(path.name for path in self.path(name).iterdir() if path.match(pattern))
        except OSError:
            return None

    def glob(self, pattern):
        return sorted("/" + str(path.relative_to(self.root))
                      for path in self.root.glob(pattern.lstrip("/")))

    def run(self, key, argv, description, timeout=12, live=False, stdin=None):
        argv = list(argv)
        self.progress(f"{description}\n  $ {shlex.join(argv)}")
        if timeout is None:
            # Do not kill dpkg halfway through writing modules or an initramfs.
            previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
            try:
                result = self._execute(argv, float("inf"), live, stdin)
            finally:
                signal.signal(signal.SIGINT, previous)
        else:
            result = self._execute(argv, timeout, live, stdin)
        self.results[key] = result.record()
        return result

    def _execute(self, argv, timeout, live, stdin):
        if not shutil.which(argv[0], path=self.env["PATH"]):
            return Result(argv, "missing", stderr="Command is unavailable in the system PATH.")
        try:
            proc = subprocess.Popen(
                argv, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                env=self.env, start_new_session=True,
            )
        except OSError as exc:
            status = "permission" if exc.errno in (errno.EACCES, errno.EPERM) else "failed"
            return Result(argv, status, stderr=str(exc))
        if stdin is not None:
            with proc.stdin:
                try:
                    proc.stdin.write(stdin.encode())
                except BrokenPipeError:
                    pass
        def progress(message):
            try:
                self.progress(message)
            except OSError:
                # Losing the terminal must not interrupt a package transaction.
                if timeout != float("inf"):
                    raise

        buffers = {"stdout": bytearray(), "stderr": bytearray()}
        deadline = time.monotonic() + timeout
        heartbeat = time.monotonic() + 5
        truncated = False
        status = None
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ, "stdout")
                selector.register(proc.stderr, selectors.EVENT_READ, "stderr")
                while selector.get_map() or proc.poll() is None:
                    now = time.monotonic()
                    if now >= deadline:
                        status = "timeout"
                        break
                    if now >= heartbeat:
                        progress(f"  {argv[0]} is still running…")
                        heartbeat = now + 5
                    if not selector.get_map():
                        time.sleep(min(0.1, deadline - now))
                        continue
                    for event, _ in selector.select(min(1, deadline - now)):
                        data = os.read(event.fd, 65536)
                        if not data:
                            selector.unregister(event.fileobj)
                            continue
                        buffer = buffers[event.data]
                        remaining = max(0, 2_000_000 - len(buffer))
                        buffer.extend(data[:remaining])
                        truncated |= len(data) > remaining
                        if live:
                            progress(data.decode(errors="replace").rstrip())
        except KeyboardInterrupt:
            status = "interrupted"
        finally:
            if status or proc.poll() is None:
                self._terminate(proc)
            proc.stdout.close()
            proc.stderr.close()
        return self._result(argv, proc.returncode, buffers, truncated, status)

    @staticmethod
    def _terminate(proc):
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()

    @staticmethod
    def _result(argv, code, buffers, truncated, status):
        stdout, stderr = (data.decode(errors="replace") for data in buffers.values())
        if status is None:
            denied = any(word in stderr.lower() for word in ("operation not permitted", "permission denied"))
            status = "ok" if code == 0 else "permission" if denied else "failed"
        return Result(argv, status, code, stdout, stderr, truncated)
