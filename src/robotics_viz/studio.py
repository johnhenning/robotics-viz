"""Loopback simulation viewer. A trusted Serve proxy owns remote user identity."""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

Record = dict[str, Any]
MODES = ("crossing", "original", "traffic", "changed")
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
        root.mkdir(mode=0o700, parents=True, exist_ok=True)

    def read(self, key: str) -> Record:
        if not re.fullmatch("[a-f0-9]{24}", key):
            raise FileNotFoundError
        path = self.root / (key + ".json")
        if path.is_symlink() or path.stat().st_size > 8_000_000:
            raise FileNotFoundError
        return json.loads(path.read_bytes())

    def catalog(self) -> list[Record]:
        rows = []
        for p in self.root.glob("*.json"):
            try:
                rows.append(self.read(p.stem)["meta"])
            except (FileNotFoundError, ValueError, KeyError):
                continue
        return sorted(rows, key=lambda r: r["created"], reverse=True)

    def save(self, mode: str, seed: int, frames: list[Record], source: str) -> Record:
        if mode not in MODES or not 1 <= len(frames) <= 600:
            raise ValueError("Invalid episode")
        key = secrets.token_hex(12)
        meta = dict(
            id=key,
            created=time.time(),
            source=source,
            mode=mode,
            seed=seed,
            count=len(frames),
            duration=frames[-1]["t"],
            outcome=frames[-1].get("done"),
        )
        raw = encode(dict(meta=meta, frames=frames))
        if len(raw) > 8_000_000:
            raise ValueError("Recording too large")
        temp = self.root / (key + ".part")
        with temp.open("xb") as f:
            f.write(raw)
        temp.replace(self.root / (key + ".json"))
        return meta


class Session:
    """One shared simulation clock. Replays remain entirely in the browser."""

    def __init__(self, factory: Callable[[str, int], Episode], library: Library) -> None:
        self.factory = factory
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

    def reset(self, mode: str, seed: int) -> None:
        if mode not in MODES or type(seed) is not int or not 0 <= seed <= 999999:
            raise ValueError("Invalid scenario")
        episode = self.factory(mode, seed)
        try:
            first = episode.step()
        except Exception:
            episode.close()
            raise
        if self.episode:
            self.episode.close()
        self.episode = episode
        self.frames = [first]
        self.running = self.error = False
        self.generation += 1
        self.mode, self.seed = mode, seed

    def advance(self) -> None:
        if self.frames[-1].get("done") or self.error:
            raise ValueError("Reset the episode first")
        assert self.episode is not None
        try:
            self.frames.append(self.episode.step())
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
                running=self.running,
                speed=self.speed,
                mode=self.mode,
                seed=self.seed,
                error=self.error,
                frame=self.frames[-1],
            )

    def command(self, req: Record) -> Record:
        with self.lock:
            op = req.get("op")
            if req.get("generation") != self.generation:
                raise ValueError("This episode has changed")
            if op == "save":
                snapshot = self.mode, self.seed, list(self.frames)
            else:
                if op == "reset":
                    self.reset(req.get("mode", ""), req.get("seed", -1))
                elif op == "start":
                    if self.frames[-1].get("done") or self.error:
                        raise ValueError("Reset the episode first")
                    self.running = True
                elif op == "pause":
                    self.running = False
                elif op == "step" and not self.running:
                    self.advance()
                elif (
                    op == "speed"
                    and type(req.get("speed")) in (int, float)
                    and req["speed"] in RATE
                ):
                    self.speed = float(req["speed"])
                else:
                    raise ValueError("Invalid command for current state")
                self.sequence += 1
                self.lock.notify_all()
                return self.state()
        return self.library.save(*snapshot, "Mac mini")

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
                    self.advance()
                except Exception:
                    self.running = False
                    self.error = True
                self.sequence += 1
                self.lock.notify_all()
                due = max(due + 1 / (30 * self.speed), time.monotonic())


def server(
    session: Session, port: int, *, origin: str = "", login: str = ""
) -> ThreadingHTTPServer:
    if bool(origin) != bool(login) or (origin and not origin.startswith("https://")):
        raise ValueError("Remote access requires a Serve origin and owner login")
    public = urlsplit(origin)
    mount = public.path.rstrip("/")
    if not re.fullmatch(r"(?:/[a-zA-Z0-9_-]+)*", mount) or public.query or public.fragment:
        raise ValueError("Invalid mount path")
    locals_ = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
    static = Path(__file__).with_name("web")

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
                "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
            )

        def send(self, data: bytes, kind: str = "application/json") -> None:
            self.headers_for(kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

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
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                return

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
            if path in assets:
                filename, kind = assets[path]
                data = (static / filename).read_bytes()
                # Serve strips the path prefix, even for requests without a trailing slash.
                if path == "/" and mount and self.headers.get("Tailscale-User-Login"):
                    data = data.replace(b'"/studio.', b'"' + mount.encode() + b"/studio.")
                self.send(data, kind)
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
            if self.path != "/api/control" or not self.allowed(True):
                self.send_error(403)
                return
            try:
                size = int(self.headers.get("Content-Length", "-1"))
                if not 0 < size <= 1024:
                    raise ValueError("Invalid body")
                req = json.loads(self.rfile.read(size))
                if not isinstance(req, dict):
                    raise ValueError("Expected object")
                self.send(encode(session.command(req)))
            except (TypeError, ValueError, OverflowError):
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
) -> None:
    session = Session(factory, Library(root))
    with server(session, port, origin=origin, login=login) as http:
        threading.Thread(target=session.clock, daemon=True).start()
        http.serve_forever()
