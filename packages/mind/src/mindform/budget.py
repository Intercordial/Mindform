"""Global spend ledger with a hard cap.

Every real LLM call appends one line to `<var>/ledger.jsonl`. Before each real
call, `Ledger.check()` refuses to proceed once the cap is reached. The ledger is
shared by all minds and scripts on this machine (file lock on append).
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import time
from pathlib import Path

from mindform.paths import var_dir

log = logging.getLogger("mindform.budget")

DEFAULT_CAP_USD = 50.0
# Real calls are refused once spend reaches cap - margin, so requests already in flight (up to a few
# concurrent minds, each step well under $0.50) cannot push the total past the cap.
DEFAULT_MARGIN_USD = 1.0


class BudgetExceeded(RuntimeError):
    pass


class Ledger:
    def __init__(self, path: Path | None = None, cap_usd: float | None = None, margin_usd: float | None = None) -> None:
        self.path = path or (var_dir() / "ledger.jsonl")
        env_cap = os.environ.get("MINDFORM_BUDGET_USD")
        self.cap = cap_usd if cap_usd is not None else float(env_cap) if env_cap else DEFAULT_CAP_USD
        self.margin = margin_usd if margin_usd is not None else min(DEFAULT_MARGIN_USD, self.cap / 10)
        self._warned = False
        self._cached: tuple[int, float] = (-1, 0.0)

    def total(self) -> float:
        """Sum of all recorded spend; cached by file size (the ledger is append-only)."""
        if not self.path.exists():
            return 0.0
        size = self.path.stat().st_size
        if size == self._cached[0]:
            return self._cached[1]
        total = 0.0
        with self.path.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    total += float(json.loads(line).get("cost_usd", 0.0))
        self._cached = (size, total)
        return total

    def check(self) -> float:
        spent = self.total()
        if spent >= self.cap - self.margin:
            raise BudgetExceeded(
                f"spend ${spent:.4f} reached the cap ${self.cap:.2f} (minus a ${self.margin:.2f} safety margin "
                "for in-flight requests); real LLM calls are disabled"
            )
        if spent >= self.cap / 2 and not self._warned:
            self._warned = True
            log.warning("spend $%.4f passed half of the $%.2f cap", spent, self.cap)
        return spent

    def record(self, *, mind: str, backend: str, model: str, cost_usd: float, tag: str = "") -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "ts": time.time(),
            "mind": mind,
            "backend": backend,
            "model": model,
            "cost_usd": round(cost_usd, 8),
            "tag": tag,
        }
        with self.path.open("a", encoding="utf-8") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.write(json.dumps(entry, sort_keys=True) + "\n")
            fcntl.flock(f, fcntl.LOCK_UN)

    def summary(self) -> dict[str, dict[str, float]]:
        out: dict[str, dict[str, float]] = {"by_model": {}, "by_mind": {}, "by_tag": {}}
        if not self.path.exists():
            return out
        for line in self.path.read_text().splitlines():
            if not line.strip():
                continue
            e = json.loads(line)
            for key, field in (("by_model", "model"), ("by_mind", "mind"), ("by_tag", "tag")):
                k = e.get(field) or "-"
                out[key][k] = out[key].get(k, 0.0) + float(e["cost_usd"])
        return out
