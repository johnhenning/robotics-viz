"""Exercise Studio experiment links and a model chooser with no simulator or SSH."""

from pathlib import Path
from threading import Thread

import pytest

from robotics_viz.missions import Runner
from robotics_viz.studio import BODIES, ROAD_MODES, Library, Record, Session, server

PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZsAAAAASUVORK5CYII="


class Cart:
    def step(self) -> Record:
        return dict(
            tick=0,
            t=0,
            ms=1,
            done=None,
            decision="hold",
            reason="yield",
            ego=[1, 0],
            cart=[1, 0],
            prior=[4, 0],
            waypoint=[3, 0],
            goal=[9, 0],
            scan=[],
            objects=[],
            action=[0, 0],
            applied=[0, 0],
            clearance=0.5,
            error=0,
        )

    def close(self) -> None:
        pass


class FakeJobs:
    def __init__(self) -> None:
        self.starts: list[Record] = []
        self.job: Record = dict(
            id="",
            status="idle",
            model="smolvla",
            host="local",
            reason="",
            frame=None,
            count=0,
            models=[
                dict(id="smolvla", label="SmolVLA", hosts=["local", "testbench"]),
                dict(id="pi05", label="π₀.₅", hosts=["testbench"]),
                dict(id="xvla", label="X-VLA", hosts=["testbench"]),
                dict(id="openvla", label="OpenVLA 7B", hosts=[]),
            ],
        )

    def command(self, req: Record) -> Record:
        if req["op"] == "start":
            self.starts.append(req)
            self.job.update(
                id="fixture",
                status="success",
                count=2,
                **{k: req[k] for k in ("model", "host", "text", "task", "seed")},
                frame=dict(
                    tick=1,
                    t=0.05,
                    limit=280,
                    done="goal",
                    ms=1,
                    backend="LIBERO + CUDA",
                    libero=dict(
                        control_mode="absolute",
                        action=[0, 0, 0, -2.2, 2.1, 0, -1],
                        state=[0] * 8,
                        overhead=PNG,
                        wrist=PNG,
                        success=True,
                    ),
                ),
            )
        else:
            assert req["op"] == "status"
        return self.job


class Planner:
    engines: tuple[str, ...] = ("local",)
    learned = True

    def __init__(self) -> None:
        self.jobs = FakeJobs()

    def plan(self, text: str, domain: str, engine: str, frame: Record) -> list[Record]:
        raise AssertionError("Unexpected plan")

    def start(self, episode: object, frame: Record, preview: Record) -> Runner:
        raise AssertionError("Unexpected mission")


@pytest.mark.parametrize("width", [1440, 390])
def test_experiment_pages(tmp_path: Path, width: int) -> None:
    api = pytest.importorskip("playwright.sync_api")
    planner = Planner()
    session = Session(
        lambda m, s: Cart(),
        Library(tmp_path),
        {"Mac mini": lambda m, s, o: Cart()},
        driving=True,
        road_sensors=True,
        missions=planner,
    )
    original = session.generation, session.episode, session.sequence
    menus = {
        "warehouse": ("warehouse",),
        "locomotion": BODIES,
        "driving": ROAD_MODES,
        "grasping": ("grasp",),
    }
    with server(session, 0) as http, api.sync_playwright() as pw:
        worker = Thread(target=http.serve_forever)
        worker.start()
        try:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": width, "height": 900}, is_mobile=width < 600)
            page.set_default_timeout(5000)
            errors = []
            controls = []
            page.on("pageerror", errors.append)
            page.on(
                "request",
                lambda r: controls.append(r.url) if r.url.endswith("/api/control") else None,
            )
            base = f"http://127.0.0.1:{http.server_port}/simulation"
            fits = "document.documentElement.scrollWidth <= innerWidth"
            page.goto(base)
            page.wait_for_selector("#details dd")
            assert page.locator("#experimentNav a").count() == 5
            for name, expected in menus.items():
                link = page.locator(f'#experimentNav [data-experiment="{name}"]')
                link.click()
                assert page.url == base + "/" + name
                page.reload()
                api.expect(link).to_have_attribute("aria-current", "page")
                page.wait_for_selector("#load")
                api.expect(page.locator("#environment option")).to_have_count(len(expected))
                assert set(
                    page.locator("#environment option").evaluate_all(
                        "options => options.map(o => o.value)"
                    )
                ) == set(expected)
                assert page.is_visible("#experimentNote") == (name != "warehouse")
                assert page.is_visible("#player") == (name == "warehouse")
                assert not page.is_visible("#vlaPanel") and page.evaluate(fits)
            page.click('[data-experiment="vla"]')
            assert page.url == base + "/vla"
            page.reload()
            page.wait_for_selector("#vlaStart:enabled")
            page.go_back()
            page.wait_for_selector("#graspOptions")
            page.go_forward()
            page.wait_for_selector("#vlaStart:enabled")
            assert not page.is_visible("#launcher") and not page.is_visible("#player")
            assert page.input_value("#vlaModel") == "smolvla"
            assert page.input_value("#vlaHost") == "local"
            assert page.is_disabled('#vlaModel option[value="openvla"]')
            page.select_option("#vlaHost", "testbench")
            page.select_option("#vlaModel", "xvla")
            assert page.input_value("#vlaHost") == "testbench" and page.is_disabled("#vlaHost")
            assert "Absolute pose" in page.inner_text("#vlaModelInfo")
            assert not planner.jobs.starts
            page.select_option("#vlaTask", "7")
            page.fill("#vlaSeed", "15")
            page.fill("#vlaText", "Move the black bowl")
            page.click("#vlaStart")
            page.wait_for_selector('#vlaStatus[data-status="success"]')
            assert planner.jobs.starts == [
                dict(
                    op="start",
                    host="testbench",
                    model="xvla",
                    text="Move the black bowl",
                    task=7,
                    seed=15,
                )
            ]
            assert "rad" in page.inner_text("#vlaUnits")
            assert "X-VLA" in page.inner_text("#vlaIdentity") and page.evaluate(fits)
            page.goto(base + "#vla")
            page.wait_for_selector('#vlaStatus[data-status="success"]')
            assert page.input_value("#vlaModel") == "xvla" and page.evaluate(fits)
            assert len(planner.jobs.starts) == 1
            assert not controls and not errors
            assert original == (session.generation, session.episode, session.sequence)
            browser.close()
        finally:
            http.shutdown()
            worker.join()
