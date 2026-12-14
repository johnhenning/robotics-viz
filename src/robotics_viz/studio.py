"""Loopback simulation viewer. A trusted Serve proxy owns remote user identity."""

from __future__ import annotations

import base64
import json
import math
import os
import re
import secrets
import stat
import threading
import time
from collections.abc import Callable
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

from .experiments import Experiments
from .missions import Missions, Runner
from .warehouse import WORKFLOW, MethodOptions, check_audit, method_catalog

Record = dict[str, Any]
MODES = ("crossing", "original", "traffic", "changed")
BODIES = ("humanoid", "ant", "swimmer")
DRIVING = ("city", "highway", "merge", "crosswalk", "braking")
ROAD_MODES = (*DRIVING, "random")
SENSING = ("fusion", "camera-off", "lidar-off", "oracle")
# A road episode can include 591 camera thumbnails and track histories.
RECORDING_LIMIT = 20_000_000
ROAD_DEFAULTS = {"profile": "normal", "traffic": "standard"}
ROAD_LIMIT = 590
ROAD_FIELDS = frozenset(
    "mode profile traffic signal goal_x ego actors path accel steering target_speed".split()
)
ACTOR_FIELDS = frozenset("id kind x y yaw speed length width".split())
PAGES = frozenset(
    "simulation slam perception prediction belief reasoning planning control runtime datasets benchmarks compute".split()
)
EXPERIMENTS = frozenset({"warehouse", "driving", "locomotion", "grasping", "vla"})
RATE = (0.25, 0.5, 1, 2)


class Episode(Protocol):
    def step(self) -> Record: ...
    def close(self) -> None: ...


def encode(obj: object) -> bytes:
    return json.dumps(obj, separators=(",", ":"), allow_nan=False).encode()


