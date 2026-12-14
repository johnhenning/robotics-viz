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
            bundle = request("/studio.js")
            assert bundle.startswith(b'"use strict";')
            assert bundle.index(b"function drawRoad(") < bundle.index(b"EventSource")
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


def test_body_trials_validate_scope_and_measurements(tmp_path: Path) -> None:
    from robotics_viz.studio import DEFAULTS

    override: Record = {}

    class Trial(Fixture):
        def __init__(self, mode: str, seed: int, options: Record) -> None:
            super().__init__(mode, seed)
            self.opts = options

        def step(self) -> Record:
            frame = super().step()
            frame.update(backend=self.opts.get("backend"), decision=self.opts["policy"])
            if "friction" in self.opts:
                impulse = self.opts.get("impulse_y", 0)
                frame.update(
                    actor_sha256="verified" if self.opts["policy"] == "tqc-soft" else None,
                    steps=(self.i - 1) * 40,
                    friction=self.opts["friction"],
                    payload=self.opts["payload"],
                    payload_kg=5 * self.opts["payload"],
                    impulse_y=impulse,
                    applied_y=impulse if self.i == 2 else 0,
                    control_rms=0.12,
                )
            frame.update(override)
            return frame

    library = Library(tmp_path)
    targets: dict[str, Target] = {"Mac mini": Trial, "Testbench": Trial}
    names = ["tqc", "tqc-soft", "tqc-ballast", "tqc-mirror"]
    soft = dict(DEFAULTS, policy="tqc-soft")
    stride = dict(DEFAULTS, policy="stride")
    with pytest.raises(ValueError, match="require body controls"):
        Session(Fixture, library, targets, body_trials=True)
    old = Session(Fixture, library, targets, names, body_controls=True)
    assert not old.state()["body_trials"]
    old.reset("ant", 41)
    assert old.options == dict(DEFAULTS, backend="cpp")
    for options in (stride, dict(DEFAULTS, friction=1)):
        with pytest.raises(ValueError):
            old.reset("ant", 41, options=options)
    for policies, enabled in (
        (names, False),
        (["tqc"], True),
        (["tqc-soft", "tqc-ballast", "tqc-mirror"], True),
    ):
        missing = Session(
            Fixture, library, targets, policies, body_controls=True, body_trials=enabled
        )
        assert not {"tqc-soft", "tqc-ballast", "tqc-mirror"}.intersection(missing.policies)
        with pytest.raises(ValueError):
            missing.reset("humanoid", 41, options=soft)

    session = Session(Fixture, library, targets, names, body_controls=True, body_trials=True)
    assert session.state()["body_trials"] and session.policies == names
    for effort in (0.1, 0.3, 0.6):
        requested = dict(stride, effort=effort)
        session.reset("ant", 41, options=requested)
        assert session.options == dict(requested, backend="cpp", friction=1, payload=0)
    for mode, host, changes in (
        ("swimmer", "Mac mini", {"payload": 0}),
        ("crossing", "Mac mini", {"friction": 1}),
        ("ant", "Testbench", {"friction": 1}),
        ("ant", "Testbench", stride),
        ("humanoid", "Testbench", soft),
        ("humanoid", "Testbench", {"policy": "tqc-mirror"}),
        ("humanoid", "Testbench", {"policy": "tqc-ballast"}),
        ("ant", "Mac mini", {"impulse_y": 0}),
        ("ant", "Mac mini", {"friction": True}),
        ("ant", "Mac mini", {"payload": False}),
        ("ant", "Mac mini", {"payload": 0.03}),
        ("ant", "Mac mini", {"friction": "0.4"}),
        ("humanoid", "Mac mini", {"impulse_y": -5}),
        ("humanoid", "Mac mini", stride),
    ):
        with pytest.raises(ValueError):
            session.reset(mode, 41, host, {**DEFAULTS, **changes})

    opts = dict(soft, backend="python", friction=0.7, payload=0.1, impulse_y=-15)
    session.reset("humanoid", 41, options=opts)
    assert session.options == opts
    generation = session.generation
    for key, bad in (
        ("friction", 1),
        ("payload", 0.05),
        ("payload_kg", 0),
        ("impulse_y", 0),
        ("applied_y", -15),
        ("control_rms", float("nan")),
        ("control_rms", -1),
        ("steps", None),
        ("actor_sha256", None),
    ):
        override[key] = bad
        with pytest.raises(RuntimeError):
            session.reset("humanoid", 41, options=opts)
        override.clear()
        assert session.generation == generation
    session.advance()
    assert session.frames[-1]["applied_y"] == -15
    override["applied_y"] = -15
    with pytest.raises(RuntimeError, match="trial"):
        session.advance()
    assert session.error and len(session.frames) == 2
    override.clear()
    session.reset("ant", 42)
    assert session.options == dict(DEFAULTS, backend="python", friction=0.7, payload=0.1)
    session.reset("swimmer", 42)
    assert session.options == dict(DEFAULTS, backend="python")
    session.reset("humanoid", 42)
    assert session.options == dict(DEFAULTS, backend="python", friction=1, payload=0, impulse_y=0)
    session.reset("humanoid", 42, "Testbench")
    assert session.options == DEFAULTS


