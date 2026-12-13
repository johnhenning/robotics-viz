"""Streaming Rerun sink for time-stamped robot telemetry."""

from collections.abc import Iterator
from contextlib import contextmanager
from importlib import import_module
from pathlib import Path

import numpy as np


class Recording:
    def __init__(self, path: Path) -> None:
        self.rr = import_module("rerun")
        self.stream = self.rr.RecordingStream("robotics-lab")
        self.stream.save(path)
        self.stream.log("world", self.rr.ViewCoordinates.RIGHT_HAND_Z_UP, static=True)

    def time(self, seconds: float) -> None:
        if not np.isfinite(seconds):
            raise ValueError("Expected finite seconds")
        self.stream.set_time("elapsed", duration=float(seconds))

    def points(
        self,
        name: str,
        xyz: np.ndarray,
        color: tuple[int, int, int],
        radius: float = 0.025,
        *,
        static: bool = False,
    ) -> None:
        self.stream.log(
            "world/" + name, self.rr.Points3D(xyz, colors=[color], radii=radius), static=static
        )

    def lines(
        self,
        name: str,
        lines: np.ndarray,
        radii: np.ndarray | float,
        color: tuple[int, int, int],
        *,
        static: bool = False,
    ) -> None:
        self.stream.log(
            "world/" + name, self.rr.LineStrips3D(lines, colors=[color], radii=radii), static=static
        )

    def pose(self, name: str, matrix: np.ndarray) -> None:
        self.stream.log(
            "world/" + name,
            self.rr.Transform3D(translation=matrix[:3, 3], mat3x3=matrix[:3, :3], axis_length=0.1),
        )

    def scalar(self, name: str, value: float) -> None:
        self.stream.log(name, self.rr.Scalars(value))


@contextmanager
def record(path: Path) -> Iterator[Recording]:
    """Never overwrite another trial. Disconnect even on a policy exception."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(exist_ok=False)
    sink = Recording(path)
    try:
        yield sink
    finally:
        sink.stream.disconnect()
