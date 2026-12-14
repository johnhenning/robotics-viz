"""Compare timed 3D polyline simplification at a fixed rendering budget."""

import json
from functools import partial
from heapq import heappop, heappush
from typing import Any

import numpy as np
from robolab_methods import Method, serve


def _trajectory(seed: int, samples: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    a, b, c = rng.uniform(0, 2 * np.pi, 3)
    t = np.linspace(0, 2 * np.pi, samples)
    u = t + 0.8 * np.sin(t + a)
    return np.column_stack((2 * np.cos(u), np.sin(2 * u + b), 1 + 0.4 * np.sin(3 * u + c)))


def _arc_length(path: np.ndarray, vertices: int) -> list[int]:
    distances = np.r_[0, np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))]
    ids = [0]
    for i, target in enumerate(np.linspace(0, distances[-1], vertices)[1:-1], start=1):
        j = int(np.searchsorted(distances, target))
        nearest = j - int(target - distances[j - 1] < distances[j] - target)
        # Reserve one distinct source sample per remaining vertex.
        ids.append(max(ids[-1] + 1, min(nearest, len(path) - vertices + i)))
    return [*ids, len(path) - 1]


def _adaptive(path: np.ndarray, vertices: int) -> list[int]:
    """Split the highest-error interval first, interpolating in source time."""
    heap: list[tuple[float, int, int, int]] = []

    def enqueue(start: int, end: int) -> None:
        if end - start < 2:
            return
        fraction = np.arange(1, end - start)[:, None] / (end - start)
        chord = path[start] + fraction * (path[end] - path[start])
        error = np.linalg.norm(chord - path[start + 1 : end], axis=1)
        worst = int(error.argmax())
        heappush(heap, (-float(error[worst]), start, start + 1 + worst, end))

    ids = [0, len(path) - 1]
    enqueue(*ids)
    while len(ids) < vertices:
        _, start, split, end = heappop(heap)
        ids.append(split)
        enqueue(start, split)
        enqueue(split, end)
    return sorted(ids)


def _run(seed: int, config: dict[str, Any], *, method: str) -> dict[str, Any]:
    if config.keys() - {"samples", "vertices"}:
        raise ValueError("Expected only samples and vertices")
    samples = config.get("samples", 360)
    if type(samples) is not int or not 8 <= samples <= 4096:
        raise ValueError("samples must be an integer in [8, 4096]")
    vertices = config.get("vertices", min(32, samples))
    if type(vertices) is not int or not 2 <= vertices <= min(samples, 256):
        raise ValueError("vertices must be an integer in [2, min(samples, 256)]")

    path = _trajectory(seed, samples)
    if method == "adaptive":
        ids = _adaptive(path, vertices)
    elif method == "arc-length":
        ids = _arc_length(path, vertices)
    else:
        ids = np.linspace(0, samples - 1, vertices).round().astype(int).tolist()
    reduced = path[ids]
    rebuilt = np.column_stack([np.interp(np.arange(samples), ids, axis) for axis in reduced.T])
    error = np.linalg.norm(rebuilt - path, axis=1)
    payload = {"indices": ids, "geometry": reduced.tolist(), "fps": 30}
    return {
        **payload,
        "metrics": {
            "samples": samples,
            "vertices": vertices,
            "payload_bytes": len(json.dumps(payload, separators=(",", ":")).encode()),
            "rmse_m": float(np.sqrt(np.mean(error**2))),
            "max_error_m": float(error.max()),
        },
    }


def methods() -> list[Method]:
    return [
        Method("uniform", "Uniform time intervals", partial(_run, method="uniform")),
        Method(
            "arc-length", "Approximately equal travel distances", partial(_run, method="arc-length")
        ),
        Method(
            "adaptive",
            "Split at the largest timed reconstruction error",
            partial(_run, method="adaptive"),
        ),
    ]


def main() -> None:
    serve("robotics-viz", methods())
