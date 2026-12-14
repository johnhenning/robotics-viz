from pathlib import Path
from tempfile import mkdtemp

import numpy as np

from robotics_viz import record


def main() -> None:
    Path("reports").mkdir(exist_ok=True)
    output = Path(mkdtemp(dir="reports")) / "uncertainty.rrd"
    pose = np.array([1.0, 0.5, 0.3])  # x, y, yaw in radians
    cov = np.array([[0.04, 0.01], [0.01, 0.02]])
    color = (80, 200, 240)
    with record(output) as scene:
        scene.time(0.0)
        scene.ellipses("robot/xy", pose[None, :2], cov[None], color)
        scene.heading("robot/yaw", pose, 0.04, color, length=0.8, z=0.02)
        scene.ellipses("tracks/xy", np.array([[2.0, 3.0]]), cov[None], (240, 150, 60))
        scene.time(0.1)
        scene.ellipses("tracks/xy", np.empty((0, 2)), np.empty((0, 2, 2)), color)
        scene.clear("robot/yaw")
    print(output)


if __name__ == "__main__":
    main()
