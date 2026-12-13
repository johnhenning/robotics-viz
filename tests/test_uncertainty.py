import subprocess
import sys
from math import pi
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

from robotics_viz import Recording, record
from robotics_viz.uncertainty import ellipse_lines, heading_lines


def test_ellipses_follow_covariance_axes_and_probability() -> None:
    centers = np.array([[1, 2], [0, -1]])
    cov = np.array([[[4.0, 1.5], [1.5, 1.0]], [[1, 0], [0, 2]]])
    strips = ellipse_lines(centers, cov, level=0.95, z=0.7)
    np.testing.assert_array_equal(strips[:, 0], strips[:, -1])
    np.testing.assert_allclose(strips[..., 2], 0.7)
    for strip, center, covariance in zip(strips, centers, cov, strict=True):
        d = strip[:, :2] - center
        squared = np.sum((d @ np.linalg.inv(covariance)) * d, axis=1)
        np.testing.assert_allclose(squared, 5.991464547, rtol=1e-6)


def test_singular_covariances_and_roundoff() -> None:
    cov = np.array([[[1, 1], [1, 1]], [[0, 0], [0, 0]], [[1, 0], [0, -1e-14]]])
    line, point, almost_line = ellipse_lines(np.zeros((3, 2)), cov, level=0.95, z=0)
    np.testing.assert_allclose(line[:, 0], line[:, 1])
    assert max(line[:, 0]) == pytest.approx(1.95996398454)
    np.testing.assert_array_equal(point, 0)
    np.testing.assert_array_equal(almost_line[:, 1], 0)


def test_heading_wraps_across_pi_and_includes_mean() -> None:
    pose = np.array([1.0, 2.0, pi])
    strip = heading_lines(pose, 0.04, length=2.0, level=0.95, z=1.0)[0]
    np.testing.assert_allclose(strip[[0, -2]], [[1, 2, 1], [1, 2, 1]])
    np.testing.assert_allclose(strip[-1], [-1, 2, 1])
    angles = pi + np.array([-1, 1]) * 1.95996398454 * 0.2
    expected = pose[:2] + 2 * np.column_stack((np.cos(angles), np.sin(angles)))
    np.testing.assert_allclose(strip[[1, -3], :2], expected, atol=1e-6)


def test_heading_zero_and_full_turn() -> None:
    line = heading_lines(np.zeros(3), 0, length=1, level=0.5, z=0)[0]
    np.testing.assert_array_equal(line[1:-2, 0], 1)
    np.testing.assert_array_equal(line[:, 1:], 0)
    circle = heading_lines(np.zeros(3), 100, length=1, level=0.95, z=0)[0, 1:-2]
    angles = np.unwrap(np.arctan2(circle[:, 1], circle[:, 0]))
    assert angles[-1] - angles[0] == pytest.approx(2 * pi)


@pytest.mark.parametrize(
    "cov",
    [
        np.zeros((2, 2)),
        np.zeros((2, 2, 2)),
        np.array([[[1, 1], [0, 1]]]),
        np.array([[[1, 2], [2, 1]]]) * 1e-18,
        np.array([[[np.nan, 0], [0, 1]]]),
        np.array([[[1j, 0], [0, 1]]]),
    ],
)
def test_invalid_covariance(cov: np.ndarray) -> None:
    with pytest.raises(ValueError):
        ellipse_lines(np.zeros((1, 2)), cov, level=0.95, z=0)


@pytest.mark.parametrize("level", [0.0, 1.0, -1.0, np.nan, np.inf])
def test_invalid_level(level: float) -> None:
    with pytest.raises(ValueError):
        ellipse_lines(np.zeros((1, 2)), np.eye(2)[None], level=level, z=0)
    with pytest.raises(ValueError):
        heading_lines(np.zeros(3), 1, level=level, length=1, z=0)


def test_invalid_geometry() -> None:
    for centers in (np.zeros(2), np.zeros((1, 3)), np.array([[1e50, 2]])):
        with pytest.raises(ValueError):
            ellipse_lines(centers, np.eye(2)[None], level=0.95, z=0)
    for pose in (np.zeros(2), np.array([0, 0, np.nan])):
        with pytest.raises(ValueError):
            heading_lines(pose, 0, length=1, level=0.95, z=0)
    for variance, length, z in ((-1, 1, 0), (np.inf, 1, 0), (0, 0, 0), (0, 1, np.nan)):
        with pytest.raises(ValueError):
            heading_lines(np.zeros(3), variance, length=length, level=0.95, z=z)


def test_empty_batch_clears_only_that_entity() -> None:
    rec = Recording.__new__(Recording)
    rec.stream = Mock()
    rec.rr = Mock()
    rec.ellipses("detections", np.empty((0, 2)), np.empty((0, 2, 2)), (1, 2, 3))
    rec.rr.Clear.assert_called_once_with(recursive=False)
    rec.stream.log.assert_called_once_with("world/detections", rec.rr.Clear.return_value)


def test_record_uncertainty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RERUN_STRICT", "1")
    path = tmp_path / "uncertainty.rrd"
    with record(path) as rec:
        for i, n in enumerate([2, 1, 0, 1]):
            rec.time(i * 0.1)
            rec.ellipses("detections", np.zeros((n, 2)), np.tile(np.eye(2), (n, 1, 1)), (255, 1, 2))
            if n:
                rec.heading("robot/yaw", np.zeros(3), 0.04, (200, 1, 2))
            else:
                rec.clear("robot/yaw")
    subprocess.run(
        [str(Path(sys.executable).with_name("rerun")), "rrd", "verify", str(path)], check=True
    )
