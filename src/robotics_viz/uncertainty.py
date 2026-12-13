"""Geometry for Gaussian marginals in an XY plane, independent of Rerun."""

from math import atan2, cos, isfinite, log1p, pi, sin, sqrt, tau
from statistics import NormalDist

import numpy as np

_SEGMENTS = 64
_THETA = np.linspace(0, tau, _SEGMENTS + 1)
_CIRCLE = np.stack((np.cos(_THETA), np.sin(_THETA)))
_CIRCLE[:, -1] = _CIRCLE[:, 0]


def _finite(values: np.ndarray) -> np.ndarray:
    values = np.asarray(values)
    if values.dtype.kind not in "iuf" or not np.isfinite(values).all():
        raise ValueError("Expected finite real numbers")
    return values.astype(np.float64, copy=False)


def _interval(level: float) -> float:
    if not 0 < level < 1:
        raise ValueError("Expected 0 < level < 1")
    # Use the lower tail so a level just below one cannot round the CDF to one.
    return -NormalDist().inv_cdf((1.0 - level) / 2.0)


def _lift(xy: np.ndarray, z: float) -> np.ndarray:
    xyz = np.empty((*xy.shape[:-1], 3), dtype=np.float64)
    xyz[..., :2] = xy
    xyz[..., 2] = z
    if not np.isfinite(xyz).all() or (np.abs(xyz) > np.finfo(np.float32).max).any():
        raise ValueError("Rerun requires finite float32 coordinates")
    return xyz.astype(np.float32)


def ellipse_lines(
    centers: np.ndarray, covariances: np.ndarray, *, level: float, z: float
) -> np.ndarray:
    """Return one closed (65, 3) strip per position marginal."""
    centers = _finite(centers)
    covariances = _finite(covariances)
    if centers.ndim != 2 or centers.shape[1] != 2:
        raise ValueError("Expected centers of shape (N, 2)")
    if covariances.shape != (len(centers), 2, 2):
        raise ValueError("Expected covariances of shape (N, 2, 2)")
    if not isfinite(z):
        raise ValueError("Expected finite z")
    one_dim = _interval(level)

    # Normalize each covariance separately to check relative error across scales.
    scale = np.abs(covariances).max(axis=(1, 2))
    scaled = covariances / np.where(scale == 0, 1, scale)[:, None, None]
    if np.any(np.abs(scaled[:, 0, 1] - scaled[:, 1, 0]) > 1e-10):
        raise ValueError("Covariances must be symmetric")
    eigenvalues, axes = np.linalg.eigh((scaled + scaled.transpose(0, 2, 1)) / 2)
    if np.any(eigenvalues < -1e-10):
        raise ValueError("Covariances must be positive semidefinite")
    # The chi-square quantile for two degrees of freedom has a closed form.
    # A singular Gaussian instead has support on a line or a single point.
    two_dim = sqrt(-2.0 * log1p(-level))
    eigenvalues[eigenvalues <= 1e-14] = 0
    radius = np.where(eigenvalues[:, 0] == 0, one_dim, two_dim)
    lengths = np.sqrt(eigenvalues) * (np.sqrt(scale) * radius)[:, None]
    offsets = (axes * lengths[:, None, :]) @ _CIRCLE
    return _lift(centers[:, None, :] + offsets.transpose(0, 2, 1), z)


def heading_lines(
    pose: np.ndarray, variance: float, *, length: float, level: float, z: float
) -> np.ndarray:
    """Draw the marginal yaw interval and the mean ray as one planar strip."""
    pose = _finite(pose)
    if pose.shape != (3,):
        raise ValueError("Expected pose [x, y, yaw]")
    if not isfinite(variance) or variance < 0:
        raise ValueError("Expected nonnegative finite yaw variance")
    if not isfinite(length) or length <= 0:
        raise ValueError("Expected positive finite length")
    half_angle = min(pi, _interval(level) * sqrt(variance))
    yaw = atan2(sin(pose[2]), cos(pose[2]))
    angles = np.linspace(yaw - half_angle, yaw + half_angle, _SEGMENTS + 1)
    arc = pose[:2] + length * np.column_stack((np.cos(angles), np.sin(angles)))
    strip = np.vstack((pose[:2], arc, pose[:2], arc[_SEGMENTS // 2]))
    return _lift(strip[None, :, :], z)