def test_local_locomotion_requires_supported_worker(tmp_path: Path) -> None:
    from robotics_viz.studio import DEFAULTS

    estimate: float | None = None

    class Worker(Fixture):
        def __init__(self, mode: str, seed: int, options: Record) -> None:
            super().__init__(mode, seed)
            self.opts = options

        def step(self) -> Record:
            return dict(
                super().step(),
                backend=self.opts.get("backend"),
                decision=self.opts["policy"],
                actor_sha256="verified",
                steps=0,
                friction=1,
                payload=self.opts.get("payload", 0),
                payload_kg=6 * self.opts.get("payload", 0),
                estimated_payload=estimate,
                impulse_y=self.opts.get("impulse_y", 0),
                applied_y=0,
                control_rms=0,
            )

    library = Library(tmp_path)
    targets: dict[str, Target] = {"Mac mini": Worker, "Testbench": Worker}
    sprint = dict(DEFAULTS, policy="sprint")
    track = dict(DEFAULTS, policy="tqc-track")
    load = dict(DEFAULTS, policy="tqc-load")
    names = ["tqc", "tqc-track", "tqc-load"]
    with pytest.raises(ValueError, match="requires body trials"):
        Session(Fixture, library, targets, body_controls=True, locomotion=True)

    def session(actors: list[str], enabled: bool) -> Session:
        return Session(
            Fixture,
            library,
            targets,
            actors,
            body_controls=True,
            body_trials=True,
            locomotion=enabled,
        )

    old = session(names, False)
    assert not old.state()["locomotion"]
    for options in (sprint, dict(DEFAULTS, effort=0.8)):
        with pytest.raises(ValueError):
            old.reset("ant", 41, options=options)
    for payload in (0.125, 0.15):
        with pytest.raises(ValueError):
            old.reset("humanoid", 41, options=dict(DEFAULTS, payload=payload))
    for unsupported in (old, session(["tqc"], True), session(names[1:], True)):
        for option in (track, load):
            assert option["policy"] not in unsupported.state()["policies"]
            with pytest.raises(ValueError):
                unsupported.reset("humanoid", 41, options=option)
    assert session(["tqc", "tqc-load"], True).policies == ["tqc", "tqc-load"]

    live = session(names, True)
    assert live.state()["locomotion"] and live.state()["policies"] == names
    for policy in ("passive", "stride", "sprint"):
        for effort in (0.1, 0.3, 0.6, 0.8):
            live.reset("ant", 41, options=dict(DEFAULTS, policy=policy, effort=effort))
            assert live.options["effort"] == effort and live.frames[0]["decision"] == policy
    generation = live.generation
    for mode, host, opts in (
        ("ant", "Testbench", sprint),
        ("ant", "Testbench", dict(DEFAULTS, effort=0.8)),
        ("ant", "Mac mini", track),
        ("ant", "Mac mini", load),
        ("ant", "Mac mini", dict(sprint, payload=0.125)),
        ("ant", "Mac mini", dict(DEFAULTS, payload=0.15)),
        ("ant", "Mac mini", dict(sprint, effort=1)),
        ("humanoid", "Testbench", track),
        ("humanoid", "Testbench", load),
        ("humanoid", "Mac mini", dict(load, payload=0.14)),
        ("humanoid", "Mac mini", sprint),
        ("humanoid", "Mac mini", dict(track, effort=0.8)),
        ("swimmer", "Mac mini", dict(DEFAULTS, effort=0.8)),
        ("crossing", "Mac mini", dict(DEFAULTS, effort=0.8)),
    ):
        with pytest.raises(ValueError):
            live.reset(mode, 41, host, opts)
        assert live.generation == generation
    live.reset("humanoid", 41)
    assert live.options["policy"] == "passive" and live.options["effort"] == DEFAULTS["effort"]
    live.reset("humanoid", 42, options=dict(track, backend="python", impulse_y=-15))
    assert live.frames[0]["decision"] == "tqc-track" and live.frames[0]["backend"] == "python"
    live.reset("humanoid", 43, "Testbench")
    assert live.options == DEFAULTS
    for policy in ("passive", *names):
        for payload in (0.125, 0.15):
            live.reset("humanoid", 44, "Mac mini", dict(DEFAULTS, policy=policy, payload=payload))
            assert live.options["payload"] == payload
    estimate = 0.148
    live.advance()
    assert live.frames[-1]["estimated_payload"] == estimate
    estimate = float("nan")
    with pytest.raises(RuntimeError, match="trial measurements"):
        live.advance()
    estimate = None
    live.reset("ant", 45)
    assert live.options["payload"] == 0 and live.options["policy"] == "passive"


