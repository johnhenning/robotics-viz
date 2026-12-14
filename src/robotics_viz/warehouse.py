"""Validate the opt-in warehouse workflow before publishing a simulation frame."""

import re
from collections.abc import Mapping, Sequence
from math import isfinite
from typing import Any

WORKFLOW = {"safety": "supervised", "reasoning": "baseline"}
METHOD_FIELDS = frozenset(
    {"estimation", "belief", "perception", "prediction", "planning", "backend"}
)
type MethodOptions = Mapping[str, Sequence[str]]


def method_catalog(options: MethodOptions | None) -> dict[str, list[str]]:
    """Copy a trusted worker's menu. The first entry is the legacy default."""
    catalog: dict[str, list[str]] = {}
    for key, names in (options or {}).items():
        if (
            key not in METHOD_FIELDS
            or isinstance(names, str)
            or not names
            or any(
                not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", name)
                for name in names
            )
            or len(set(names)) != len(names)
        ):
            raise ValueError("Invalid warehouse method menu")
        catalog[key] = list(names)
    return catalog


def _number(value: object) -> bool:
    return isinstance(value, (float, int)) and not isinstance(value, bool) and isfinite(value)


def _pair(value: object) -> bool:
    return isinstance(value, (list, tuple)) and len(value) == 2 and all(map(_number, value))


def check_audit(frame: dict[str, Any], options: dict[str, Any]) -> None:
    """Never identify an unverified simulation step as supervised or agent-controlled."""
    if "safety" not in options:
        return
    expected = {key: options[key] for key in METHOD_FIELDS if key in options}
    if expected and frame.get("warehouse_methods") != expected:
        raise RuntimeError("Worker did not confirm selected warehouse methods")
    audit = frame.get("safety")
    if (
        not isinstance(audit, dict)
        or audit.get("mode") != options["safety"]
        or audit.get("source") not in ("initial", "manual", "controller")
        or not isinstance(audit.get("reason"), str)
        or not _pair(audit.get("request"))
        or not _pair(audit.get("velocity"))
        or not _pair(frame.get("applied"))
        or list(audit["velocity"]) != list(frame["applied"])
        or "gap_m" not in audit
        or (audit["gap_m"] is not None and not _number(audit["gap_m"]))
        or type(audit.get("age_ns")) is not int
        or audit["age_ns"] < 0
        or any(
            not _number(audit.get(key)) or audit[key] < 0 for key in ("requested_mps", "target_mps")
        )
    ):
        raise RuntimeError("Missing or inconsistent safety audit")
    agent = frame.get("agent")
    if frame.get("reasoning") != options["reasoning"] or "agent" not in frame:
        raise RuntimeError("Missing or inconsistent reasoning mode")
    if options["reasoning"] == "baseline":
        if agent is not None:
            raise RuntimeError("Unexpected agent on a baseline frame")
        return
    if (
        not isinstance(agent, dict)
        or agent.get("action") not in ("follow", "hold", "relocalize", "replan", "complete")
        or not isinstance(agent.get("policy"), str)
        or not isinstance(agent.get("reason"), str)
        or not isinstance(agent.get("tools"), list)
        or any(
            not isinstance(t, dict) or not isinstance(t.get("name"), str) for t in agent["tools"]
        )
    ):
        raise RuntimeError("Missing or invalid agent decision")