class Library:
    """Expose only explicit imports and user snapshots from a dedicated directory."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._catalog_lock = threading.Lock()
        self._cache: dict[tuple[str, int, int, int, int], Record] = {}
        root.mkdir(mode=0o700, parents=True, exist_ok=True)

    def read(self, key: str) -> Record:
        if not re.fullmatch("[a-f0-9]{24}", key):
            raise FileNotFoundError
        path = self.root / (key + ".json")
        if path.is_symlink() or path.stat().st_size > RECORDING_LIMIT:
            raise FileNotFoundError
        return json.loads(path.read_bytes())

    def catalog(self) -> list[Record]:
        # Keep only metadata, and notice new imports or atomic replacements on each call.
        with self._catalog_lock:
            current = {}
            for p in self.root.glob("*.json"):
                try:
                    info = p.lstat()
                    if not stat.S_ISREG(info.st_mode) or info.st_size > RECORDING_LIMIT:
                        continue
                    key = (p.stem, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
                    meta = self._cache.get(key)
                    if meta is None:
                        meta = self.read(p.stem)["meta"]
                    if meta["id"] == p.stem and type(meta["created"]) in (int, float):
                        current[key] = meta
                except FileNotFoundError, ValueError, KeyError, TypeError:
                    continue
            self._cache = current
            return deepcopy(sorted(current.values(), key=lambda r: r["created"], reverse=True))

    def save(
        self, mode: str, seed: int, frames: list[Record], source: str, options: Record | None = None
    ) -> Record:
        if mode not in MODES + BODIES + ROAD_MODES + ("grasp",) or not 1 <= len(frames) <= 600:
            raise ValueError("Invalid episode")
        key = secrets.token_hex(12)
        meta = dict(
            id=key,
            created=time.time(),
            run_id=frames[0].get("run_id", key),
            source=source,
            options=options or {},
            mode=mode,
            seed=seed,
            count=len(frames),
            duration=frames[-1]["t"],
            outcome=frames[-1].get("done"),
        )
        raw = encode(dict(meta=meta, frames=frames))
        if len(raw) > RECORDING_LIMIT:
            raise ValueError("Recording too large")
        temp = self.root / (key + ".part")
        with temp.open("xb") as f:
            f.write(raw)
        temp.replace(self.root / (key + ".json"))
        return meta


Target = Callable[[str, int, Record], Episode]
EXPERIMENT = dict(
    noise=0.006, dropout=0.0, delay=0, obstacle="scenario", controller="baseline", guidance="local"
)
DEFAULTS = dict(**EXPERIMENT, goal=0.0, cap=1.05, policy="passive", effort=0.3)
TRIAL_POLICIES = ("tqc-soft", "tqc-ballast", "tqc-mirror")
LOCOMOTION_POLICIES = ("tqc-track", "tqc-load")
HUMANOID_PAYLOADS = (0.125, 0.15)
TRIAL_SETTINGS = {
    "friction": (1.0, 0.4, 0.7, 1.3),
    "payload": (0.0, 0.02, 0.05, 0.1),
    "impulse_y": (0.0, -15.0, 15.0),
}
OFFSETS = (0.0, -0.05, -0.02, 0.02, 0.05)
PUSH_STEPS = (40, 20, 55, 70, 80, 95, 100)


def _finite(value: object) -> bool:
    try:
        return (
            isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)
        )
    except OverflowError:
        return False


def _point(value: object, size: int = 2) -> bool:
    return isinstance(value, list) and len(value) == size and all(map(_finite, value))


def _check_sensors(road: Record) -> None:
    layout = road["layout"]
    dims = {"lane", "offset", "ramp_start", "ramp_end", "start_x", "start_y"}
    if (
        not isinstance(layout, dict)
        or layout.keys() != dims | {"scenario", "lanes", "junction"}
        or layout["scenario"] not in DRIVING
        or road["mode"] not in (layout["scenario"], "random")
        or layout["junction"]
        not in ("T-north", "T-south", "four-way", "crosswalk", "motorway", "ramp")
        or not all(_finite(layout[k]) for k in dims)
        or layout["lanes"] not in (2, 3)
        or not 3 <= layout["lane"] <= 4
        or layout["ramp_start"] >= layout["ramp_end"]
    ):
        raise RuntimeError("Invalid road layout")
    if road["sensing"] == "oracle":
        return
    s = road["sensor"]
    counts = {"fixes", "detections", "lidar_hits"}
    values = {"speed", "sigma", "nis", "risk"}
    if (
        not isinstance(s, dict)
        or s.keys() != counts | values | {"pose", "scan", "image", "signal", "tracks", "override"}
        or not _point(s["pose"], 3)
        or not all(type(s[k]) is int and 0 <= s[k] <= 720 for k in counts)
        or not all(_finite(s[k]) and s[k] >= 0 for k in values)
        or s["risk"] > 1
        or s["signal"] not in ("red", "green", "amber", "none", "unknown")
        or not isinstance(s["override"], str)
        or not isinstance(s["scan"], list)
        or len(s["scan"]) > min(s["lidar_hits"], 120)
        or not all(map(_point, s["scan"]))
        or not isinstance(s["image"], str)
        or len(s["image"]) != (0 if road["sensing"] == "camera-off" else 12288)
        or not isinstance(s["tracks"], list)
        or len(s["tracks"]) > 128
        or (road["sensing"] == "lidar-off" and (s["lidar_hits"] or s["fixes"]))
        or (road["sensing"] == "camera-off" and s["signal"] not in ("unknown", "none"))
    ):
        raise RuntimeError("Invalid road sensor snapshot")
    try:
        if len(base64.b64decode(s["image"], validate=True)) != len(s["image"]) * 3 // 4:
            raise ValueError
    except ValueError as exc:
        raise RuntimeError("Invalid road camera preview") from exc
    seen: set[str] = set()
    coords = {"x", "y", "vx", "vy", "sigma", "age"}
    for t in s["tracks"]:
        if (
            not isinstance(t, dict)
            or t.keys() != coords | {"kind", "id", "future"}
            or not isinstance(t["id"], str)
            or not t["id"]
            or t["id"] in seen
            or t["kind"] not in ("person", "car", "truck")
            or not all(_finite(t[k]) for k in coords)
            or min(t["sigma"], t["age"]) < 0
            or not isinstance(t["future"], list)
            or len(t["future"]) != 3
            or not all(map(_point, t["future"]))
        ):
            raise RuntimeError("Invalid road forecast")
        seen.add(t["id"])


def _check_road(frame: Record, mode: str, options: Record, tick: int) -> None:
    """Confirm the requested scene and the 30 Hz clock before publishing geometry."""
    road = frame.get("road")
    expected = set(ROAD_FIELDS)
    if "sensing" in options:
        expected.update(("layout", "sensing"))
        if options["sensing"] != "oracle":
            expected.add("sensor")
    if (
        not isinstance(road, dict)
        or road.keys() != expected
        or road.get("mode") != mode
        or any(road.get(k) != v for k, v in options.items())
        or frame.get("backend") != "cpp"
    ):
        raise RuntimeError("Worker did not confirm driving settings")
    if (
        frame.keys() - {"stamp_ns"}
        != {"road", "backend", "tick", "t", "dt", "limit", "ms", "clearance", "decision", "done"}
        or ("stamp_ns" in frame and type(frame["stamp_ns"]) is not int)
        or type(frame.get("tick")) is not int
        or frame["tick"] != tick
        or type(frame.get("limit")) is not int
        or frame["limit"] != ROAD_LIMIT
        or tick > ROAD_LIMIT
        or frame["done"] not in (None, "collision", "goal", "timeout")
        or (tick == ROAD_LIMIT and not frame["done"])
        or (tick < ROAD_LIMIT and frame["done"] == "timeout")
        or not all(_finite(frame.get(k)) for k in ("dt", "t", "ms", "clearance"))
        or not math.isclose(frame["dt"], 1 / 30)
        or not math.isclose(frame["t"], tick / 30, abs_tol=1e-9)
        or frame["ms"] < 0
        or not isinstance(frame.get("decision"), str)
        or not frame["decision"].strip()
        or road.get("signal") not in ("red", "green", "amber", "none")
        or not all(_finite(road.get(k)) for k in ("goal_x", "accel", "steering", "target_speed"))
        or road["target_speed"] < 0
    ):
        raise RuntimeError("Invalid driving telemetry")
    if "sensing" in options:
        if frame.get("stamp_ns") != tick * 1_000_000_000 // 30:
            raise RuntimeError("Invalid sensor clock")
        _check_sensors(road)
    path = road.get("path")
    actors = road.get("actors")
    if (
        not isinstance(actors, list)
        or not isinstance(path, list)
        or (not path and not frame["done"])
        or any(not isinstance(p, list) or len(p) != 2 or not all(map(_finite, p)) for p in path)
    ):
        raise RuntimeError("Invalid driving geometry")
    ids: set[str] = set()
    for i, actor in enumerate([road.get("ego"), *actors]):
        kinds = ("car", "truck", "person") if i else ("ego",)
        if (
            not isinstance(actor, dict)
            or actor.keys() != ACTOR_FIELDS
            or actor.get("kind") not in kinds
            or not isinstance(actor.get("id"), str)
            or not actor["id"].strip()
            or actor["id"] in ids
            or not all(_finite(actor.get(k)) for k in ("x", "y", "yaw", "speed", "width", "length"))
            or actor["speed"] < 0
            or actor["width"] <= 0
            or actor["length"] <= 0
        ):
            raise RuntimeError("Invalid driving actor")
        ids.add(actor["id"])


def _check_frame(frame: Record, options: Record, previous_steps: int = 0) -> None:
    if "road" in frame:
        raise RuntimeError("Unexpected driving frame")
    check_audit(frame, options)
    if "backend" in options and "safety" not in options:
        if frame.get("backend") != options["backend"] or frame.get("decision") != options["policy"]:
            raise RuntimeError("Worker did not confirm body controls")
    if "friction" in options:
        impulse = options.get("impulse_y", 0)
        step = options.get("impulse_step", 40)
        steps = frame.get("steps")
        measurements = [*TRIAL_SETTINGS, "payload_kg", "control_rms", "applied_y"]
        if "payload_offset_m" in options:
            measurements.append("payload_offset_m")
        for key in (
            "estimated_payload",
            "identified_payload",
            "identified_offset_m",
            "contact_ratio",
        ):
            if frame.get(key) is not None:
                measurements.append(key)
        for key in measurements:
            value = frame.get(key)
            if (
                isinstance(value, bool)
                or not isinstance(value, int | float)
                or not math.isfinite(value)
            ):
                raise RuntimeError("Worker did not confirm trial measurements")
        if (
            frame["friction"] != options["friction"]
            or (
                options["policy"] == "traction"
                and frame.get("traction_mode") not in ("sampling", "sprint", "low", "blend")
            )
            or frame["payload"] != options["payload"]
            or frame["impulse_y"] != impulse
            or frame["control_rms"] < 0
            or frame["payload_kg"] < 0
            or bool(frame["payload_kg"]) != bool(options["payload"])
            or frame.get("payload_offset_m", 0) != options.get("payload_offset_m", 0)
            or ("impulse_step" in options and frame.get("impulse_step") != step)
            or (impulse and (type(steps) is not int or steps < previous_steps))
            or frame["applied_y"] != (impulse if impulse and previous_steps < step <= steps else 0)
        ):
            raise RuntimeError("Worker did not confirm trial settings")


class Session:
    """One shared simulation clock. Replays remain entirely in the browser."""

    def __init__(
        self,
        factory: Callable[[str, int], Episode],
        library: Library,
        targets: dict[str, Target] | None = None,
        policies: list[str] | None = None,
        *,
        supervision: bool = False,
        body_controls: bool = False,
        heading_control: bool = False,
        body_trials: bool = False,
        locomotion: bool = False,
        disturbances: bool = False,
        driving: bool = False,
        road_sensors: bool = False,
        missions: Missions | None = None,
        warehouse_methods: MethodOptions | None = None,
    ) -> None:
        if warehouse_methods and not supervision:
            raise ValueError("Warehouse method selection requires workflow support")
        self.warehouse_methods = method_catalog(warehouse_methods)
        if supervision and (not targets or "Mac mini" not in targets):
            raise ValueError("Supervision requires an options-aware Mac mini target")
        if body_controls and (not targets or "Mac mini" not in targets):
            raise ValueError("Body controls require an options-aware Mac mini target")
        if heading_control and not body_controls:
            raise ValueError("Heading control requires body controls")
        if body_trials and not body_controls:
            raise ValueError("Body trials require body controls")
        if locomotion and not body_trials:
            raise ValueError("Locomotion requires body trials")
        if disturbances and not body_trials:
            raise ValueError("Disturbances require body trials")
        if driving and (not targets or "Mac mini" not in targets):
            raise ValueError("Driving requires an options-aware Mac mini target")
        if road_sensors and not driving:
            raise ValueError("Sensor-driven roads require driving support")
        self.road_sensors = road_sensors
        self.driving = driving
        self.disturbances = disturbances
        self.locomotion = locomotion
        self.traction = locomotion and "traction" in (policies or [])
        self.body_trials = body_trials
        self.heading_control = heading_control
        self.body_controls = body_controls
        self.supervision = supervision
        self.policies = [p for p in ("tqc", "ppo") if targets and p in (policies or [])]
        if body_controls and "tqc" in self.policies and "tqc-ramp" in (policies or []):
            self.policies.append("tqc-ramp")
        if body_trials and "tqc" in self.policies:
            variants = TRIAL_POLICIES + LOCOMOTION_POLICIES if locomotion else TRIAL_POLICIES
            if locomotion and disturbances:
                variants += ("tqc-identify",)
            self.policies.extend(name for name in variants if name in (policies or []))
        self._accepts_options = bool(targets)
        self.targets: dict[str, Target] = targets or {
            "Mac mini": lambda mode, seed, opts: factory(mode, seed)
        }
        self.environments: tuple[str, ...] = MODES + BODIES if targets else MODES
        if driving:
            self.environments += ROAD_MODES if road_sensors else DRIVING
        if missions:
            if not targets or "Mac mini" not in targets:
                raise ValueError("Instructions require a local simulation worker")
            self.environments += ("grasp",)
        self.missions = missions
        self._planning = threading.Lock()
        self.preview: Record | None = None
        self.runner: Runner | None = None
        self.target = next(iter(self.targets))
        self.options = DEFAULTS.copy()
        self.library = library
        self.lock = threading.Condition()
        self.sequence = 0
        self.generation = 0
        self.speed = 1.0
        self.error = False
        self.running = False
        self.episode: Episode | None = None
        self.frames: list[Record] = []
        self.mode = "crossing"
        self.seed = 41
        self.reset(self.mode, self.seed)

    def _options(self, mode: str, host: str, options: Record | None) -> Record:
        if not isinstance(host, str) or host not in self.targets:
            raise ValueError("Invalid execution target or options")
        if mode == "grasp":
            if options is None:
                options = self.options if self.mode == mode else {"policy": "visual"}
            if (
                host != "Mac mini"
                or options not in ({"policy": "visual"}, {"policy": "learned"})
                or (
                    options == {"policy": "learned"}
                    and not (self.missions and self.missions.learned)
                )
            ):
                raise ValueError("Choose a local grasp policy")
            return options.copy()
        if mode in ROAD_MODES:
            if options is None:
                options = self.options if self.mode == mode else ROAD_DEFAULTS
            if self.road_sensors and isinstance(options, dict):
                options = {"sensing": "fusion", **options}
            required = ROAD_DEFAULTS.keys() | ({"sensing"} if self.road_sensors else set())
            if (
                host != "Mac mini"
                or not isinstance(options, dict)
                or options.keys() != required
                or options.get("sensing", "fusion") not in SENSING
                or options["profile"] not in ("normal", "cautious")
                or options["traffic"] not in ("standard", "busy")
            ):
                raise ValueError("Invalid driving target or options")
            return options.copy()
        local = self.supervision and host == "Mac mini" and mode in MODES
        body = self.body_controls and host == "Mac mini" and mode in BODIES
        trials = body and self.body_trials and mode in ("ant", "humanoid")
        sprint = trials and self.locomotion and mode == "ant"
        heavier_load = trials and self.locomotion and mode == "humanoid"
        adjustable = trials and self.disturbances and mode == "humanoid"
        extras = {"payload_offset_m", "impulse_step"}
        fields = {"friction", "payload"} if trials else set()
        if trials and mode == "humanoid":
            fields.add("impulse_y")
        allowed = ["passive", "wave", "pulse"]
        if mode == "humanoid":
            allowed.extend(p for p in self.policies if body or p in ("tqc", "ppo"))
        if trials and mode == "ant":
            allowed.append("stride")
        if sprint:
            allowed.append("sprint")
            if self.traction:
                allowed.append("traction")
        if body and mode in ("ant", "swimmer"):
            allowed.append("gait")
        if body and mode == "ant" and self.heading_control:
            allowed.append("heading")
        opts = options
        if opts is None:
            opts = DEFAULTS.copy() if self.mode in (*ROAD_MODES, "grasp") else self.options.copy()
            for key in TRIAL_SETTINGS.keys() - fields:
                opts.pop(key, None)
            if not adjustable:
                for key in extras:
                    opts.pop(key, None)
            if self.mode in MODES and not local:
                for key in WORKFLOW.keys() | self.warehouse_methods.keys():
                    opts.pop(key, None)
            if self.mode in BODIES and not body:
                opts.pop("backend", None)
            if mode in BODIES or host != "Mac mini":
                opts.update(EXPERIMENT)
            if opts["policy"] not in allowed:
                opts["policy"] = "passive"
            if not sprint and opts["effort"] == 0.8:
                opts["effort"] = DEFAULTS["effort"]
            if not heavier_load and opts.get("payload") in HUMANOID_PAYLOADS:
                opts["payload"] = TRIAL_SETTINGS["payload"][0]
        methods = self.warehouse_methods if local else {}
        if not isinstance(opts, dict) or opts.keys() - methods.keys() - fields - (
            extras if adjustable else set()
        ) - ({"backend"} if body else set()) not in (
            DEFAULTS.keys(),
            DEFAULTS.keys() - {"guidance"},
            DEFAULTS.keys() - EXPERIMENT.keys(),
            DEFAULTS.keys() | WORKFLOW.keys() if local else DEFAULTS.keys(),
        ):
            raise ValueError("Invalid execution target or options")
        opts = {**EXPERIMENT, **opts}
        for key in fields:
            values = TRIAL_SETTINGS[key]
            if key == "friction" and self.disturbances:
                values += (0.3, 0.5)
            if key == "payload" and heavier_load:
                values += HUMANOID_PAYLOADS
            value = opts.setdefault(key, values[0])
            if type(value) not in (int, float) or value not in values:
                raise ValueError("Invalid trial setting")
        if adjustable:
            if opts["impulse_y"]:
                step = opts.setdefault("impulse_step", 40)
                if type(step) is not int or step not in PUSH_STEPS:
                    raise ValueError("Invalid impulse step")
            elif "impulse_step" in opts:
                raise ValueError("Choose a nonzero impulse before setting its step")
            if opts["payload"]:
                offset = opts.setdefault("payload_offset_m", 0.0)
                if type(offset) not in (int, float) or offset not in OFFSETS:
                    raise ValueError("Invalid payload offset")
            elif "payload_offset_m" in opts:
                raise ValueError("Choose a payload before setting its offset")
        if body and opts.setdefault("backend", "cpp") not in ("cpp", "python"):
            raise ValueError("Invalid body backend")
        if local:
            opts = {**WORKFLOW, **opts}
            for field, names in methods.items():
                if opts.setdefault(field, names[0]) not in names:
                    raise ValueError("Unsupported warehouse method")
            if opts["safety"] not in ("supervised", "legacy") or opts["reasoning"] not in (
                "baseline",
                "agent",
            ):
                raise ValueError("Invalid warehouse workflow")
            if opts["reasoning"] == "agent" and opts["safety"] != "supervised":
                raise ValueError("The search agent requires supervised safety")
        if opts["obstacle"] not in (
            "scenario",
            "clear",
            "north",
            "south",
            "center",
            "seeded",
        ) or opts["controller"] not in ("baseline", "gentle", "pid", "lqr", "mpc"):
            raise ValueError("Invalid experiment")
        if opts["guidance"] not in ("local", "interactive"):
            raise ValueError("Invalid guidance")
        if host != "Mac mini" or mode in BODIES:
            if any(opts[k] != v for k, v in EXPERIMENT.items()):
                raise ValueError("These settings require a local warehouse")
        for key, values in (
            ("noise", (0, 0.006, 0.03)),
            ("dropout", (0, 0.25, 0.75, 1)),
            ("delay", (0, 1, 3)),
            ("goal", (-1.4, 0.0, 1.4)),
            ("cap", (0.65, 1.05, 1.45)),
            ("effort", (0.1, 0.3, 0.6, 0.8) if sprint else (0.1, 0.3, 0.6)),
        ):
            if type(opts[key]) not in (int, float) or opts[key] not in values:
                raise ValueError("Invalid scenario setting")
        if opts["policy"] not in allowed:
            raise ValueError("Invalid control signal")
        if not self._accepts_options and opts != DEFAULTS:
            raise ValueError("The two-argument factory cannot apply custom options")
        opts["delay"] = int(opts["delay"])
        return opts

    @staticmethod
    def _next_frame(episode: Episode, mode: str, options: Record, history: list[Record]) -> Record:
        frame = episode.step()
        if not isinstance(frame, dict):
            raise RuntimeError("Invalid simulation frame")
        if mode == "grasp":
            g = frame.get("grasp")
            if (
                not isinstance(g, dict)
                or frame.get("backend") != "mujoco"
                or frame.get("tick") != len(history)
                or frame.get("limit") != 590
                or frame.get("done") not in (None, "goal", "timeout", "failed")
                or g.get("status") not in ("idle", "running", "complete", "failed")
                or not isinstance(g.get("camera"), dict)
                or not isinstance(g["camera"].get("image"), str)
                or not isinstance(g.get("joints"), list)
                or len(g["joints"]) != 5
                or not all(_point(p, 3) for p in g["joints"])
                or not isinstance(frame.get("decision"), str)
                or not all(_finite(frame.get(k)) for k in ("t", "dt", "ms"))
                or not math.isclose(frame["dt"], 1 / 30)
                or not math.isclose(frame["t"], len(history) / 30)
            ):
                raise RuntimeError("Invalid grasp snapshot")
            return deepcopy(frame)
        if mode in ROAD_MODES:
            _check_road(frame, mode, options, len(history))
            # A worker may reuse the same actor and waypoint buffers on later ticks.
            return deepcopy(frame)
        _check_frame(frame, options, history[-1].get("steps", 0) if history else 0)
        return frame

    def reset(
        self, mode: str, seed: int, target: str | None = None, options: Record | None = None
    ) -> None:
        if mode not in self.environments or type(seed) is not int or not 0 <= seed <= 999999:
            raise ValueError("Invalid scenario")
        host = self.target if target is None else target
        opts = self._options(mode, host, options)
        learned = mode == "humanoid" and opts["policy"] in self.policies
        episode = self.targets[host](mode, seed, opts.copy())
        try:
            first = self._next_frame(episode, mode, opts, [])
            if opts.get("guidance") == "interactive" and first.get("guidance") != "interactive":
                raise RuntimeError("Target lacks interactive guidance")
            if learned and (
                first.get("decision") != opts["policy"] or not first.get("actor_sha256")
            ):
                raise RuntimeError("Target does not support requested actor")
        except Exception:
            episode.close()
            raise
        if self.episode:
            self.episode.close()
        self.target, self.options = host, opts.copy()
        self.episode = episode
        self.runner = self.preview = None
        self.run_id = secrets.token_hex(12)
        self.frames = [dict(first, run_id=self.run_id)]
        self.running = self.error = False
        self.generation += 1
        self.mode, self.seed = mode, seed

    def advance(self, due: float | None = None) -> None:
        if self.frames[-1].get("done") or self.error:
            raise ValueError("Reset the episode first")
        assert self.episode is not None
        try:
            start = time.monotonic()
            cpu = time.process_time()
            if self.runner:
                self.runner.before(self.frames[-1])
            snapshot = self._next_frame(self.episode, self.mode, self.options, self.frames)
            frame: Record = dict(snapshot, run_id=self.run_id)
            if self.runner:
                mission = self.runner.after(frame)
                frame["mission"] = deepcopy(mission)
                if mission["status"] != "running":
                    self.running = False
                    self.runner = None
            frame["server_cpu_ms"] = (time.process_time() - cpu) * 1000
            frame["server_step_ms"] = (time.monotonic() - start) * 1000
            if hasattr(os, "getloadavg"):
                frame["server_load"] = os.getloadavg()[0]
            if due is not None:
                budget = frame.get("dt", 1 / 30) / self.speed
                frame["response_ms"] = (time.monotonic() - due) * 1000
                frame["missed"] = frame["response_ms"] >= budget * 1000
                frame["budget_ms"] = budget * 1000
            self.frames.append(frame)
        except Exception:
            self.error = True
            self.running = False
            raise
        if self.frames[-1].get("done") or len(self.frames) >= 600:
            self.running = False

    def state(self) -> Record:
        with self.lock:
            return dict(
                sequence=self.sequence,
                generation=self.generation,
                targets=list(self.targets),
                supervision=self.supervision,
                body_controls=self.body_controls,
                heading_control=self.heading_control,
                body_trials=self.body_trials,
                locomotion=self.locomotion,
                disturbances=self.disturbances,
                driving=self.driving,
                road_sensors=self.road_sensors,
                instructions=self._domain(),
                engines=self.missions.engines if self.missions else (),
                executing=self.runner is not None,
                vla=bool(self.missions and self.missions.jobs is not None),
                learned=bool(self.missions and self.missions.learned),
                traction=self.traction,
                warehouse_methods=deepcopy(self.warehouse_methods),
                target=self.target,
                options=self.options,
                environments=self.environments,
                policies=self.policies,
                running=self.running,
                speed=self.speed,
                mode=self.mode,
                seed=self.seed,
                error=self.error,
                frame=self.frames[-1],
            )

    def _manual_step(self, req: Record) -> None:
        """Publish a failed manual step to all clients while holding the command lock."""
        if self.frames[-1].get("done") or self.error:
            raise ValueError("Reset the episode first")
        try:
            if req["op"] == "intervene":
                if self.mode in ROAD_MODES:
                    raise ValueError("Driving does not support interventions")
                change = getattr(self.episode, "intervene", None)
                if not change or not isinstance(req.get("command"), str):
                    raise ValueError("Pause a local cart first")
                change(req["command"])
            self.advance()
        except Exception as exc:
            # Edit validation may reject a command before physics advances.
            # An exception during advance always marks the worker as failed.
            if self.error or not isinstance(exc, ValueError):
                self.error = True
                self.running = False
                self.sequence += 1
                self.lock.notify_all()
            raise

    def _domain(self) -> str:
        if self.missions is None or self.target != "Mac mini":
            return ""
        if self.mode == "grasp":
            return "grasp"
        if self.mode in ROAD_MODES and self.options.get("sensing") == "fusion":
            return "car"
        if self.mode in MODES and self.options.get("safety") == "supervised":
            return "cart"
        return ""

    def _ready(self, req: Record) -> bool:
        return bool(
            self._domain()
            and not self.running
            and not self.error
            and not self.runner
            and not self.frames[-1].get("done")
            and req.get("generation") == self.generation
            and req.get("tick") == self.frames[-1]["tick"]
        )

    def _preview(self, req: Record) -> Record:
        # Never wait for language inference under the clock or HTTP state lock.
        service = self.missions
        with self.lock:
            text, engine = req.get("text"), req.get("engine", "local")
            if not self._ready(req) or service is None:
                raise ValueError("Pause a supported episode before planning")
            if (
                not isinstance(text, str)
                or not 1 <= len(text.strip()) <= 240
                or engine not in service.engines
                or not text.strip().isprintable()
            ):
                raise ValueError("Invalid instruction")
            domain, seq, frame = self._domain(), self.sequence, self.frames[-1]
        if not self._planning.acquire(blocking=False):
            return {"error": "Another plan is being prepared. Try again shortly."}
        try:
            try:
                steps = service.plan(text.strip(), domain, engine, frame)
            except ValueError as error:
                return {"error": str(error)[:240]}
            except RuntimeError:
                return {"error": "The on-device model could not prepare a plan. Try Local rules."}
            with self.lock:
                if not self._ready(req) or self.sequence != seq:
                    raise ValueError("The simulation changed while planning")
                # The client can return a single-use ID, never raw tools or control values.
                self.preview = dict(
                    id=secrets.token_hex(12),
                    generation=self.generation,
                    tick=frame["tick"],
                    engine=engine,
                    domain=domain,
                    steps=steps,
                )
                return deepcopy(self.preview)
        finally:
            self._planning.release()

    def _execute(self, req: Record) -> None:
        plan = self.preview
        if (
            not self._ready(req)
            or not plan
            or self.missions is None
            or req.get("id") != plan["id"]
            or plan["generation"] != self.generation
            or plan["tick"] != self.frames[-1]["tick"]
        ):
            raise ValueError("Preview this instruction again")
        self.runner = self.missions.start(self.episode, self.frames[-1], plan)
        self.running = True

    def _cancel(self) -> None:
        if self.runner is None:
            raise ValueError("No instruction is active")
        self.running = False
        self.runner.cancel()
        self.runner = None
        frame = self.frames[-1]
        if (mission := frame.get("mission")) and mission["status"] == "running":
            self.frames[-1] = dict(
                frame, mission=dict(mission, status="cancelled", reason="Cancelled by operator")
            )

    def command(self, req: Record) -> Record:
        if req.get("op") == "plan":
            return self._preview(req)
        with self.lock:
            op = req.get("op")
            if req.get("generation") != self.generation:
                raise ValueError("This episode has changed")
            if op == "save":
                snapshot = self.mode, self.seed, list(self.frames), self.target, self.options
            else:
                if op == "execute":
                    self._execute(req)
                elif op == "cancel":
                    self._cancel()
                elif op == "reset":
                    self.reset(
                        req.get("mode", ""),
                        req.get("seed", -1),
                        req.get("target"),
                        req.get("options"),
                    )
                elif op == "start":
                    if self.frames[-1].get("done") or self.error:
                        raise ValueError("Reset the episode first")
                    self.running = True
                elif op == "pause":
                    self.running = False
                elif op in ("intervene", "step") and not self.running:
                    if op == "intervene" and (self.runner or self.mode == "grasp"):
                        raise ValueError("Cancel the plan before intervening")
                    self._manual_step(req)
                elif (
                    op == "speed"
                    and type(req.get("speed")) in (int, float)
                    and req["speed"] in RATE
                ):
                    self.speed = float(req["speed"])
                else:
                    raise ValueError("Invalid command for current state")
                self.preview = None
                self.sequence += 1
                self.lock.notify_all()
                return self.state()
        return self.library.save(*snapshot)

    def clock(self) -> None:
        due = time.monotonic()
        while True:
            with self.lock:
                if not self.running:
                    self.lock.wait_for(lambda: self.running)
                    due = time.monotonic()
                remaining = due - time.monotonic()
                if remaining > 0:
                    self.lock.wait(remaining)
                    continue
                try:
                    self.advance(due)
                except Exception:
                    self.running = False
                    self.error = True
                self.sequence += 1
                self.lock.notify_all()
                due = max(due + self.frames[-1].get("dt", 1 / 30) / self.speed, time.monotonic())


def server(
    session: Session,
    port: int,
    *,
    origin: str = "",
    login: str = "",
    previews: Path | None = None,
    experiments: Experiments | None = None,
) -> ThreadingHTTPServer:
    if bool(origin) != bool(login) or (origin and not origin.startswith("https://")):
        raise ValueError("Remote access requires a Serve origin and owner login")
    public = urlsplit(origin)
    mount = public.path.rstrip("/")
    if not re.fullmatch(r"(?:/[a-zA-Z0-9_-]+)*", mount) or public.query or public.fragment:
        raise ValueError("Invalid mount path")
    locals_ = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
    static = Path(__file__).with_name("web")
    trials = experiments or Experiments({})

    media = {}
    if previews:
        for f in sorted(previews.glob("*.json")):
            if not re.fullmatch("[a-z0-9-]+", f.stem) or f.is_symlink():
                continue
            video = f.with_suffix(".mp4")
            if video.is_file() and not video.is_symlink():
                meta = json.loads(f.read_bytes())
                if meta["key"] == f.stem:
                    cloud = f.with_suffix(".cloud")
                    if cloud.is_dir() and not cloud.is_symlink() and type(meta.get("count")) is int:
                        meta["cloud"] = True
                    else:
                        meta.pop("cloud", None)
                    media[f.stem] = (meta, video)

    class Handler(BaseHTTPRequestHandler):
        def allowed(self, write: bool = False) -> bool:
            host = self.headers.get("Host", "")
            user = self.headers.get("Tailscale-User-Login", "")
            if (
                user
                or "X-Forwarded-For" in self.headers
                or (origin and host == urlsplit(origin).netloc)
            ):
                if not origin or user != login:
                    return False
                expected = "https://" + public.netloc
            else:
                expected = "http://" + host
                if expected not in locals_:
                    return False
            return not write or (
                self.headers.get("Origin") == expected
                and self.headers.get("Content-Type") == "application/json"
                and self.headers.get("X-Simulation") == "1"
            )

        def log_message(self, format: str, *args: object) -> None:
            pass

        def headers_for(self, kind: str) -> None:
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
            )

        def send(self, data: bytes, kind: str = "application/json") -> None:
            try:
                self.headers_for(kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except BrokenPipeError, ConnectionResetError:
                self.close_connection = True

        def stream(self) -> None:
            self.headers_for("text/event-stream")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            previous = -1
            self.connection.settimeout(12)
            try:
                while True:
                    with session.lock:
                        changed = session.lock.wait_for(lambda: session.sequence != previous, 8)
                        state = session.state()
                        previous = state["sequence"]
                    self.wfile.write(
                        (b"data: " + encode(state) if changed else b": idle") + b"\n\n"
                    )
                    self.wfile.flush()
            except BrokenPipeError, ConnectionResetError, TimeoutError:
                return

        def video(self, path: Path) -> None:
            size = path.stat().st_size
            begin, end = 0, size - 1
            value = self.headers.get("Range")
            if value:
                match = re.fullmatch(r"bytes=([0-9]{0,18})-([0-9]{0,18})", value)
                if not match or not any(match.groups()):
                    begin = size
                elif match[1]:
                    begin = int(match[1])
                    if match[2]:
                        end = min(end, int(match[2]))
                else:
                    begin = max(0, size - int(match[2]))
            if begin > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            self.send_response(206 if value else 200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "private, no-store")
            if value:
                self.send_header("Content-Range", f"bytes {begin}-{end}/{size}")
            remaining = end - begin + 1
            self.send_header("Content-Length", str(remaining))
            self.end_headers()
            try:
                with path.open("rb") as f:
                    f.seek(begin)
                    while remaining:
                        chunk = f.read(min(remaining, 65536))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
            except BrokenPipeError, ConnectionResetError:
                pass

        def do_GET(self) -> None:
            if not self.allowed():
                self.send_error(403)
                return
            path = urlsplit(self.path).path
            assets = {
                "/": ("index.html", "text/html; charset=utf-8"),
                "/studio.js": ("studio.js", "text/javascript"),
                "/studio.css": ("studio.css", "text/css"),
            }
            if path in {f"/{key}" for key in PAGES} or path in {
                f"/simulation/{key}" for key in EXPERIMENTS
            }:
                path = "/"
            if path in assets:
                filename, kind = assets[path]
                data = (static / filename).read_bytes()
                if path == "/studio.js":
                    strict = b'"use strict";'
                    renderer = (static / "driving.js").read_bytes()
                    hand = (static / "grasp.js").read_bytes()
                    controls = (
                        (static / "vla.js").read_bytes()
                        + b"\n"
                        + (static / "missions.js").read_bytes()
                    )
                    data = b"\n".join(
                        (
                            strict,
                            renderer.removeprefix(strict),
                            hand,
                            controls,
                            data.removeprefix(strict),
                        )
                    )
                if path == "/studio.css":
                    data += b"\n" + (static / "vla.css").read_bytes()
                if path == "/":
                    data = data.replace(
                        b'<div id="vlaPanel" hidden></div>', (static / "vla.html").read_bytes()
                    )
                # Serve strips the path prefix, even for requests without a trailing slash.
                if path == "/" and mount and self.headers.get("Tailscale-User-Login"):
                    data = data.replace(b'"/studio.', b'"' + mount.encode() + b"/studio.")
                self.send(data, kind)
            elif path == "/api/methods":
                self.send(encode(trials.catalog()))
            elif path == "/api/datasets":
                self.send(encode([meta for meta, _ in media.values()]))
            elif path.startswith("/api/clouds/"):
                match = re.fullmatch(r"/api/clouds/([a-z0-9-]+)/([0-9]{1,6})", path)
                if not match or match[1] not in media:
                    self.send_error(404)
                    return
                meta, video = media[match[1]]
                index = int(match[2])
                folder = video.with_suffix(".cloud")
                item = folder / f"{index}.bin"
                try:
                    if (
                        not meta.get("cloud")
                        or index >= meta["count"]
                        or folder.is_symlink()
                        or not stat.S_ISREG(item.lstat().st_mode)
                        or item.stat().st_size > 43224
                    ):
                        raise FileNotFoundError
                    payload = item.read_bytes()
                    if (
                        len(payload) < 24
                        or (len(payload) - 24) % 9
                        or payload[:8] != b"RDC1" + index.to_bytes(4, "little")
                    ):
                        raise FileNotFoundError
                except OSError:
                    self.send_error(404)
                    return
                self.send(payload, "application/octet-stream")
            elif path.startswith("/api/datasets/"):
                key = path.removeprefix("/api/datasets/")
                if key not in media:
                    self.send_error(404)
                else:
                    self.video(media[key][1])
            elif path == "/api/live":
                self.stream()
            elif path == "/api/state":
                self.send(encode(session.state()))
            elif path == "/api/recordings":
                self.send(encode(session.library.catalog()))
            elif path.startswith("/api/recordings/"):
                try:
                    self.send(encode(session.library.read(path.removeprefix("/api/recordings/"))))
                except FileNotFoundError:
                    self.send_error(404)
            else:
                self.send_error(404)

        def do_POST(self) -> None:
            if self.path not in ("/api/control", "/api/methods", "/api/vla") or not self.allowed(
                True
            ):
                self.send_error(403)
                return
            try:
                size = int(self.headers.get("Content-Length", "-1"))
                if not 0 < size <= 1024:
                    raise ValueError("Invalid body")
                req = json.loads(self.rfile.read(size))
                if not isinstance(req, dict):
                    raise ValueError("Expected object")
                if self.path == "/api/vla":
                    if session.missions is None or session.missions.jobs is None:
                        self.send_error(404)
                        return
                    result = session.missions.jobs.command(req)
                elif self.path == "/api/methods":
                    result = trials.compare(req)
                else:
                    result = session.command(req)
                self.send(encode(result))
            except RuntimeError, OSError:
                self.send_error(503, "Simulation worker unavailable")
            except TypeError, ValueError, OverflowError:
                self.send_error(400, "Invalid or stale command")

    http = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    if port == 0:
        locals_.add(f"http://127.0.0.1:{http.server_port}")
    return http


def serve(
    factory: Callable[[str, int], Episode],
    root: Path,
    port: int = 8788,
    *,
    origin: str = "",
    login: str = "",
    targets: dict[str, Target] | None = None,
    previews: Path | None = None,
    policies: list[str] | None = None,
    experiments: Experiments | None = None,
    supervision: bool = False,
    body_controls: bool = False,
    heading_control: bool = False,
    body_trials: bool = False,
    locomotion: bool = False,
    disturbances: bool = False,
    driving: bool = False,
    road_sensors: bool = False,
    missions: Missions | None = None,
    warehouse_methods: MethodOptions | None = None,
) -> None:
    session = Session(
        factory,
        Library(root),
        targets,
        policies,
        supervision=supervision,
        body_controls=body_controls,
        heading_control=heading_control,
        body_trials=body_trials,
        locomotion=locomotion,
        disturbances=disturbances,
        driving=driving,
        road_sensors=road_sensors,
        missions=missions,
        warehouse_methods=warehouse_methods,
    )
    with server(
        session, port, origin=origin, login=login, previews=previews, experiments=experiments
    ) as http:
        threading.Thread(target=session.clock, daemon=True).start()
        http.serve_forever()