def test_disturbance_timing_and_offset(tmp_path: Path) -> None:
    from robotics_viz.studio import DEFAULTS

    overrides: Record = {}

    class Runner(Fixture):
        def __init__(self, mode: str, seed: int, opts: Record) -> None:
            super().__init__(mode, seed)
            self.opts = opts

        def step(self) -> Record:
            f = super().step()
            if "backend" in self.opts:
                f.update(
                    self.opts,
                    decision=self.opts["policy"],
                    steps=[0, 54, 56][f["tick"]],
                    control_rms=0.1,
                    applied_y=-15 if f["tick"] == 2 else 0,
                    payload_kg=4.2,
                )
                f.update(overrides)
            return f

    lib = Library(tmp_path)
    targets: dict[str, Target] = {"Mac mini": Runner, "Testbench": Runner}
    settings = dict(DEFAULTS, payload=0.1, payload_offset_m=0.05, impulse_step=55, impulse_y=-15)
    legacy = Session(Fixture, lib, targets, body_controls=True, body_trials=True)
    assert not legacy.state()["disturbances"]
    with pytest.raises(ValueError):
        legacy.reset("humanoid", 41, options=settings)
    s = Session(Fixture, lib, targets, body_controls=True, body_trials=True, disturbances=True)
    for mode, host, changes in (
        ("ant", "Mac mini", {}),
        ("humanoid", "Testbench", {}),
        ("humanoid", "Mac mini", {"payload": 0}),
        ("humanoid", "Mac mini", {"impulse_y": 0}),
        ("humanoid", "Mac mini", {"payload_offset_m": 0.06}),
        ("humanoid", "Mac mini", {"payload_offset_m": float("nan")}),
        ("humanoid", "Mac mini", {"impulse_step": True}),
        ("humanoid", "Mac mini", {"impulse_step": 81}),
        ("humanoid", "Mac mini", {"policy": "tqc-identify"}),
    ):
        with pytest.raises(ValueError):
            s.reset(mode, 41, host, settings | changes)
    for key, value in (
        ("payload_offset_m", 0),
        ("impulse_step", 40),
        ("identified_offset_m", float("inf")),
    ):
        overrides[key] = value
        with pytest.raises(RuntimeError):
            s.reset("humanoid", 41, options=settings)
        overrides.clear()
    s.reset("humanoid", 41, options=settings)
    s.advance()
    s.advance()
    assert [f["applied_y"] for f in s.frames] == [0, 0, -15]
    meta = s.command(dict(op="save", generation=s.generation))
    assert lib.read(meta["id"])["frames"][-1]["payload_offset_m"] == 0.05
    s.reset("humanoid", 41, "Testbench")
    assert s.options == DEFAULTS


