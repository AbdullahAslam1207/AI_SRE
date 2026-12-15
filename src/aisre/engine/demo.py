"""A 5-step demo workflow for trying crash recovery: `aisre demo`, then kill the worker."""

import logging
import time
from typing import Any

from aisre.engine.context import WorkflowContext
from aisre.engine.registry import workflow

log = logging.getLogger(__name__)


@workflow("demo")
def demo(ctx: WorkflowContext, input: dict[str, Any]) -> dict[str, int]:
    seconds = float(input.get("step_seconds", 3))
    trace_file = input.get("trace_file")
    total = 0
    for i in range(1, 6):
        total += ctx.step(f"step-{i}", work, i, seconds, trace_file)
    return {"total": total}


def work(i: int, seconds: float, trace_file: str | None) -> int:
    """Pretend work. Appends to `trace_file` on every execution (used by the crash test)."""
    log.info("step-%d running for %.1fs", i, seconds)
    if trace_file:
        with open(trace_file, "a") as f:
            f.write(f"step-{i}\n")
    time.sleep(seconds)
    return i * 10
