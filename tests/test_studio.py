import json
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread

import pytest

from robotics_viz.studio import Library, Record, Session, Target, server


class Fixture:
    def __init__(self, mode: str, seed: int) -> None:
        self.i = 0

    def step(self) -> Record:
        self.i += 1
        return {"tick": self.i - 1, "t": self.i / 30, "done": "goal" if self.i == 3 else None}

    def close(self) -> None:
        pass


def test_commands_and_snapshot(tmp_path: Path) -> None:
    s = Session(Fixture, Library(tmp_path))

    def control(op: str, **kwargs: object) -> Record:
        return s.command({"op": op, "generation": 1, **kwargs})

    control("start")
    with pytest.raises(ValueError):
        control("step")
    control("pause")
    assert control("speed", speed=0.5)["speed"] == 0.5
    with pytest.raises(ValueError):
        control("speed", speed=True)
    control("step")
    meta = control("save")
    assert control("step")["frame"]["done"] == "goal"
    assert len(s.library.read(meta["id"])["frames"]) == 2
    assert s.library.catalog() == [meta]
    with pytest.raises(FileNotFoundError):
        s.library.read("../else")
    with pytest.raises(ValueError):
        control("start")
    assert control("reset", mode="traffic", seed=10)["frame"]["tick"] == 0
    with pytest.raises(ValueError):
        control("start")


def test_loopback_and_proxy_guards(tmp_path: Path) -> None:
    session = Session(Fixture, Library(tmp_path))
    with server(session, 0, origin="https://robot.test:8443", login="owner") as http:
        worker = Thread(target=http.serve_forever)
        worker.start()
        try:

            def visit(path: str, post: bool = False, **headers: str) -> int:
                c = HTTPConnection("127.0.0.1", http.server_port, timeout=3)
                try:
                    c.request(
                        "POST" if post else "GET",
                        path,
                        json.dumps(dict(op="step", generation=1)) if post else None,
                        headers,
                    )
                    response = c.getresponse()
                    response.read()
                    return response.status
                finally:
                    c.close()

            assert visit("/api/state") == 200
            assert visit("/api/state", Host="other.test") == 403
            assert visit("/api/recordings/../../etc/passwd") == 404
            assert visit("/api/control", True) == 403
            req = {
                "Host": "robot.test:8443",
                "Tailscale-User-Login": "guest",
                "Content-Type": "application/json",
                "Origin": "https://robot.test:8443",
                "X-Simulation": "1",
            }
            assert visit("/api/state", **req) == 403
            req["Tailscale-User-Login"] = "owner"
            assert visit("/api/control", True, **req) == 200
            req["Origin"] = "https://other.test"
            assert visit("/api/control", True, **req) == 403
            assert session.frames[-1]["tick"] == 1
        finally:
            http.shutdown()
            worker.join()


def test_proxy_mount_stream_and_saved_run(tmp_path: Path) -> None:
    session = Session(Fixture, Library(tmp_path))
    url = "https://lab.test"
    with pytest.raises(ValueError):
        server(session, 0, origin=url)
    with pytest.raises(ValueError):
        server(session, 0, origin=url + "/../app", login="owner")
    with server(session, 0, origin=url + "/robolab", login="owner") as http:
        worker = Thread(target=http.serve_forever)
        worker.start()
        headers = {
            "Host": "lab.test",
            "Tailscale-User-Login": "owner",
            "X-Forwarded-For": "192.0.2.1",
            "Origin": url,
            "Content-Type": "application/json",
            "X-Simulation": "1",
        }

        def request(path: str, op: str = "") -> bytes:
            c = HTTPConnection("127.0.0.1", http.server_port, timeout=3)
            try:
                body = json.dumps(dict(op=op, generation=1)) if op else None
                c.request("POST" if op else "GET", path, body, headers)
                response = c.getresponse()
                assert response.status == 200
                return response.read()
            finally:
                c.close()

        stream = HTTPConnection("127.0.0.1", http.server_port, timeout=3)
        try:
            assert b'"/robolab/studio.js"' in request("/")
            assert b'"/robolab/studio.css"' in request("/")
            from robotics_viz.studio import PAGES

            assert len(PAGES) == 12
            for page in PAGES:
                assert request("/" + page) == request("/")
            assert b"EventSource" in request("/studio.js")
            assert b"@media" in request("/studio.css")
            stream.request("GET", "/api/live", headers=headers)
            response = stream.getresponse()
            assert response.getheader("Content-Type") == "text/event-stream"
            assert json.loads(response.readline()[6:])["frame"]["tick"] == 0
            assert response.readline() == b"\n"
            request("/api/control", "step")
            assert json.loads(response.readline()[6:])["frame"]["tick"] == 1
            meta = json.loads(request("/api/control", "save"))
            assert meta["count"] == 2
            assert json.loads(request("/api/recordings")) == [meta]
            assert len(json.loads(request("/api/recordings/" + meta["id"]))["frames"]) == 2
            response.close()
        finally:
            stream.close()
            http.shutdown()
            worker.join()


