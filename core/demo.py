"""Support for the public demo (DEMO_MODE): synthetic invoices only, hourly caps on live model use,
and recorded model outputs replayed when the live model is unavailable or a cap is reached.

Replay is deliberately narrow. Only the *model's words* come from a recording (the extraction JSON
and the agent's tool-call sequence and explanation, captured from a real run). Everything that
decides (tool results, rules, status, audit) is computed live by the normal pipeline, so a replayed
invoice is processed exactly like a live one. Nothing here is imported by the rules or `decide.py`.
"""

import json
import re
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from core.llm import Image, LLMClient, LLMError, LLMResult, StepResult, ToolCall, ToolSpec, Turn

REPLAY_NOTE = "demo: model output replayed from a recorded run"
WINDOW_S = 3600.0
_INVOICE_ID = re.compile(r"invoice_id:\s*([0-9a-f]{32})")

# ---------------------------------------------------------------------------------------------
# bundled samples (the only documents the demo accepts)


@dataclass(frozen=True)
class Sample:
    name: str  # file name, e.g. "gst_009.pdf"
    sha256: str
    title: str  # what a visitor should expect to see


_FIXTURE_TITLES = {
    "fx_001": "Smudged scan: fields the model cannot read are flagged, not guessed",
    "fx_002": "Corrupt file: the pipeline fails cleanly",
}


def _title(stem: str, labels_dir: Path) -> str:
    if stem in _FIXTURE_TITLES:
        return _FIXTURE_TITLES[stem]
    path = labels_dir / f"{stem}.json"
    if not path.exists():
        return "Sample invoice"
    codes = [f["code"] for f in json.loads(path.read_text(encoding="utf-8"))["expected_findings"]]
    if not codes:
        return "Clean invoice: clears automatically"
    return "Planted: " + ", ".join(c.replace("_", " ").lower() for c in dict.fromkeys(codes))


class SampleSet:
    def __init__(self, directory: Path | None, labels_dir: Path) -> None:
        import hashlib

        self.samples = [
            Sample(p.name, hashlib.sha256(p.read_bytes()).hexdigest(), _title(p.stem, labels_dir))
            for p in (sorted(directory.glob("*.pdf")) if directory else [])
        ]
        self.by_name = {s.name: s for s in self.samples}
        self.shas = {s.sha256 for s in self.samples}


# ---------------------------------------------------------------------------------------------
# recordings


def load_recordings(cache_dir: Path) -> dict[str, dict[str, Any]]:
    """sha256 of a sample file -> recorded model output for it."""
    out: dict[str, dict[str, Any]] = {}
    for p in sorted(cache_dir.glob("*.json")):
        if p.name == "ask.json":
            continue
        rec = json.loads(p.read_text(encoding="utf-8"))
        out[rec["sha256"]] = rec
    return out


def load_ask_cache(cache_dir: Path) -> dict[str, str]:
    p = cache_dir / "ask.json"
    if not p.exists():
        return {}
    return {
        normalise_question(q): sql for q, sql in json.loads(p.read_text(encoding="utf-8")).items()
    }


def normalise_question(q: str) -> str:
    return re.sub(r"\s+", " ", q).strip().casefold().rstrip("?.! ")


class ReplayLLM:
    """An LLMClient that answers from one invoice's recording."""

    def __init__(self, recording: dict[str, Any]) -> None:
        self.rec = recording

    def extract_json(
        self,
        system: str,
        user_text: str,
        images: list[Image] | None = None,
        json_schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> LLMResult:
        return LLMResult(data=json.loads(json.dumps(self.rec["extraction"])), raw_text="")

    def generate_step(
        self,
        system: str,
        turns: list[Turn],
        tools: list[ToolSpec],
        max_tokens: int | None = None,
    ) -> StepResult:
        done = sum(1 for t in turns if t.role == "model")  # model turns so far
        recorded: list[list[dict[str, Any]]] = self.rec["turns"]
        if tools and done < len(recorded):
            m = _INVOICE_ID.search(turns[0].text) if turns else None
            calls = []
            for c in recorded[done]:
                args = dict(c["args"])
                if m and "invoice_id" in args:  # the recording holds the old run's id
                    args["invoice_id"] = m.group(1)
                calls.append(ToolCall(c["name"], args))
            return StepResult(tool_calls=calls)
        return StepResult(text=self.rec["final"])


class FallbackLLM:
    """Live model first; on failure (or when told to) answer from the recording instead.

    `replaying` flips once and stays: an invoice never mixes live and recorded model output.
    """

    def __init__(
        self,
        live: LLMClient | None,
        replay: ReplayLLM | None,
        force_replay: bool = False,
        on_live_failure: Callable[[], None] | None = None,
    ) -> None:
        self.live, self.replay, self.on_live_failure = live, replay, on_live_failure
        self.replaying = force_replay or live is None
        self.used_replay = False

    def extract_json(self, *a: Any, **kw: Any) -> LLMResult:
        if not self.replaying and self.live is not None:
            try:
                return self.live.extract_json(*a, **kw)
            except LLMError:
                if self.on_live_failure:
                    self.on_live_failure()
                if self.replay is None:
                    raise
                self.replaying = True
        if self.replay is None:
            raise LLMError("no recorded output for this document")
        self.used_replay = True
        return self.replay.extract_json(*a, **kw)

    def generate_step(
        self, system: str, turns: list[Turn], tools: list[ToolSpec], max_tokens: int | None = None
    ) -> StepResult:
        if self.replaying and self.replay is not None:
            self.used_replay = True
            return self.replay.generate_step(system, turns, tools, max_tokens)
        if self.live is None:
            raise LLMError("no live model")
        return self.live.generate_step(system, turns, tools, max_tokens)


# ---------------------------------------------------------------------------------------------
# hourly caps


class DemoState:
    """Process-wide demo counters: a global and a per-visitor cap on live model use, and a short
    circuit breaker so a provider outage or exhausted quota is not retried by every visitor."""

    def __init__(
        self,
        max_live: int,
        max_ask: int,
        max_per_ip: int,
        clock: Callable[[], float] = time.monotonic,
        breaker_s: float = 600.0,
    ) -> None:
        self.max = {"live": max_live, "ask": max_ask}
        self.max_per_ip = max_per_ip
        self.clock = clock
        self.breaker_s = breaker_s
        self._events: dict[str, deque[tuple[float, str]]] = {"live": deque(), "ask": deque()}
        self._tripped_until = 0.0

    def allow(self, kind: Literal["live", "ask"], ip: str) -> bool:
        """Record and allow one live use, or refuse it (caller then falls back to recordings)."""
        now = self.clock()
        q = self._events[kind]
        while q and now - q[0][0] > WINDOW_S:
            q.popleft()
        if len(q) >= self.max[kind] or sum(1 for _, i in q if i == ip) >= self.max_per_ip:
            return False
        q.append((now, ip))
        return True

    def remaining(self, kind: Literal["live", "ask"]) -> int:
        now = self.clock()
        return max(0, self.max[kind] - sum(1 for t, _ in self._events[kind] if now - t <= WINDOW_S))

    def trip(self) -> None:
        self._tripped_until = self.clock() + self.breaker_s

    def live_available(self) -> bool:
        return self.clock() >= self._tripped_until