class RoadWorker(Fixture):
    """Mock an options-aware worker that reuses its geometry buffer."""

    def __init__(self, mode: str, seed: int, options: Record) -> None:
        super().__init__(mode, seed)
        self.closed = False
        self.mode, self.options = mode, options
        self.ego: Record = dict(
            id="ego", kind="ego", speed=2, length=4, width=2, x=0, y=-1.8, yaw=0
        )

    def close(self) -> None:
        self.closed = True

    def intervene(self, command: str) -> None:
        raise AssertionError("A driving command reached a cart intervention hook")

    def step(self) -> Record:
        if "profile" not in self.options:
            return dict(super().step(), decision=self.options["policy"], **self.options)
        i = self.i
        self.i += 1
        self.ego["x"] = i / 15
        road = dict(
            mode=self.mode,
            **self.options,
            signal="green" if self.mode == "city" else "none",
            ego=self.ego,
            actors=[dict(self.ego, id="other", kind="car", x=18)],
            goal_x=60,
            accel=0,
            steering=0,
            target_speed=2,
            path=[[self.ego["x"], -1.8], [60, -1.8]] if i < 590 else [],
        )
        return dict(
            road=road,
            backend="cpp",
            decision="follow",
            clearance=8.0,
            tick=i,
            limit=590,
            t=i / 30,
            dt=1 / 30,
            ms=0.3,
            done="timeout" if i == 590 else None,
        )


def test_driving_opt_in_and_transitions(tmp_path: Path) -> None:
    from robotics_viz.studio import DEFAULTS, DRIVING

    library = Library(tmp_path)
    targets: dict[str, Target] = {"Mac mini": RoadWorker, "Testbench": RoadWorker}
    remote: dict[str, Target] = {"Testbench": RoadWorker}
    for unsupported in (None, remote):
        with pytest.raises(ValueError, match="Mac mini"):
            Session(Fixture, library, unsupported, driving=True)
    legacy = Session(Fixture, library, targets)
    assert legacy.state()["driving"] is False
    assert not set(DRIVING).intersection(legacy.environments)
    with pytest.raises(ValueError):
        legacy.reset("city", 4)
    session = Session(Fixture, library, targets, driving=True, body_controls=True)
    assert session.state()["driving"] is True
    assert session.environments == legacy.environments + (
        "city",
        "highway",
        "merge",
        "crosswalk",
        "braking",
    )
    defaults = {"profile": "normal", "traffic": "standard"}
    selected = {"profile": "cautious", "traffic": "busy"}
    for mode in DRIVING:
        session.reset(mode, 999999)
        assert session.options == defaults
        session.reset(mode, 0, options=selected)
        session.reset(mode, 1)
        assert session.options == selected
        road = session.state()["frame"]["road"]
        assert (road["mode"], road["profile"], road["traffic"]) == (mode, "cautious", "busy")
    original = session.state()
    for bad in (
        {},
        {"traffic": "busy"},
        {"profile": "normal"},
        DEFAULTS,
        dict(selected, impulse_y=15),
        dict(selected, backend="cpp"),
        dict(selected, profile="fast"),
        dict(selected, traffic=False),
        dict(selected, traffic=["busy"]),
    ):
        with pytest.raises(ValueError):
            session.reset("merge", 1, options=bad)
    for target in ("Testbench", "other"):
        with pytest.raises(ValueError):
            session.reset("city", 1, target)
    with pytest.raises(ValueError):
        session.reset("crossing", 1, options=selected)
    with pytest.raises(ValueError, match="interventions"):
        session.command(dict(op="intervene", command="east", generation=session.generation))
    assert session.state() == original
    session.reset("crossing", 2)
    assert session.options == DEFAULTS
    session.reset("merge", 3)
    session.reset("ant", 4)
    assert session.options == dict(DEFAULTS, backend="cpp")
    session.reset("highway", 5)
    assert session.options == defaults
    session.reset("traffic", 6, "Testbench")
    assert session.options == DEFAULTS


