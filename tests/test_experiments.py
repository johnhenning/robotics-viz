import json
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from typing import Any

import pytest
from robolab_methods import Method

from robotics_viz.experiments import Experiments
from robotics_viz.studio import Library, Session, server


class Episode:
    def __init__(self, mode: str, seed: int) -> None:
        self.tick = 0

    def step(self) -> dict[str, Any]:
        return {"tick": self.tick, "t": 0, "done": None}

    def close(self) -> None:
        pass


def test_method_api(tmp_path: Path) -> None:
    method = Method("example", "Simulated", lambda seed, opts: {"metrics": {"value": seed}})
    trials = Experiments({"test": [method]})
    request = {"package": "test", "methods": ["example"], "seed": 41}
    for options in (
        {"plugin": "x:y"},
        {"config": "file"},
        {"methods": []},
        {"methods": ["example"] * 2},
        {"methods": ["unknown"]},
        {"package": "x"},
        {"seed": True},
    ):
        with pytest.raises(ValueError):
            trials.compare(request | options)
    session = Session(Episode, Library(tmp_path))
    with server(session, 0, experiments=trials) as http:
        worker = Thread(target=http.serve_forever)
        worker.start()
        try:
            conn = HTTPConnection("127.0.0.1", http.server_port, timeout=3)
            conn.request("GET", "/api/methods")
            assert json.load(conn.getresponse()) == trials.catalog()
            conn.request("POST", "/api/methods", json.dumps(request))
            assert conn.getresponse().status == 403
            headers = {
                "Origin": f"http://127.0.0.1:{http.server_port}",
                "X-Simulation": "1",
                "Content-Type": "application/json",
            }
            conn.request("POST", "/api/methods", json.dumps(request), headers)
            assert json.load(conn.getresponse())["runs"][0]["metrics"] == {"value": 41}
            conn.request("POST", "/api/methods", json.dumps(request | {"extra": True}), headers)
            assert conn.getresponse().status == 400
            conn.close()
            assert len(session.frames) == 1
        finally:
            http.shutdown()
            worker.join()