def test_selected_target_and_failure_recovery(tmp_path: Path) -> None:
    def worker(mode: str, seed: int, options: Record) -> Fixture:
        if seed == 5:
            raise TimeoutError
        return Fixture(mode, seed)

    session = Session(Fixture, Library(tmp_path), {"Local": worker, "Bench": worker})
    req = dict(op="reset", generation=1, mode="ant", seed=42, target="Bench")
    for key, value in [("target", "unknown"), ("options", {"policy": "test"}), ("mode", "unknown")]:
        with pytest.raises(ValueError):
            session.command({**req, key: value})
    with pytest.raises(TimeoutError):
        session.command({**req, "seed": 5})
    assert session.state()["target"] == "Local"
    assert session.command(req)["target"] == "Bench"
    meta = session.command(dict(op="save", generation=2))
    assert meta["source"] == "Bench" and meta["mode"] == "ant"
    assert meta["options"]["policy"] == "passive"


def test_preview_byte_ranges_and_allowlist(tmp_path: Path) -> None:
    session = Session(Fixture, Library(tmp_path / "runs"))
    media = tmp_path / "media"
    media.mkdir()
    (media / "pair.json").write_text('{"key":"pair"}')
    (media / "pair.mp4").write_bytes(b"0123456789")
    (media / "private.mp4").write_bytes(b"private")
    with server(session, 0, previews=media) as http:
        worker = Thread(target=http.serve_forever)
        worker.start()
        try:
            for name, span, status, data in [
                ("pair", "bytes=1-3", 206, b"123"),
                ("pair", "bytes=-2", 206, b"89"),
                ("pair", "bytes=9-", 206, b"9"),
                ("pair", "bytes=30-", 416, b""),
                ("private", "bytes=0-", 404, None),
            ]:
                c = HTTPConnection("127.0.0.1", http.server_port, timeout=3)
                try:
                    c.request("GET", "/api/datasets/" + name, headers={"Range": span})
                    response = c.getresponse()
                    assert response.status == status
                    if data is not None:
                        assert response.read() == data
                finally:
                    c.close()
        finally:
            http.shutdown()
            worker.join()


def test_run_identity_and_local_config(tmp_path: Path) -> None:
    from robotics_viz.studio import DEFAULTS

    session = Session(Fixture, Library(tmp_path), {"Mac mini": lambda m, s, o: Fixture(m, s)})
    run = session.state()["frame"]["run_id"]
    assert session.command(dict(op="step", generation=1))["frame"]["run_id"] == run
    assert session.command(dict(op="save", generation=1))["run_id"] == run
    for bad in [{"noise": True}, {"dropout": 2}, {"delay": -1}, {"obstacle": "invalid"}]:
        with pytest.raises(ValueError):
            session.reset("changed", 12, options={**DEFAULTS, **bad})
    session.reset("changed", 12, options={**DEFAULTS, "delay": 3})
    assert session.state()["frame"]["run_id"] != run


def test_local_intervention_and_deadline(tmp_path: Path) -> None:
    class Editable(Fixture):
        def intervene(self, command: str) -> None:
            if command != "east":
                raise ValueError
            self.command = command

    session = Session(Editable, Library(tmp_path))
    cmd = dict(op="intervene", command="east", generation=1)
    with pytest.raises(ValueError):
        session.command({**cmd, "command": "other"})
    session.command(dict(op="start", generation=1))
    with pytest.raises(ValueError):
        session.command(cmd)
    session.command(dict(op="pause", generation=1))
    frame = session.command(cmd)["frame"]
    assert frame["tick"] == 1 and "missed" not in frame
    session.advance(0.0)
    assert session.frames[-1]["missed"]


