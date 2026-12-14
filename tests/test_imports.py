"""Check the public namespace in a fresh process before any recording starts."""

import subprocess
import sys

import robotics_viz as viz
from robotics_viz import recording, uncertainty


def test_public_api() -> None:
    assert viz.Recording is recording.Recording
    assert viz.record is recording.record
    assert viz.ellipse_lines is uncertainty.ellipse_lines
    assert viz.heading_lines is uncertainty.heading_lines


def test_lazy_backend() -> None:
    subprocess.run([sys.executable, __file__], check=True)


if __name__ == "__main__":
    assert "rerun" not in sys.modules
