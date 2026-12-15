"""Maps workflow names (stored in the DB) to Python functions.

A worker can only run workflows whose modules it has imported.
"""

from collections.abc import Callable
from typing import Any

from aisre.engine.context import WorkflowContext

WorkflowFn = Callable[[WorkflowContext, dict[str, Any]], Any]

_workflows: dict[str, WorkflowFn] = {}


def workflow(name: str) -> Callable[[WorkflowFn], WorkflowFn]:
    """Decorator: `@workflow("demo")` registers a function as workflow "demo"."""

    def register(fn: WorkflowFn) -> WorkflowFn:
        if name in _workflows:
            raise ValueError(f"workflow {name!r} is already registered")
        _workflows[name] = fn
        return fn

    return register


def get_workflow(name: str) -> WorkflowFn:
    try:
        return _workflows[name]
    except KeyError:
        raise LookupError(f"unknown workflow {name!r}; is its module imported?") from None
