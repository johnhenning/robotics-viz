"""Optional simulation-only planner interface. No model imports in the viewer."""

from typing import Any, Protocol

type Record = dict[str, Any]


class Runner(Protocol):
    def before(self, frame: Record) -> None: ...
    def after(self, frame: Record) -> Record: ...
    def cancel(self) -> None: ...


class Jobs(Protocol):
    def command(self, req: Record) -> Record: ...


class Missions(Protocol):
    learned: bool

    @property
    def jobs(self) -> Jobs | None: ...

    engines: tuple[str, ...]

    def plan(self, text: str, domain: str, engine: str, frame: Record) -> list[Record]: ...
    def start(self, episode: object, frame: Record, preview: Record) -> Runner: ...