@pytest.mark.parametrize("op,command", [("step", ""), ("intervene", "east"), ("intervene", "fail")])
def test_manual_worker_failure_wakes_waiters(tmp_path: Path, op: str, command: str) -> None:
    from threading import Event

    class Failing(Fixture):
        def intervene(self, change: str) -> None:
            if change == "fail":
                raise TimeoutError
            if change != "east":
                raise ValueError

        def step(self) -> Record:
            if self.i:
                raise ValueError("Worker failed during step")
            return super().step()

    session = Session(Failing, Library(tmp_path))
    with pytest.raises(ValueError):
        session.command(dict(op="intervene", generation=1, command="invalid"))
    assert not session.error and session.sequence == 0
    ready = Event()
    messages = []

    def listen() -> None:
        with session.lock:
            ready.set()
            if session.lock.wait(timeout=2):
                messages.append(session.state())

    listener = Thread(target=listen)
    listener.start()
    assert ready.wait(timeout=2)
    with pytest.raises(TimeoutError if command == "fail" else ValueError):
        session.command(dict(op=op, generation=1, command=command))
    listener.join(timeout=3)
    assert messages == [session.state()]
    assert session.sequence == 1 and session.error and not session.running
    assert len(session.frames) == 1
    with pytest.raises(ValueError):
        session.command(dict(op="step", generation=1))
    assert session.sequence == 1
    reset = session.command(dict(op="reset", mode="traffic", seed=1, generation=1))
    assert reset["sequence"] == 2 and not reset["error"]


def test_clock_worker_failure_publishes_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Failing(Fixture):
        def step(self) -> Record:
            if self.i:
                raise TimeoutError
            return super().step()

    session = Session(Failing, Library(tmp_path))
    session.command(dict(op="start", generation=1))

    def stop_when_idle(predicate: object) -> None:
        raise StopIteration

    monkeypatch.setattr(session.lock, "wait_for", stop_when_idle)
    with pytest.raises(StopIteration):
        session.clock()
    assert session.error and not session.running and session.sequence == 2


def test_legacy_factory_rejects_ignored_options(tmp_path: Path) -> None:
    from robotics_viz.studio import DEFAULTS

    session = Session(Fixture, Library(tmp_path))
    for change in ({"controller": "mpc"}, {"dropout": 1}, {"goal": 1.4}):
        with pytest.raises(ValueError, match="factory"):
            session.reset("changed", 9, options={**DEFAULTS, **change})
    assert session.generation == 1 and session.options == DEFAULTS
    session.reset("changed", 9, options=DEFAULTS)
    assert session.generation == 2


def test_catalog_refresh_and_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lib = Library(tmp_path)
    item = lib.save("original", 1, [dict(t=0)], "local", {"goal": 1})
    path = tmp_path / (item["id"] + ".json")
    rows = lib.catalog()
    rows[0]["options"]["goal"] = 2
    with monkeypatch.context() as patch:
        patch.setattr(lib, "read", lambda key: pytest.fail("Unchanged file decoded"))
        assert lib.catalog() == [item]
    new = tmp_path / "incoming"
    item["seed"] = 2
    new.write_text(json.dumps({"meta": item}))
    new.replace(path)
    assert lib.catalog() == [item]
    path.rename(new)
    assert lib.catalog() == []
    path.symlink_to(new)
    assert lib.catalog() == []


def test_trained_policies_require_capable_humanoid_target(tmp_path: Path) -> None:
    from robotics_viz.studio import DEFAULTS

    class Actor(Fixture):
        def step(self) -> Record:
            return {**super().step(), "actor_sha256": "test", "decision": "tqc"}

    session = Session(
        Fixture,
        Library(tmp_path),
        {
            "Local": lambda mode, seed, opts: Actor(mode, seed),
            "Old": lambda mode, seed, opts: Fixture(mode, seed),
        },
        policies=["tqc", "unknown"],
    )
    assert session.state()["policies"] == ["tqc"]
    options = {**DEFAULTS, "policy": "tqc"}
    for invalid in ("crossing", "ant", "swimmer"):
        with pytest.raises(ValueError):
            session.reset(invalid, 42, "Local", options)
    with pytest.raises(ValueError):
        session.reset("humanoid", 42, "Local", {**DEFAULTS, "policy": "ppo"})
    with pytest.raises(RuntimeError):
        session.reset("humanoid", 42, "Old", options)
    assert session.generation == 1
    session.reset("humanoid", 42, "Local", options)
    meta = session.command(dict(op="save", generation=2))
    assert meta["options"]["policy"] == "tqc"


