"""Preview, authorize and replay simulated missions without any model dependency."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest

from robotics_viz.missions import Record
from robotics_viz.studio import Library, Session


class Fixture:
    def __init__(self, mode: str, seed: int) -> None:
        self.mode = mode
        self.i = -1

    def step(self) -> Record:
        self.i += 1
        frame: Record = dict(tick=self.i, t=self.i / 30, dt=1 / 30, done=None)
        if self.mode == "grasp":
            frame.update(
                grasp=dict(camera={"image": ""}, status="idle", joints=[[0, 0, 0]] * 5),
                backend="mujoco",
                limit=590,
                decision="idle",
                ms=0.2,
            )
        return frame

    def close(self) -> None:
        pass


class Planner:
    learned = False
    jobs = None
    engines: tuple[str, ...] = ("local",)
    calls = 0
    cancelled = False

    def __init__(self) -> None:
        self.arrived = Event()
        self.wait = Event()

    def plan(self, text: str, domain: str, engine: str, frame: Record) -> list[Record]:
        assert domain == "grasp"
        self.calls += 1
        if text == "slow":
            self.arrived.set()
            assert self.wait.wait(5)
        if text == "error":
            raise ValueError("No match")
        return [{"label": "Home"}]

    def start(self, episode: object, frame: Record, preview: Record) -> "Planner":
        assert preview["steps"] == [{"label": "Home"}]
        return self

    def before(self, frame: Record) -> None:
        pass

    def after(self, frame: Record) -> Record:
        return dict(status="running" if frame["tick"] % 2 else "complete", steps=["Home"], index=0)

    def cancel(self) -> None:
        self.cancelled = True


def session(tmp_path: Path, service: Planner) -> Session:
    s = Session(
        Fixture, Library(tmp_path), {"Mac mini": lambda m, i, o: Fixture(m, i)}, missions=service
    )
    assert not s.state()["instructions"]
    with pytest.raises(ValueError):
        s.reset("grasp", 41, options={"policy": "learned"})
    s.reset("grasp", 41)
    return s


def test_preview_review_and_cancel(tmp_path: Path) -> None:
    planner = Planner()
    s = session(tmp_path, planner)
    req: Record = dict(generation=s.generation, tick=0, text="Return home", op="plan")
    for bad in [dict(text="x" * 241), dict(tick=1), dict(engine="unsafe"), dict(text="x\ny")]:
        with pytest.raises(ValueError):
            s.command(req | bad)
    assert planner.calls == 0
    assert s.command(req | {"text": "error"}) == {"error": "No match"}
    first = s.command(req)
    assert len(s.frames) == 1 and not s.running
    preview = s.command(req)
    with pytest.raises(ValueError):
        s.command(dict(first, op="execute"))
    preview["steps"].clear()
    run = dict(preview, op="execute")
    assert s.command(run)["executing"]
    with pytest.raises(ValueError):
        s.command(run)
    s.advance()
    pause = {"op": "pause", "generation": s.generation}
    assert s.command(pause)["executing"]
    with pytest.raises(ValueError):
        s.command(dict(pause, op="intervene", command="east"))
    original = s.frames[-1]
    assert s.command(dict(pause, op="cancel"))["frame"]["mission"]["status"] == "cancelled"
    assert planner.cancelled and original["mission"]["status"] == "running"
    assert not s.running and s.runner is None
    with pytest.raises(ValueError):
        s.command(run)
    fresh = s.command(dict(req, tick=1))
    s.command(dict(fresh, op="execute"))
    s.advance()
    assert not s.running and s.frames[-1]["mission"]["status"] == "complete"
    saved = s.command(dict(pause, op="save"))
    assert s.library.read(saved["id"])["frames"][-1]["mission"]["steps"] == ["Home"]


def test_planning_does_not_block_clock(tmp_path: Path) -> None:
    p = Planner()
    s = session(tmp_path, p)
    req: Record = dict(generation=s.generation, tick=0, text="slow", op="plan")
    with ThreadPoolExecutor(1) as pool:
        work = pool.submit(s.command, req)
        try:
            assert p.arrived.wait(2)
            assert "error" in s.command(req)
            assert s.command(dict(req, op="step"))["frame"]["tick"] == 1
        finally:
            p.wait.set()
        with pytest.raises(ValueError, match="changed"):
            work.result()
    assert s.preview is None and not s.running