def test_driving_worker_contract_and_recovery(tmp_path: Path) -> None:
    class BadWorker(RoadWorker):
        def step(self) -> Record:
            f = super().step()
            if self.i == fault_at:
                section = {
                    "frame": f,
                    "road": f["road"],
                    "ego": f["road"]["ego"],
                    "actor": f["road"]["actors"][0],
                }
                section[area][field] = value
            return f

    session = Session(Fixture, Library(tmp_path), {"Mac mini": RoadWorker}, driving=True)
    session.reset("city", 2)
    active = session.episode
    original = session.state()
    session.targets["Mac mini"] = BadWorker
    fault_at = 1
    for area, field, value in (
        ("frame", "road", None),
        ("frame", "tick", True),
        ("frame", "tick", 1),
        ("frame", "t", 1.0),
        ("frame", "limit", 591),
        ("frame", "dt", 0.04),
        ("frame", "backend", "python"),
        ("frame", "decision", None),
        ("frame", "done", "terminated"),
        ("frame", "done", "timeout"),
        ("frame", "ms", -1),
        ("frame", "clearance", float("nan")),
        ("road", "mode", "merge"),
        ("road", "traffic", "busy"),
        ("road", "profile", "cautious"),
        ("road", "signal", "go"),
        ("road", "path", []),
        ("road", "path", [[1]]),
        ("road", "path", [[1, float("inf")]]),
        ("road", "actors", {}),
        ("road", "actors", [None]),
        ("road", "target_speed", -1),
        ("road", "accel", True),
        ("road", "steering", float("-inf")),
        ("road", "goal_x", None),
        ("ego", "kind", "car"),
        ("ego", "speed", -2),
        ("actor", "id", "ego"),
        ("actor", "id", 0),
        ("actor", "kind", "ego"),
        ("actor", "width", 0),
        ("actor", "length", True),
        ("actor", "x", "0"),
        ("actor", "yaw", float("nan")),
    ):
        with pytest.raises(RuntimeError, match="driving"):
            session.reset("city", 3)
        assert session.state() == original and session.episode is active
    assert isinstance(active, RoadWorker) and not active.closed
    fault_at = 2
    area, field, value = "road", "traffic", "busy"
    session.reset("city", 4)
    assert active.closed
    before = session.sequence
    with pytest.raises(RuntimeError, match="confirm driving"):
        session.command(dict(op="step", generation=session.generation))
    assert session.error and not session.running and len(session.frames) == 1
    assert session.sequence == before + 1
    assert session.frames[0]["road"]["ego"]["x"] == 0
    session.reset("traffic", 5)
    assert not session.error