def test_cloud_allowlist(tmp_path: Path) -> None:
    session = Session(Fixture, Library(tmp_path / "runs"))
    (tmp_path / "seq.json").write_text('{"key":"seq","count":2}')
    (tmp_path / "seq.mp4").write_bytes(b"test")
    folder = tmp_path / "seq.cloud"
    folder.mkdir()
    payload = b"RDC1" + bytes(20) + bytes(9)
    (folder / "0.bin").write_bytes(payload)
    (folder / "1.bin").symlink_to(folder / "0.bin")
    with server(session, 0, previews=tmp_path) as http:
        thread = Thread(target=http.serve_forever)
        thread.start()
        try:
            for name, status in [
                ("seq/0", 200),
                ("seq/1", 404),
                ("seq/2", 404),
                ("seq/../0", 404),
                ("other/0", 404),
            ]:
                connection = HTTPConnection("127.0.0.1", http.server_port, timeout=3)
                connection.request("GET", "/api/clouds/" + name)
                response = connection.getresponse()
                assert response.status == status
                if status == 200:
                    assert response.read() == payload
                connection.close()
        finally:
            http.shutdown()
            thread.join()


def test_require_support_for_interaction_mode(tmp_path: Path) -> None:
    from robotics_viz.studio import DEFAULTS

    s = Session(Fixture, Library(tmp_path), {"Mac mini": lambda m, t, o: Fixture(m, t)})
    legacy = {k: v for k, v in DEFAULTS.items() if k != "guidance"}
    s.reset("original", 1, options=legacy)
    assert s.options["guidance"] == "local"
    with pytest.raises(RuntimeError):
        s.reset("crossing", 1, options={**legacy, "guidance": "interactive"})
    with pytest.raises(ValueError):
        s.reset("ant", 1, options={**legacy, "guidance": "interactive"})
    assert s.mode == "original"


def test_workflow_validation(tmp_path: Path) -> None:
    from robotics_viz.studio import DEFAULTS

    class Worker(Fixture):
        def __init__(self, mode: str, seed: int, opts: Record) -> None:
            super().__init__(mode, seed)
            self.settings = opts

        def step(self) -> Record:
            frame = super().step()
            if "safety" in self.settings:
                frame.update(
                    applied=(0, 0),
                    reasoning="baseline",
                    agent=None,
                    safety=dict(
                        mode=self.settings["safety"],
                        velocity=[0, 0],
                        request=[0, 0],
                        reason="legacy",
                        requested_mps=0,
                        target_mps=0,
                        gap_m=None,
                        age_ns=0 if frame["tick"] == 0 else -1,
                        source="initial",
                    ),
                )
            return frame

    session = Session(
        Fixture, Library(tmp_path), {"Mac mini": Worker, "Testbench": Worker}, supervision=True
    )
    assert session.options == {**DEFAULTS, "safety": "supervised", "reasoning": "baseline"}
    config = session.options.copy()
    for bad in (
        {"safety": "unknown"},
        {"reasoning": "unknown"},
        {"reasoning": "model"},
        {"reasoning": "apple"},
        {"safety": "legacy", "reasoning": "agent"},
    ):
        with pytest.raises(ValueError):
            session.reset("crossing", 41, options={**config, **bad})
    with pytest.raises(RuntimeError):
        session.reset("crossing", 41, options={**config, "reasoning": "agent"})
    assert session.generation == 1
    for mode, target in (("ant", "Mac mini"), ("crossing", "Testbench")):
        with pytest.raises(ValueError):
            session.reset(mode, 41, target, config)
        session.reset(mode, 41, target)
        assert session.options == DEFAULTS
    session.reset("crossing", 41, "Mac mini", DEFAULTS)
    assert session.options == config
    session.reset("crossing", 41, options={**config, "safety": "legacy"})
    assert session.options["safety"] == "legacy"
    with pytest.raises(RuntimeError):
        session.advance()
    assert session.error and len(session.frames) == 1


def test_body_capabilities_and_confirmation(tmp_path: Path) -> None:
    from robotics_viz.studio import DEFAULTS

    class Worker(Fixture):
        def __init__(self, mode: str, seed: int, opts: Record) -> None:
            super().__init__(mode, seed)
            self.opts = opts

        def step(self) -> Record:
            frame = super().step()
            if "backend" in self.opts and self.i == 1:
                frame.update(backend=self.opts["backend"], decision=self.opts["policy"])
            return frame

    library = Library(tmp_path)
    targets: dict[str, Target] = {"Mac mini": Worker, "Testbench": Worker}
    with pytest.raises(ValueError):
        Session(Fixture, library, body_controls=True)
    legacy = Session(Fixture, library, targets)
    assert not legacy.state()["body_controls"]
    gait = dict(DEFAULTS, policy="gait")
    for opts in (gait, dict(DEFAULTS, backend="cpp")):
        with pytest.raises(ValueError):
            legacy.reset("ant", 41, options=opts)
    session = Session(Fixture, library, targets, body_controls=True)
    assert session.state()["body_controls"]
    for mode in ("ant", "swimmer", "humanoid"):
        session.reset(mode, 41, options=DEFAULTS)
        assert session.options["backend"] == "cpp"
    for mode in ("ant", "swimmer"):
        session.reset(mode, 41, options=dict(gait, backend="python"))
        assert session.frames[0]["decision"] == "gait"
        assert session.frames[0]["backend"] == "python"
        with pytest.raises(RuntimeError, match="confirm body"):
            session.advance()
        assert session.error and len(session.frames) == 1
    for mode, host, options in (
        ("humanoid", "Mac mini", gait),
        ("crossing", "Mac mini", gait),
        ("ant", "Testbench", gait),
        ("swimmer", "Testbench", dict(DEFAULTS, backend="python")),
        ("humanoid", "Mac mini", dict(DEFAULTS, backend="other")),
    ):
        with pytest.raises(ValueError):
            session.reset(mode, 41, host, options)
    session.reset("ant", 41, "Testbench")
    assert session.options == DEFAULTS
    session.targets["Mac mini"] = lambda mode, seed, options: Fixture(mode, seed)
    with pytest.raises(RuntimeError, match="confirm body"):
        session.reset("swimmer", 41, "Mac mini", gait)
    assert session.target == "Testbench"


