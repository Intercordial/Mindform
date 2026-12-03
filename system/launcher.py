#!/usr/bin/env python3
"""The launcher of a Mindform: the small part that does not change.

    launcher.py HOME

It guarantees one running instance per body (a file lock, with the PID written beside it), and that the kernel
starts even after the mind has changed its own code:

  1. `kernel/main.py --check` must pass. If it does not, the launcher restores the last version that worked
     (`.mindform/good/`), and failing that the factory version shipped with the launcher: the code of the body
     template, and the module of each body of MindKit the body has (`modules/<name>/` from `mindkit/<name>/module/`).
     Neither touches the Mindform's own look (`look/`), which is not code.
  2. A kernel that completes a turn is healthy; the code it started with is then the last version that worked.
  3. A kernel that exits with status 75 is restarted. One that dies twice before becoming healthy is rolled back.
  4. A kernel that exits with status 78 cannot read its state (`.mindform/state.json` and its backup). That is not
     the code's fault: nothing is rolled back. The launcher says so, leaves it in `.mindform/notices/`, and tries
     again every minute, so that the kernel starts once the owner has put back a state that can be read.

Whatever the launcher replaces is kept in `.mindform/broken/`, and the mind is told in `.mindform/notices/`.
The launcher uses only the Python standard library.
"""

import fcntl
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from zoneinfo import ZoneInfo

CODE = ("kernel", "lib", "modules", "bin", "mindform.toml")
FACTORY = Path(os.environ.get("MINDFORM_FACTORY") or Path(__file__).resolve().parent / "factory")
KIT = Path(os.environ.get("MINDFORM_KIT") or FACTORY.parent / "mindkit")  # the bodies of MindKit: <name>/module/
RESTART = 75
UNREADABLE = 78
WAIT_UNREADABLE = float(os.environ.get("MINDFORM_WAIT_UNREADABLE") or 60)


def say(text):
    print(f"launcher: {text}", flush=True)


def use_owner_zone(home):
    """Local time is the owner's (`[owner] timezone`), for the launcher's notices and the kernel it starts, whatever
    the zone of the host or the container. Settings that cannot be read change nothing (the check says why)."""
    try:
        with open(Path(home) / "mindform.toml", "rb") as handle:
            zone = tomllib.load(handle).get("owner", {}).get("timezone")
        ZoneInfo(zone)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return
    if os.environ.get("TZ") != zone:
        os.environ["TZ"] = zone
        time.tzset()


