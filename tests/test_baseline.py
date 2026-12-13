import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from robotics_viz import record


def test_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RERUN_STRICT", "1")
    path = tmp_path / "scene.rrd"
    with record(path) as rec:
        rec.time(0.0)
        rec.pose("camera", np.eye(4))
        rec.points("map", np.zeros((1, 3)), (255, 100, 1))
        rec.scalar("age", 0.0)
    subprocess.run(
        [str(Path(sys.executable).with_name("rerun")), "rrd", "verify", str(path)], check=True
    )
    with pytest.raises(FileExistsError):
        with record(path):
            pass
