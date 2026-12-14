"""Streaming Rerun sink for time-stamped robot telemetry."""

from collections.abc import Generator
from contextlib import contextmanager
from importlib import import_module
from pathlib import Path

import numpy as np

from .uncertainty import ellipse_lines, heading_lines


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

    def clear(self, name: str) -> None:
        """Remove one temporal world entity, preserving its children."""
        self.stream.log("world/" + name, self.rr.Clear(recursive=False))

    def ellipses(
        self,
        name: str,
        centers: np.ndarray,
        covariances: np.ndarray,
        color: tuple[int, int, int],
        *,
        level: float = 0.95,
        z: float = 0.0,
    ) -> None:
        """Replace the XY Gaussian contours at name, clearing an empty batch."""
        strips = ellipse_lines(centers, covariances, level=level, z=z)
        if len(strips):
            self.lines(name, strips, 0.008, color)
        else:
            self.clear(name)

    def heading(
        self,
        name: str,
        pose: np.ndarray,
        variance: float,
        color: tuple[int, int, int],
        *,
        length: float = 0.8,
        level: float = 0.95,
        z: float = 0.0,
    ) -> None:
        """Show a mean heading and a central yaw interval. Variance is in rad²."""
        strips = heading_lines(pose, variance, length=length, level=level, z=z)
        self.lines(name, strips, 0.008, color)

    def pose(self, name: str, matrix: np.ndarray) -> None:
        self.stream.log(
            "world/" + name,
            self.rr.Transform3D(translation=matrix[:3, 3], mat3x3=matrix[:3, :3]),
            self.rr.TransformAxes3D(axis_length=0.1),
        )

    def scalar(self, name: str, value: float) -> None:
        self.stream.log(name, self.rr.Scalars(value))


@contextmanager
def record(path: Path) -> Generator[Recording, None, None]:
    """Never overwrite another trial. Disconnect even on a policy exception."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(exist_ok=False)
    sink = Recording(path)
    try:
        yield sink
    finally:
        sink.stream.disconnect()