class Launcher:
    def __init__(self, home):
        self.home = Path(home).resolve()
        self.runtime = self.home / ".mindform"
        self.good = self.runtime / "good"
        self.candidate = self.runtime / "good.candidate"
        self.child = None
        self.stopping = False

    # -- singleton

    def lock(self):
        use_owner_zone(self.home)
        self.runtime.mkdir(exist_ok=True)
        self.lock_file = open(self.runtime / "lock", "a+")
        try:
            fcntl.flock(self.lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            holder = (self.runtime / "pid").read_text().strip() if (self.runtime / "pid").exists() else "unknown"
            sys.exit(f"launcher: this Mindform is already running ({holder})")
        (self.runtime / "pid").write_text(
            json.dumps({"pid": os.getpid(), "host": socket.gethostname(), "started": time.strftime("%FT%T%z")})
        )

    # -- versions of the code

    def check(self):
        result = subprocess.run(
            [sys.executable, str(self.home / "kernel" / "main.py"), "--home", str(self.home), "--check"],
            capture_output=True,
            text=True,
        )
        return result.returncode == 0, (result.stderr or result.stdout).strip()[-1500:]

    def copy(self, source, target, names=CODE):
        for name in names:
            src, dst = Path(source) / name, Path(target) / name
            if not src.exists():
                continue
            if dst.is_dir():
                shutil.rmtree(dst)
            elif dst.exists():
                dst.unlink()
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.is_dir():
                shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__"))
            else:
                shutil.copy2(src, dst)

    def snapshot(self):
        """Keep the code the kernel is about to start with; it becomes the good version if the kernel proves healthy."""
        shutil.rmtree(self.candidate, ignore_errors=True)
        self.copy(self.home, self.candidate)

    def remember_good(self):
        shutil.rmtree(self.good, ignore_errors=True)
        self.candidate.rename(self.good)

    def roll_back(self, why):
        """Put back a version that passes the check: the last good one, else the factory one."""
        kept = self.runtime / "broken" / time.strftime("%Y%m%d-%H%M%S")
        self.copy(self.home, kept)
        first_why = why
        for name, source, names in (
            ("the last version that worked", self.good, CODE),
            ("the factory version", FACTORY, CODE[:-1]),
        ):
            if not source.exists():
                continue
            kits = self.kits() if source == FACTORY else []
            self.copy(source, self.home, names)
            for kit in kits:  # the factory's modules/ has no bodies of MindKit: theirs come from mindkit/
                shutil.rmtree(self.home / "modules" / kit, ignore_errors=True)
                shutil.copytree(KIT / kit / "module", self.home / "modules" / kit, ignore=shutil.ignore_patterns("__pycache__"))
            ok, error = self.check()
            if ok:
                say(f"rolled back to {source} ({why})")
                notices = self.runtime / "notices"
                notices.mkdir(exist_ok=True)
                (notices / f"{kept.name}-rollback.md").write_text(
                    f"The kernel could not start, so the launcher rolled {', '.join(names)} back to {name}.\n"
                    f"The reason: {first_why}\nThe version that could not start is kept in {kept.relative_to(self.home)}/.\n"
                )
                return True
            why = error
        return False

    def kits(self):
        """The bodies of MindKit the body has: those whose module is in its modules/."""
        if not KIT.is_dir():
            return []
        return sorted(p.name for p in KIT.iterdir() if (p / "module").is_dir() and (self.home / "modules" / p.name).is_dir())

    def unreadable(self):
        """The kernel cannot read its state. Say so, once in the notices (the kernel shows them when it starts)."""
        say(
            "the kernel cannot read .mindform/state.json, nor its backup state.json.bak; it does not start rather than "
            "begin a new life over this one. The unreadable files are kept beside it (state.json*.broken-*): put back "
            "a state.json that can be read (at least {\"born\": true}). Trying again every minute."
        )
        notices = self.runtime / "notices"
        notices.mkdir(exist_ok=True)
        notice = notices / "state-unreadable.md"
        if not notice.exists():
            notice.write_text(
                f"{time.strftime('%Y-%m-%d %H:%M')}: the kernel could not read its state (.mindform/state.json, nor its "
                "backup) and did not start until it could.\n"
            )

    # -- running the kernel

    def forward(self, signum, _frame):
        self.stopping = True
        if self.child and self.child.poll() is None:
            self.child.send_signal(signal.SIGTERM)

    def run(self):
        self.lock()
        signal.signal(signal.SIGTERM, self.forward)
        signal.signal(signal.SIGINT, self.forward)
        early_deaths = 0
        while not self.stopping:
            use_owner_zone(self.home)
            ok, error = self.check()
            if not ok:
                say(f"the kernel does not pass its check:\n{error}")
                if not self.roll_back(error):
                    say("no version of the kernel can start; run `mindform repair`")
                    return 1
            healthy = self.runtime / "healthy"
            healthy.unlink(missing_ok=True)
            self.snapshot()
            self.child = subprocess.Popen(
                [sys.executable, str(self.home / "kernel" / "main.py"), "--home", str(self.home)], cwd=self.home
            )
            became_healthy = False
            while self.child.poll() is None:
                time.sleep(1)
                if not became_healthy and healthy.exists():
                    became_healthy = True
                    self.remember_good()
            status = self.child.returncode
            if self.stopping or status == 0:
                return 0
            if status == RESTART:
                say("the kernel asked to be restarted")
                continue
            if status == UNREADABLE:
                self.unreadable()
                early_deaths = 0
                for _ in range(int(WAIT_UNREADABLE * 10)):
                    if self.stopping:
                        return 0
                    time.sleep(0.1)
                continue
            say(f"the kernel died with status {status}")
            early_deaths = 0 if became_healthy else early_deaths + 1
            if early_deaths >= 2:
                if not self.roll_back(f"the kernel died twice before it completed a turn (status {status})"):
                    return 1
                early_deaths = 0
            time.sleep(2)
        return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(Launcher(sys.argv[1]).run())