def test_heading_availability_and_inherited_options(tmp_path: Path) -> None:
    from robotics_viz.studio import DEFAULTS

    class Local(Fixture):
        def __init__(self, mode: str, seed: int, options: Record) -> None:
            super().__init__(mode, seed)
            self.options = options

        def step(self) -> Record:
            return dict(
                super().step(),
                decision=self.options["policy"],
                backend=self.options.get("backend"),
            )

    library = Library(tmp_path)
    targets: dict[str, Target] = {"Mac mini": Local, "Testbench": Local}
    with pytest.raises(ValueError, match="requires body controls"):
        Session(Fixture, library, targets, heading_control=True)
    opts = dict(DEFAULTS, policy="heading")
    old = Session(Fixture, library, targets, body_controls=True)
    assert old.state()["heading_control"] is False
    with pytest.raises(ValueError, match="Invalid control signal"):
        old.reset("ant", 41, options=opts)

    session = Session(Fixture, library, targets, body_controls=True, heading_control=True)
    assert session.state()["heading_control"] is True
    session.reset("crossing", 42, options=dict(DEFAULTS, noise=0.03))
    session.reset("ant", 42)
    assert session.options == dict(DEFAULTS, backend="cpp")
    for mode, host in (
        ("humanoid", "Mac mini"),
        ("swimmer", "Mac mini"),
        ("crossing", "Mac mini"),
        ("ant", "Testbench"),
    ):
        session.reset("ant", 41, "Mac mini", dict(opts, backend="python"))
        generation = session.generation
        with pytest.raises(ValueError, match="Invalid control signal"):
            session.reset(mode, 42, host, opts)
        assert session.generation == generation and session.options["policy"] == "heading"
        session.reset(mode, 42, host)
        assert session.options["policy"] == "passive"
        if host == "Testbench" or mode == "crossing":
            assert "backend" not in session.options


def test_tqc_ramp_requires_local_support_and_base_policy(tmp_path: Path) -> None:
    from robotics_viz.studio import DEFAULTS

    class Local(Fixture):
        def __init__(self, mode: str, seed: int, options: Record) -> None:
            super().__init__(mode, seed)
            self.options = options

        def step(self) -> Record:
            return dict(
                super().step(),
                decision=self.options["policy"],
                backend=self.options.get("backend"),
                actor_sha256="verified" if self.options.get("backend") else None,
            )

    library = Library(tmp_path)
    targets: dict[str, Target] = {"Mac mini": Local, "Testbench": Local}
    policies = ["tqc", "tqc-ramp"]
    opts = dict(DEFAULTS, policy="tqc-ramp")
    for names, enabled in ((policies, False), (["tqc"], True), (["tqc-ramp"], True)):
        old = Session(Fixture, library, targets, names, body_controls=enabled)
        assert "tqc-ramp" not in old.state()["policies"]
        with pytest.raises(ValueError, match="Invalid control signal"):
            old.reset("humanoid", 41, options=opts)
    session = Session(Fixture, library, targets, policies, body_controls=True)
    assert session.state()["policies"] == policies
    for mode, host in (("ant", "Mac mini"), ("humanoid", "Testbench")):
        session.reset("humanoid", 41, "Mac mini", opts)
        assert session.options == dict(opts, backend="cpp")
        generation = session.generation
        with pytest.raises(ValueError, match="Invalid control signal"):
            session.reset(mode, 41, host, opts)
        assert session.generation == generation
        session.reset(mode, 41, host)
        assert session.options["policy"] == "passive"
