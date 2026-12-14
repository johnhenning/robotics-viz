"""Bounded simulation-only comparisons of methods supplied by the application."""

from collections.abc import Iterable, Mapping
from threading import Lock
from typing import Any

from robolab_methods import Method, execute, registry


class Experiments:
    """Keep benchmark work separate from live commands and recorded episodes."""

    def __init__(self, packages: Mapping[str, Iterable[Method]]) -> None:
        self.packages = {key: registry(entries) for key, entries in packages.items()}
        self._busy = Lock()

    def catalog(self) -> dict[str, Any]:
        return {
            "packages": {
                key: [method.describe() for method in entries.values()]
                for key, entries in self.packages.items()
            }
        }

    def compare(self, request: dict[str, Any]) -> dict[str, Any]:
        if request.keys() != {"package", "methods", "seed"}:
            raise ValueError("Expected package, methods and seed")
        key, names, seed = request["package"], request["methods"], request["seed"]
        if not isinstance(key, str) or key not in self.packages:
            raise ValueError("Unknown package")
        if type(seed) is not int or not 0 <= seed <= 999999:
            raise ValueError("Invalid seed")
        choices = self.packages[key]
        if (
            not isinstance(names, list)
            or not 1 <= len(names) <= 8
            or not all(isinstance(n, str) and n in choices for n in names)
            or len(set(names)) != len(names)
        ):
            raise ValueError("Unknown or duplicate method")
        if not self._busy.acquire(blocking=False):
            raise RuntimeError("Experiment in progress")
        try:
            return execute(key, [choices[n] for n in names], seed=seed)
        finally:
            self._busy.release()
