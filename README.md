# robotics-viz

Rerun recordings and robot telemetry visualization.

## Initial scope

Record poses, points, lines and scalars with the record context manager. Use seconds on the elapsed timeline and Z-up world coordinates. Inspect files with uv run rerun reports/scene.rrd. No display is needed to write or verify a file.

Extracted from johnhenning/slam-lab at 4ffd9d6 under its MIT license.

## Development

```sh
uv sync --locked
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
uv run --no-sync pyrefly check
uv run --no-sync pytest -q
uv build --wheel
```

Import `robotics_viz` from Python 3.12. See [the executable examples](tests/test_baseline.py).
The [integration project](https://github.com/johnhenning/robotics-lab) coordinates
the stack. Keep the package usable without sibling checkouts. Research use only.