def test_driving_clock_and_recordings(tmp_path: Path) -> None:
    session = Session(Fixture, Library(tmp_path), {"Mac mini": RoadWorker}, driving=True)
    session.reset("braking", 41, options=dict(profile="cautious", traffic="standard"))
    generation = session.generation
    session.command(dict(op="step", generation=generation))
    early = session.command(dict(op="save", generation=generation))
    session.command(dict(op="speed", generation=generation, speed=2))
    session.command(dict(op="start", generation=generation))
    for _ in range(589):
        session.advance()
    assert not session.running and not session.error
    with pytest.raises(ValueError):
        session.command(dict(op="step", generation=generation))
    final = session.command(dict(op="save", generation=generation))
    assert session.library.read(early["id"])["frames"] == session.frames[:2]
    assert final["options"] == session.options and final["source"] == "Mac mini"
    assert final["count"] == 591 and final["outcome"] == "timeout"
    assert final["run_id"] == early["run_id"]
    frames = session.library.read(final["id"])["frames"]
    assert [f["road"]["ego"]["x"] for f in frames] == [i / 15 for i in range(591)]
    assert [f["tick"] for f in frames] == list(range(591))
    assert frames[-1]["road"]["path"] == []
    assert session.library.catalog() == [final, early]
    with pytest.raises(ValueError):
        session.library.save("city", 0, frames + [frames[-1]] * 10, "Mac mini")


def test_sensor_roads_validate_options_and_replay(tmp_path: Path) -> None:
    from robotics_viz.studio import ROAD_DEFAULTS

    class SensorWorker(RoadWorker):
        def step(self) -> Record:
            f = super().step()
            if "road" not in f:
                return f
            f["stamp_ns"] = f["tick"] * 1_000_000_000 // 30
            road = f["road"]
            road["layout"] = dict(
                scenario="city",
                junction="T-north",
                lanes=2,
                lane=3.6,
                offset=1,
                start_x=-12,
                start_y=-1.8,
                ramp_start=10,
                ramp_end=40,
            )
            if road["sensing"] != "oracle":
                track = dict(
                    id="1",
                    kind="car",
                    x=18,
                    y=0,
                    vx=2,
                    vy=0,
                    age=0,
                    sigma=0.2,
                    future=[[19, 0], [20, 0], [22, 0]],
                )
                road["sensor"] = dict(
                    pose=[0, 0, 0],
                    speed=2,
                    sigma=0.1,
                    nis=1,
                    risk=0,
                    fixes=4,
                    detections=1,
                    lidar_hits=2,
                    scan=[[16, 0]],
                    signal="green",
                    override="none",
                    image="A" * 12288,
                    tracks=[track],
                )
                road["sensor"].update(fault)
            return f

    library = Library(tmp_path)
    targets: dict[str, Target] = {"Mac mini": SensorWorker}
    with pytest.raises(ValueError):
        Session(Fixture, library, targets, road_sensors=True)
    legacy = Session(Fixture, library, targets, driving=True)
    with pytest.raises(ValueError):
        legacy.reset("random", 1)
    session = Session(Fixture, library, targets, driving=True, road_sensors=True)
    assert session.state()["road_sensors"]
    fault: Record = {}
    session.reset("random", 123, options=ROAD_DEFAULTS)
    assert session.options == dict(ROAD_DEFAULTS, sensing="fusion")
    meta = session.command(dict(op="save", generation=session.generation))
    assert library.read(meta["id"])["frames"] == session.frames
    for value in ("truth", True, None, []):
        with pytest.raises(ValueError):
            session.reset("random", 123, options=dict(ROAD_DEFAULTS, sensing=value))
    track = session.frames[0]["road"]["sensor"]["tracks"][0]
    previous = session.episode
    for fault in (
        {"tracks": [track, track]},
        {"tracks": [dict(track, future=[[1, 2]])]},
        {"image": "!" * 12288},
        {"scan": [[1]]},
        {"risk": 1.1},
        {"pose": [1, 2, float("nan")]},
        {"fixes": True},
        {"speed": -1},
    ):
        with pytest.raises(RuntimeError):
            session.reset("random", 123)
        assert session.episode is previous
    session.reset("random", 123, options=dict(ROAD_DEFAULTS, sensing="oracle"))
    assert "sensor" not in session.frames[0]["road"]
