"""Exercise the actual Studio assets on loopback without running a simulator."""

from pathlib import Path
from threading import Thread

import pytest

from robotics_viz.studio import PAGES, Library, Record, Session, server
from robotics_viz.warehouse import METHOD_FIELDS


class Body:
    def step(self) -> Record:
        return dict(
            tick=0,
            t=0,
            dt=1 / 30,
            steps=0,
            ms=1,
            done=None,
            decision="passive",
            segments=[],
            radii=[],
            body=[0, 0, 1],
            contacts=0,
            reward=0,
        )

    def close(self) -> None:
        pass


@pytest.mark.parametrize("width", [1440, 390])
def test_replay_history(tmp_path: Path, width: int) -> None:
    api = pytest.importorskip("playwright.sync_api")
    library = Library(tmp_path)
    session = Session(lambda mode, seed: Body(), library, {"Mac mini": lambda m, s, o: Body()})
    session.reset("humanoid", 41)
    frame = session.frames[0]
    meta = library.save("humanoid", 41, [frame, dict(frame, tick=1, t=1 / 30)], "fixture")
    with server(session, 0) as http, api.sync_playwright() as pw:
        worker = Thread(target=http.serve_forever)
        worker.start()
        try:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": width, "height": 900})
            page.set_default_timeout(5000)
            errors = []
            page.on("pageerror", errors.append)
            page.goto(f"http://127.0.0.1:{http.server_port}/")
            page.wait_for_selector("#details dd")
            assert set(
                page.locator("#pages a").evaluate_all("links => links.map(a=>a.dataset.page)")
            ) == PAGES | {""}
            if width < 1000:
                page.select_option("#workspace", "simulation")
            else:
                page.click('#pages [data-page="simulation"]')
            page.click("#library")
            page.wait_for_selector("#collection")
            page.click("#stepOnce")
            assert page.url.endswith(f"/simulation#run={meta['id']}&frame=1")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.go_back()
            page.wait_for_selector("#collection", state="hidden")
            assert page.url.endswith("/")
            assert page.locator("#live").get_attribute("aria-pressed") == "true"
            assert page.locator("#timeline").input_value() == "0"
            page.go_forward()
            page.wait_for_selector("#collection")
            assert page.locator("#timeline").input_value() == "1"
            page.click("#datasets")
            page.reload()
            page.wait_for_selector("body.recorded #media")
            page.wait_for_selector(
                '#dataStatus:text-is("No sensor previews installed. Open Recordings for saved simulation runs.")'
            )
            assert page.url.endswith(f"/datasets#run={meta['id']}&frame=1")
            page.go_back()
            page.wait_for_selector("#collection")
            assert page.locator("#timeline").input_value() == "1"
            for key in sorted(PAGES - {"datasets"}):
                if width < 1000:
                    page.select_option("#workspace", key)
                else:
                    page.click(f'#pages [data-page="{key}"]')
                assert page.url.endswith(f"/{key}#run={meta['id']}&frame=1")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert not errors
            browser.close()
        finally:
            http.shutdown()
            worker.join()


class Cart:
    """Small deterministic UI fixture. The first command is filtered to a stop."""

    def __init__(self, mode: str, seed: int, options: Record) -> None:
        self.tick = -1
        self.options = options

    def step(self) -> Record:
        self.tick += 1
        frame: Record = dict(
            tick=self.tick,
            t=self.tick / 30,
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
            action=[0.5, 0],
            applied=(0, 0),
            clearance=0.5,
            error=0,
        )
        if "safety" in self.options:
            frame.update(
                warehouse_methods={k: self.options[k] for k in METHOD_FIELDS if k in self.options},
                controller=self.options.get("controller"),
                guidance=self.options.get("guidance"),
                safety=dict(
                    mode=self.options["safety"],
                    velocity=[0, 0],
                    request=[self.tick, 0],
                    source="controller" if self.tick else "initial",
                    age_ns=0,
                    requested_mps=self.tick,
                    target_mps=0,
                    reason="blocked",
                    gap_m=0.1,
                ),
                reasoning=self.options["reasoning"],
                agent=dict(
                    action="hold",
                    reason="blocked route",
                    policy="search",
                    tools=[dict(name="observe")],
                )
                if self.options["reasoning"] == "agent"
                else None,
            )
        return frame

    def close(self) -> None:
        pass


@pytest.mark.parametrize("width", [1440, 390])
def test_warehouse_audit(tmp_path: Path, width: int) -> None:
    api = pytest.importorskip("playwright.sync_api")
    library = Library(tmp_path)
    session = Session(
        lambda m, s: Body(), library, {"Mac mini": Cart, "Testbench": Cart}, supervision=True
    )
    legacy = Cart("crossing", 41, {})
    old = library.save("crossing", 41, [legacy.step(), legacy.step()], "Testbench")
    apple_options = {"reasoning": "apple", "safety": "supervised"}
    imported = Cart("crossing", 41, {**apple_options, "reasoning": "agent"})
    frames = [imported.step(), imported.step()]
    for frame in frames:
        frame["reasoning"] = "apple"
        frame["agent"]["policy"] = "apple"
    apple = library.save("crossing", 41, frames, "Offline", apple_options)
    with server(session, 0) as http, api.sync_playwright() as pw:
        worker = Thread(target=http.serve_forever)
        worker.start()
        try:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": width, "height": 900})
            page.set_default_timeout(5000)
            errors = []
            page.on("pageerror", errors.append)
            base = f"http://127.0.0.1:{http.server_port}"
            page.goto(base + "/reasoning")
            page.wait_for_selector("#audit")
            assert page.input_value("#safety") == "supervised"
            assert page.locator("#reasoning option").evaluate_all(
                "options => options.map(item => item.value)"
            ) == ["baseline", "agent"]
            page.select_option("#host", "Testbench")
            assert not page.is_visible("#workflow")
            page.click("#load")
            page.wait_for_selector("#audit", state="hidden")
            assert "safety" not in session.options
            page.select_option("#host", "Mac mini")
            page.select_option("#environment", "ant")
            assert not page.is_visible("#workflow")
            page.select_option("#environment", "warehouse")
            page.select_option("#safety", "legacy")
            page.select_option("#reasoning", "agent")
            assert page.input_value("#safety") == "supervised" and page.is_disabled("#safety")
            page.click("#apply")
            page.wait_for_selector("#auditTools span")
            assert "observe" in page.inner_text("#auditTools")
            page.click("#toolEvidence summary")
            page.wait_for_selector('#auditOutput:has-text("observe")')
            page.click("#stepOnce")
            page.wait_for_selector('#requestSpeed:text-is("1.000 m/s")')
            assert page.inner_text("#appliedSpeed") == "0.000 m/s"
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.click("#snapshot")
            page.wait_for_selector('#notice:has-text("Saved")')
            new = library.catalog()[0]
            assert new["options"]["reasoning"] == "agent"
            page.goto(base + f"/control#run={new['id']}&frame=1")
            page.wait_for_selector("#collection")
            assert "Velocity audit" == page.inner_text("#focusTitle")
            assert page.inner_text("#auditAction") == "Lookahead agent · hold"
            assert page.inner_text("#requestSpeed") == "1.000 m/s"
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.goto(base + f"/reasoning#run={old['id']}&frame=1")
            page.wait_for_selector('#context:has-text("No agent audit")')
            assert not page.is_visible("#audit")
            page.goto(base + f"/reasoning#run={apple['id']}&frame=1")
            page.wait_for_selector('#focusTitle:text-is("Apple on-device model decisions")')
            assert page.inner_text("#auditAction") == "Apple on-device model · hold"
            assert not page.is_visible("#modelAudit")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert not errors
            browser.close()
        finally:
            http.shutdown()
            worker.join()


@pytest.mark.parametrize("width", [1440, 390])
def test_recorded_model_usage(tmp_path: Path, width: int) -> None:
    api = pytest.importorskip("playwright.sync_api")
    library = Library(tmp_path)
    session = Session(lambda m, s: Body(), library, {"Mac mini": Cart}, supervision=True)
    with server(session, 0) as http, api.sync_playwright() as pw:
        worker = Thread(target=http.serve_forever)
        worker.start()
        try:
            base = f"http://127.0.0.1:{http.server_port}"
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(
                viewport={"width": width, "height": 900}, is_mobile=width == 390
            )
            page.set_default_timeout(5000)
            errors = []
            page.on("pageerror", errors.append)
            # Fail any external request or write before it ever leaves the browser.
            page.route("**/*", lambda route: route.abort())
            page.route(
                base + "/**",
                lambda route: route.continue_() if route.request.method == "GET" else route.abort(),
            )
            page.on(
                "requestfailed",
                lambda request: (
                    errors.append(request.url)
                    if request.method != "GET" or not request.url.startswith(base + "/")
                    else None
                ),
            )
            options = {"reasoning": "model", "safety": "supervised"}
            for provider, display in (
                ("openai", "OpenAI"),
                ("chatgpt", "ChatGPT plan"),
                ("anthropic", "Anthropic"),
                ("test", "Test"),
                ("injected", "Injected"),
            ):
                cart = Cart("crossing", 41, {**options, "reasoning": "agent"})
                frames = [cart.step(), cart.step(), cart.step()]
                name = provider + '-example<img src="https://example.invalid/leak">'
                for i, frame in enumerate(frames):
                    frame["reasoning"] = "model"
                    frame["agent"]["policy"] = provider
                    frame["agent"]["model"] = dict(
                        provider=provider,
                        name=name,
                        calls=i,
                        limit=1,
                        status="used" if i else "idle",
                        input_tokens=125 * i,
                        output_tokens=6 * i,
                    )
                    if i:
                        frame["agent"]["reason"] = (
                            "Policy selection" if i == 1 else "Policy fallback"
                        )
                        frame["agent"]["model"].update(
                            call_index=1,
                            probabilities={"hold": 0.7, "replan": 0.3},
                            confidence=0.65,
                        )
                meta = library.save("crossing", 41, frames, "Offline", options)
                page.goto(base + f"/reasoning#run={meta['id']}&frame=0")
                page.wait_for_selector('#modelCalls:text-is("0 / 1")')
                assert page.inner_text("#modelProvider") == display
                assert page.inner_text("#modelName") == name
                assert page.locator("#modelAudit img").count() == 0
                assert page.inner_text("#modelInput") == "0"
                assert not page.is_visible("#modelDecision")
                assert page.inner_text("#auditAction") == display + " model · hold"
                page.click("#stepOnce")
                page.wait_for_selector('#modelCalls:text-is("1 / 1")')
                assert page.inner_text("#modelStatus") == "used"
                assert page.inner_text("#modelInput") == "125"
                assert page.inner_text("#modelOutput") == "6"
                assert page.inner_text("#modelHold") == "70.0%"
                assert page.inner_text("#modelReplan") == "30.0%"
                assert page.inner_text("#modelConfidence") == "65.0%"
                assert page.inner_text("#modelDecisionTitle") == "Decision · call 1"
                page.click("#stepOnce")
                page.wait_for_selector("#modelDecision", state="hidden")
                assert page.text_content("#modelConfidence") == ""
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.goto(base + f"/control#run={meta['id']}&frame=1")
                page.wait_for_selector("#modelAudit")
                assert page.inner_text("#modelProvider") == display
                assert page.inner_text("#modelOutput") == "6"
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.click("#live")
            page.wait_for_selector("#workflow")
            assert not page.is_visible("#modelAudit")
            assert not errors
            browser.close()
        finally:
            http.shutdown()
            worker.join()


MENU = {
    "backend": ["cpp", "python"],
    "estimation": ["median", "trimmed-mean"],
    "belief": ["gaussian", "robust"],
    "perception": ["standard", "calibrated", "fixed-gap"],
    "prediction": ["adaptive", "linear", "quadratic"],
    "planning": ["reactive", "pass-memory"],
}


@pytest.mark.parametrize("width", [390, 1440])
def test_method_pages(tmp_path: Path, width: int) -> None:
    api = pytest.importorskip("playwright.sync_api")
    from robotics_viz.experiments import Experiments
    from robotics_viz.methods import methods

    # Install the deterministic CPU geometry fixture under each route to check routing.
    packages = {
        "simulation": "robotics-sim",
        "slam": "slam-baselines",
        "perception": "perception-lab",
        "prediction": "prediction-lab",
        "belief": "robotics-belief",
        "reasoning": "reasoning-lab",
        "planning": "motion-planning-lab",
        "control": "control-lab",
        "runtime": "robotics-runtime",
        "compute": "robotics-bench",
        "datasets": "robotics-viz",
    }
    experiments = Experiments({name: methods() for name in packages.values()})
    session = Session(
        lambda m, s: Body(),
        Library(tmp_path),
        {"Mac mini": Cart, "Testbench": Cart},
        supervision=True,
        warehouse_methods=MENU,
    )
    with server(session, 0, experiments=experiments) as http, api.sync_playwright() as pw:
        worker = Thread(target=http.serve_forever)
        worker.start()
        try:
            browser = pw.chromium.launch(channel="chrome")
            mobile = width == 390
            page = browser.new_page(
                viewport={"width": width, "height": 850}, is_mobile=mobile, has_touch=mobile
            )
            page.set_default_timeout(5000)
            errors = []
            page.on("pageerror", errors.append)
            base = f"http://127.0.0.1:{http.server_port}"
            page.goto(base + "/")
            click = page.tap if mobile else page.click

            def navigate(key: str) -> None:
                if mobile:
                    page.select_option("#workspace", key)
                else:
                    click(f'#pages [data-page="{key}"]')
                page.wait_for_url(base + "/" + key)

            for key, package in packages.items():
                navigate(key)
                click("#methodBench summary")
                page.wait_for_selector("#benchForm")
                assert page.input_value("#benchPackage") == package
                if key == "perception":
                    click("#benchChoices label:first-child")
                    page.fill("#benchSeed", "73")
                if key == "datasets":
                    click("#benchSubmit")
                    page.wait_for_selector("#benchResults")
                    assert "robotics-viz" in page.inner_text("#benchSummary")
                    assert "rmse m" in page.inner_text("#benchTable")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert session.generation == 1 and len(session.frames) == 1
            navigate("perception")
            page.reload()
            click("#methodBench summary")
            page.wait_for_selector("#benchForm")
            assert page.input_value("#benchSeed") == "73"
            assert page.locator("#benchChoices input:checked").count() == 2
            assert not page.is_visible("#benchResults")
            for key, names in MENU.items():
                navigate({"estimation": "slam", "backend": "simulation"}.get(key, key))
                if key == "backend":
                    assert page.input_value("#method-backend") == "cpp"
                page.select_option("#method-" + key, names[-1])
            navigate("reasoning")
            page.select_option("#method-reasoning", "agent")
            assert page.is_disabled("#method-safety")
            navigate("control")
            page.select_option("#method-controller", "mpc")
            assert page.input_value("#controller") == "mpc"
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            click("#applyMethods")
            page.wait_for_selector("#applyMethods:disabled")
            page.wait_for_selector('#currentMethods:has-text("MPC")')
            assert session.options["reasoning"] == "agent"
            assert session.options["controller"] == "mpc"
            assert session.generation == 2
            assert session.frames[0]["warehouse_methods"] == {k: v[-1] for k, v in MENU.items()}
            navigate("slam")
            assert page.input_value("#method-estimation") == "trimmed-mean"
            assert "Trimmed mean" in page.inner_text("#details")
            page.select_option("#host", "Testbench")
            assert not page.is_visible("#liveMethods")
            click("#load")
            page.wait_for_selector('#subtitle:has-text("TESTBENCH")')
            assert not session.options.keys() & MENU.keys()
            assert not errors
            browser.close()
        finally:
            http.shutdown()
            worker.join()


def test_warehouse_menu_and_frame_confirmation(tmp_path: Path) -> None:
    from robotics_viz.studio import DEFAULTS

    class Unconfirmed(Cart):
        def step(self) -> Record:
            frame = super().step()
            if self.tick or self.mode_changed:
                frame.pop("warehouse_methods", None)
            return frame

        mode_changed = False

    library = Library(tmp_path)
    session = Session(
        lambda m, s: Body(),
        library,
        {"Mac mini": Unconfirmed, "Testbench": Cart},
        supervision=True,
        warehouse_methods=MENU,
    )
    state = session.state()
    assert state["warehouse_methods"] == MENU
    state["warehouse_methods"]["belief"].clear()
    assert session.warehouse_methods == MENU
    assert state["frame"]["warehouse_methods"] == {k: v[0] for k, v in MENU.items()}
    for bad in (
        {"estimation": "external:factory"},
        {"belief": True},
        {"planning": "dijkstra"},
        {"prediction": "model"},
        {"perception": ["standard"]},
        {"plugin": "unsafe:path"},
    ):
        with pytest.raises(ValueError):
            session.reset("crossing", 1, options={**session.options, **bad})
    for mode, target in (("ant", "Mac mini"), ("crossing", "Testbench")):
        with pytest.raises(ValueError):
            session.reset(mode, 1, target, {**DEFAULTS, "perception": "calibrated"})
    assert session.generation == 1
    # An older client can still use the previous schema and receives defaults.
    session.reset("changed", 1, options=DEFAULTS)
    assert session.options["prediction"] == "adaptive"
    verified = session.state()
    Unconfirmed.mode_changed = True
    with pytest.raises(RuntimeError, match="confirm selected"):
        session.reset("crossing", 2, options={**session.options, "estimation": "trimmed-mean"})
    assert session.state() == verified
    with pytest.raises(RuntimeError, match="confirm selected"):
        session.advance()
    assert session.error and len(session.frames) == 1
    for invalid in (
        {"belief": []},
        {"reasoning": ["model"]},
        {"planning": ["path:provider"]},
        {"prediction": ["a", "a"]},
    ):
        with pytest.raises(ValueError):
            Session(
                lambda m, s: Body(),
                library,
                {"Mac mini": Cart},
                supervision=True,
                warehouse_methods=invalid,
            )


@pytest.mark.parametrize("width", [1440, 390])
@pytest.mark.parametrize("heading", [False, True])
def test_body_controls(tmp_path: Path, width: int, heading: bool) -> None:
    api = pytest.importorskip("playwright.sync_api")

    class Articulated(Body):
        def __init__(self, mode: str, seed: int, options: Record) -> None:
            self.options = options

        def step(self) -> Record:
            frame = super().step()
            if "backend" in self.options:
                frame.update(
                    backend=self.options["backend"],
                    decision=self.options["policy"],
                    segments=[[[0, 0, 0.5], [0, 0, 0.5]]],
                    radii=[0.25],
                    episode_return=12.25,
                    forward_m=1.25,
                )
                if self.options["policy"] == "heading":
                    frame["lateral_m"] = -0.25 if self.options["backend"] == "cpp" else 0.75
            return frame

    library = Library(tmp_path)
    session = Session(
        lambda m, s: Body(),
        library,
        {"Mac mini": Articulated, "Testbench": Articulated},
        body_controls=True,
        heading_control=heading,
    )
    session.reset("ant", 41)
    with server(session, 0) as http, api.sync_playwright() as pw:
        worker = Thread(target=http.serve_forever)
        worker.start()
        try:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": width, "height": 900})
            page.set_default_timeout(5000)
            errors = []
            page.on("pageerror", errors.append)
            page.goto(f"http://127.0.0.1:{http.server_port}/control")
            page.wait_for_selector('#details:has-text("C++")')
            assert page.input_value("#bodyBackend") == "cpp"
            # A sphere projects to a point. Its shadow must keep a positive
            # radius even during a transiently collapsed layout.
            page.locator("#scene").evaluate("c => { c.style.height = '32px'; }")
            page.click("#flat")
            page.wait_for_function("document.getElementById('scene').height === 32")
            page.locator("#scene").evaluate("c => { c.style.height = ''; }")
            page.click("#flat")
            page.wait_for_function("document.getElementById('scene').height > 80")
            assert not errors
            option = "#policy option[value=heading]"
            assert page.is_disabled(option) is not heading
            assert "Lateral" not in page.inner_text("#details")
            if heading:
                page.select_option("#policy", "heading")
                assert "30%" in page.inner_text("#policyInfo")
                assert page.is_visible("#effort")
                page.click("#load")
                page.wait_for_selector('#details:has-text("-0.25")')
                assert page.inner_text("#focusTitle") == "Ant heading feedback"
                assert "Open-loop" not in page.inner_text("#context")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                assert session.options["policy"] == "heading"
                page.select_option("#bodyBackend", "python")
                page.click("#load")
                page.wait_for_selector('#details:has-text("+0.75")')
                assert session.options["backend"] == "python"
                for env in ("swimmer", "humanoid", "warehouse"):
                    page.select_option("#environment", env)
                    assert page.is_disabled(option) and page.input_value("#policy") == "passive"
                    page.select_option("#environment", "ant")
                    page.select_option("#policy", "heading")
                page.select_option("#host", "Testbench")
                assert page.is_disabled(option) and page.input_value("#policy") == "passive"
                page.select_option("#host", "Mac mini")
            page.select_option("#bodyBackend", "python")
            page.select_option("#policy", "gait")
            assert page.is_visible("#effort") and "Experimental" in page.inner_text("#policyInfo")
            page.click("#load")
            page.wait_for_selector('#details:has-text("gait")')
            assert "Python" in page.inner_text("#details")
            assert "Lateral" not in page.inner_text("#details")
            assert "Episode return" in page.inner_text("#details")
            assert "1.25" in page.inner_text("#details")
            assert session.options["policy"] == "gait" and session.options["backend"] == "python"
            page.select_option("#environment", "humanoid")
            assert page.input_value("#policy") == "passive"
            assert page.is_disabled('#policy option[value="gait"]')
            page.select_option("#environment", "swimmer")
            page.select_option("#policy", "gait")
            page.select_option("#host", "Testbench")
            assert page.input_value("#policy") == "passive"
            assert not page.is_visible("#bodyBackend")
            page.click("#load")
            page.wait_for_selector('#subtitle:has-text("TESTBENCH")')
            assert "backend" not in session.options
            assert "Episode return" not in page.inner_text("#details")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

            # Imported recordings remain inspectable even on older live workers.
            opts = dict(policy="heading", backend="cpp", effort=0.3)
            frame = Articulated("ant", 41, opts).step()
            saved = library.save("ant", 41, [frame], "fixture", opts)
            page.goto(f"http://127.0.0.1:{http.server_port}/control#run={saved['id']}&frame=0")
            page.reload()
            page.wait_for_selector('body.recorded #details:has-text("-0.25")')
            assert page.inner_text("#focusTitle") == "Ant heading feedback"
            assert session.target == "Testbench" and session.options["policy"] == "passive"
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert not errors
            browser.close()
        finally:
            http.shutdown()
            worker.join()


@pytest.mark.parametrize("width", [1440, 390])
def test_tqc_heading_ramp(tmp_path: Path, width: int) -> None:
    api = pytest.importorskip("playwright.sync_api")

    class Runner(Body):
        def __init__(self, mode: str, seed: int, options: Record) -> None:
            self.options = options

        def step(self) -> Record:
            frame = dict(super().step(), decision=self.options["policy"])
            if "backend" in self.options:
                frame["backend"] = self.options["backend"]
            if frame["decision"] in ("tqc", "tqc-ramp"):
                frame.update(
                    actor_sha256="tqc-weights",
                    revision="tqc-revision",
                    episode_return=41,
                    forward_m=2,
                    lateral_m=-0.5,
                    inference_ms=1,
                )
            return frame

    library = Library(tmp_path)
    session = Session(
        lambda m, s: Body(),
        library,
        {"Mac mini": Runner, "Testbench": Runner},
        ["tqc", "tqc-ramp", "ppo"],
        body_controls=True,
    )
    session.reset("ant", 41)
    with server(session, 0) as http, api.sync_playwright() as pw:
        worker = Thread(target=http.serve_forever)
        worker.start()
        try:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": width, "height": 900})
            page.set_default_timeout(5000)
            errors = []
            page.on("pageerror", errors.append)
            url = f"http://127.0.0.1:{http.server_port}/control"
            page.goto(url)
            page.wait_for_selector('#details:has-text("C++")')
            assert not page.is_visible("#friction")
            assert page.is_disabled('#policy option[value="stride"]')
            option = '#policy option[value="tqc-ramp"]'
            assert page.is_disabled(option)
            page.select_option("#environment", "humanoid")
            assert page.input_value("#policy") == "tqc"
            page.select_option("#policy", "tqc-ramp")
            assert "Experimental" in page.inner_text("#policyInfo")
            assert not page.is_visible("#effort")
            for backend, label in (("cpp", "C++"), ("python", "Python")):
                page.select_option("#bodyBackend", backend)
                page.click("#load")
                page.wait_for_selector(f'#details:has-text("Heading ramp"):has-text("{label}")')
                assert session.options["backend"] == backend
                assert session.options["policy"] == "tqc-ramp"
                assert "200 steps" in page.inner_text("#context")
                assert "-0.50" in page.inner_text("#details")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.select_option("#host", "Testbench")
            assert page.is_disabled(option) and page.input_value("#policy") == "passive"
            assert not page.is_disabled('#policy option[value="tqc"]')
            saved = library.save("humanoid", 41, session.frames, "fixture", session.options)
            page.goto(f"{url}#run={saved['id']}&frame=0")
            page.reload()
            page.wait_for_selector('body.recorded #details:has-text("Heading ramp")')
            assert "200 steps" in page.inner_text("#context")
            assert not errors
            browser.close()
        finally:
            http.shutdown()
            worker.join()


@pytest.mark.parametrize("width", [1440, 390])
@pytest.mark.parametrize("locomotion", [False, True])
def test_body_trials(tmp_path: Path, width: int, locomotion: bool) -> None:
    api = pytest.importorskip("playwright.sync_api")

    class Runner(Body):
        def __init__(self, mode: str, seed: int, options: Record) -> None:
            self.opts = options

        def step(self) -> Record:
            frame = dict(
                super().step(), decision=self.opts["policy"], backend=self.opts.get("backend")
            )
            if "friction" in self.opts:
                frame.update(
                    friction=self.opts["friction"],
                    payload=self.opts["payload"],
                    payload_kg=6 * self.opts["payload"],
                    impulse_y=self.opts.get("impulse_y", 0),
                    applied_y=0,
                    control_rms=0.123,
                )
            for name in ("impulse_step", "payload_offset_m"):
                if name in self.opts:
                    frame[name] = self.opts[name]
            if frame["decision"] == "traction":
                frame.update(traction_mode="sampling", contact_ratio=None)
            if frame["decision"] == "tqc-identify":
                frame.update(identified_payload=0.125, identified_offset_m=-0.05)
            if frame["decision"] in ("tqc-load", "tqc-identify"):
                frame["estimated_payload"] = 0.124
            if frame["decision"] in (
                "tqc-soft",
                "tqc-ballast",
                "tqc-mirror",
                "tqc-track",
                "tqc-load",
                "tqc-identify",
            ):
                frame.update(
                    actor_sha256="tqc-weights",
                    revision="tqc-revision",
                    episode_return=41,
                    forward_m=2,
                    lateral_m=-0.5,
                    inference_ms=1,
                )
            return frame

    library = Library(tmp_path)
    session = Session(
        lambda m, s: Body(),
        library,
        {"Mac mini": Runner, "Testbench": Runner},
        [
            "tqc",
            "tqc-soft",
            "tqc-ballast",
            "tqc-mirror",
            "tqc-track",
            "tqc-load",
            "tqc-identify",
            "traction",
        ],
        body_controls=True,
        body_trials=True,
        locomotion=locomotion,
        disturbances=locomotion,
    )
    session.reset("ant", 41)
    with server(session, 0) as http, api.sync_playwright() as pw:
        worker = Thread(target=http.serve_forever)
        worker.start()
        try:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": width, "height": 900})
            page.set_default_timeout(5000)
            errors = []
            page.on("pageerror", errors.append)
            url = f"http://127.0.0.1:{http.server_port}/control"
            page.goto(url)
            page.wait_for_selector('#details:has-text("C++")')
            assert page.input_value("#friction") == "1"
            assert page.input_value("#payload") == "0"
            assert not page.is_visible("#impulse_y")
            page.select_option("#policy", "stride")
            assert "60%" in page.inner_text("#policyInfo")
            assert page.input_value("#effort") == "0.3"
            page.select_option("#effort", "0.6")
            page.select_option("#friction", "0.4")
            page.select_option("#payload", "0.02")
            page.click("#load")
            page.wait_for_selector('#focusTitle:has-text("Ant stride feedback")')
            assert session.options["effort"] == 0.6 and "impulse_y" not in session.options
            assert "2% · 0.12 kg" in page.inner_text("#details")
            assert "0.123" in page.inner_text("#details")
            assert "Y impulse" not in page.inner_text("#details")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            sprint = '#policy option[value="sprint"]'
            track = '#policy option[value="tqc-track"]'
            load = '#policy option[value="tqc-load"]'
            heavier = ['#payload option[value="0.125"]', '#payload option[value="0.15"]']
            high = '#effort option[value="0.8"]'
            assert page.is_disabled(sprint) is not locomotion
            assert page.is_disabled('#policy option[value="traction"]') is not locomotion
            assert page.is_disabled(high) is not locomotion
            assert page.locator(track).count() == int(locomotion)
            assert page.locator(load).count() == int(locomotion)
            assert all(page.is_disabled(opt) for opt in heavier)
            if locomotion:
                assert page.is_disabled(track) and page.is_disabled(load)
                page.select_option("#effort", "0.8")
                page.click("#load")
                page.wait_for_selector('#details:has-text("0.8")')
                assert session.options["policy"] == "stride"
                page.select_option("#policy", "sprint")
                assert page.input_value("#effort") == "0.8"
                assert "80%" in page.inner_text("#policyInfo")
                page.click("#load")
                page.wait_for_selector('#focusTitle:has-text("Ant sprint feedback")')
                assert session.options["effort"] == 0.8
                assert "slick ground" in page.inner_text("#context")
                page.select_option("#policy", "traction")
                page.select_option("#friction", "0.3")
                page.click("#load")
                page.wait_for_selector('#details:has-text("Sampling")')
                assert "64 steps" in page.inner_text("#context")
                assert session.options["friction"] == 0.3
                page.select_option("#friction", "0.4")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.select_option("#host", "Testbench")
                assert page.is_disabled(sprint) and page.is_disabled(high)
                assert page.input_value("#policy") == "passive"
                assert page.input_value("#effort") == "0.3"
                page.select_option("#host", "Mac mini")
                page.select_option("#effort", "0.8")
            page.select_option("#environment", "humanoid")
            assert page.is_disabled(sprint) and page.is_disabled(high)
            assert page.input_value("#effort") == ("0.3" if locomotion else "0.6")
            assert page.is_disabled('#policy option[value="stride"]')
            assert page.input_value("#policy") == "tqc"
            assert all(page.is_disabled(opt) is not locomotion for opt in heavier)
            page.select_option("#policy", "tqc-soft")
            page.select_option("#impulse_y", "-15")
            assert page.is_visible("#impulse_step") is locomotion
            assert not page.is_visible("#effort")
            page.click("#load")
            page.wait_for_selector('#details:has-text("Soft start"):has-text("-15 N·s")')
            assert session.options["impulse_y"] == -15
            assert "100 steps" in page.inner_text("#context")
            assert "0 N·s" in page.inner_text("#details")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            first = session.frames[0]
            pulse = dict(first, t=0.6, steps=40, tick=20, applied_y=-15)
            saved = library.save("humanoid", 41, [first, pulse], "fixture", session.options)
            page.select_option("#policy", "tqc-mirror")
            page.click("#load")
            page.wait_for_selector('#details:has-text("Mirror recovery")')
            assert "−0.85 m/s" in page.inner_text("#context")
            if locomotion:
                page.select_option("#policy", "tqc-track")
                page.click("#load")
                page.wait_for_selector('#details:has-text("Recovery tracking")')
                assert page.inner_text("#focusTitle") == "Humanoid feedback policy"
                assert "step 221" in page.inner_text("#context")
                assert session.options["impulse_y"] == -15
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                assert "Estimated payload" not in page.inner_text("#details")
                page.select_option("#policy", "tqc-load")
                page.select_option("#payload", "0.125")
                page.click("#load")
                page.wait_for_selector('#details:has-text("Load estimate")')
                assert "12.5% · 0.75 kg" in page.inner_text("#details")
                assert "Estimated payload" in page.inner_text("#details")
                assert "12.4%" in page.inner_text("#details")
                assert "12–15%" in page.inner_text("#context")
                page.select_option("#policy", "tqc-identify")
                page.select_option("#payload_offset_m", "-0.05")
                page.select_option("#impulse_step", "55")
                page.click("#load")
                page.wait_for_selector('#details:has-text("Estimated position")')
                assert "5 cm back" in page.inner_text("#details")
                assert "12.50%" in page.inner_text("#details")
                assert session.options["payload_offset_m"] == -0.05
                assert session.options["impulse_step"] == 55
                page.select_option("#impulse_y", "0")
                assert not page.is_visible("#impulse_step")
                page.select_option("#payload", "0")
                assert not page.is_visible("#payload_offset_m")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.select_option("#policy", "tqc-mirror")
                page.select_option("#payload", "0.15")
                page.click("#load")
                page.wait_for_selector('#details:has-text("15% · 0.90 kg")')
                assert "Estimated payload" not in page.inner_text("#details")
                page.select_option("#environment", "ant")
                assert page.input_value("#payload") == "0"
                page.select_option("#environment", "humanoid")
            page.select_option("#policy", "tqc-ballast")
            page.select_option("#payload", "0.1")
            page.select_option("#bodyBackend", "python")
            page.click("#load")
            page.wait_for_selector('#details:has-text("Payload compensation"):has-text("Python")')
            assert "10% · 0.60 kg" in page.inner_text("#details")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.select_option("#host", "Testbench")
            assert page.input_value("#policy") == "passive"
            assert page.is_disabled('#policy option[value="tqc-soft"]')
            assert page.is_disabled('#policy option[value="tqc-ballast"]')
            assert page.is_disabled('#policy option[value="tqc-mirror"]')
            if locomotion:
                assert page.is_disabled(track) and page.is_disabled(load)
                assert all(page.is_disabled(opt) for opt in heavier)
            assert all(not page.is_visible(key) for key in ("#friction", "#payload", "#impulse_y"))
            page.select_option("#host", "Mac mini")
            page.select_option("#environment", "swimmer")
            assert not page.is_visible("#friction")
            page.click("#load")
            page.wait_for_selector('#focusTitle:has-text("Open-loop")')
            assert "friction" not in session.options
            page.goto(f"{url}#run={saved['id']}&frame=1")
            page.reload()
            page.wait_for_selector('body.recorded #details:has-text("Soft start")')
            assert page.inner_text("#details").count("-15 N·s") == 2
            assert "0.40" in page.inner_text("#details")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            # A recording remains inspectable even without local policy support.
            for mode, policy, title, text in (
                ("ant", "sprint", "Ant sprint feedback", "slick ground"),
                ("ant", "traction", "Ant traction feedback", "64 steps"),
                ("humanoid", "tqc-identify", "Humanoid feedback policy", "first motion"),
                ("humanoid", "tqc-track", "Humanoid feedback policy", "step 221"),
                ("humanoid", "tqc-load", "Humanoid feedback policy", "12–15%"),
            ):
                opts = dict(
                    policy=policy,
                    backend="cpp",
                    effort=0.8 if mode == "ant" else 0.3,
                    friction=1,
                    payload=0.125 if policy == "tqc-load" else 0,
                )
                frame = Runner(mode, 41, opts).step()
                record = library.save(mode, 41, [frame], "fixture", opts)
                page.goto(f"{url}#run={record['id']}&frame=0")
                page.reload()
                page.wait_for_selector(f'body.recorded #context:has-text("{text}")')
                assert page.inner_text("#focusTitle") == title
                if policy == "tqc-load":
                    assert "12.4%" in page.inner_text("#details")
                assert session.mode == "swimmer"
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert not errors
            browser.close()
        finally:
            http.shutdown()
            worker.join()


class Road(Cart):
    def __init__(self, mode: str, seed: int, options: Record) -> None:
        super().__init__(mode, seed, options)
        self.mode = mode

    def step(self) -> Record:
        self.tick += 1
        x = self.tick / 3
        ego = dict(id="ego", kind="ego", x=x, y=-1.8, yaw=0, speed=10, length=4.5, width=1.8)
        traffic = [
            dict(ego, id="lead", kind="car", x=12 + x, speed=8),
            dict(
                ego, id="walker", kind="person", x=6, y=1, yaw=1.57, speed=1, length=0.6, width=0.6
            ),
        ]
        road = dict(
            mode=self.mode,
            **self.options,
            ego=ego,
            actors=traffic,
            signal="green" if self.mode == "city" else "none",
            goal_x=100,
            accel=-1.0,
            steering=0.02,
            target_speed=8.0,
            path=[[x, -1.8], [x + 22, -1.8]],
        )
        return dict(
            road=road,
            backend="cpp",
            decision="follow",
            clearance=7.5,
            tick=self.tick,
            limit=590,
            t=self.tick / 30,
            dt=1 / 30,
            ms=0.2,
            done=None,
        )


@pytest.mark.parametrize("width", [1440, 390])
def test_driving_live_and_recorded(tmp_path: Path, width: int) -> None:
    from robotics_viz.studio import DRIVING

    api = pytest.importorskip("playwright.sync_api")
    library = Library(tmp_path)

    def local(mode: str, seed: int, options: Record) -> Cart:
        return (Road if mode in DRIVING else Cart)(mode, seed, options)

    session = Session(
        lambda m, s: Body(), library, {"Mac mini": local, "Testbench": Cart}, driving=True
    )
    with server(session, 0) as http, api.sync_playwright() as pw:
        worker = Thread(target=http.serve_forever)
        worker.start()
        try:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(
                viewport={"width": width, "height": 900}, is_mobile=width == 390
            )
            page.set_default_timeout(5000)
            errors = []
            page.on("pageerror", errors.append)
            base = f"http://127.0.0.1:{http.server_port}"
            page.goto(base + "/simulation")
            page.wait_for_selector("#details dd")
            assert not page.is_visible("#roadOptions")
            page.select_option("#host", "Testbench")
            for i, mode in enumerate(DRIVING):
                page.select_option("#environment", mode)
                assert page.input_value("#host") == "Mac mini" and page.is_disabled("#host")
                assert not page.is_visible("#navOptions") and not page.is_visible("#bodyOptions")
                profile, density = ("normal", "standard") if i % 2 else ("cautious", "busy")
                page.select_option("#profile", profile)
                page.select_option("#density", density)
                with page.expect_response("**/api/control") as reset:
                    page.click("#load")
                state = reset.value.json()
                assert state["mode"] == mode and state["target"] == "Mac mini"
                assert state["options"] == {"profile": profile, "traffic": density}
                title = page.inner_text(f'#environment option[value="{mode}"]')
                api.expect(page.locator("#focusTitle")).to_have_text(title)
                assert page.is_disabled("#jog button") and not page.is_visible("#rays")
                assert page.input_value("#timeline") == "0"
                assert page.inner_text("#velocity") == "36.0"
                assert density in page.inner_text("#details")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            scene = page.locator("#scene")

            def pixels() -> str:
                return scene.evaluate("canvas => canvas.toDataURL()")

            initial = pixels()
            page.click("#flat")
            assert pixels() != initial
            for selector in ("#route", "#forecast", "#roadLabels"):
                before = pixels()
                page.uncheck(selector)
                assert pixels() != before
                page.check(selector)
            page.click("#stepOnce")
            api.expect(page.locator("#timeline")).to_have_value("1")
            page.click("#snapshot")
            page.wait_for_selector('#notice:has-text("Saved")')
            saved = library.catalog()[0]
            assert saved["mode"] == "braking" and saved["options"] == session.options
            page.select_option("#environment", "warehouse")
            assert page.is_enabled("#host") and not page.is_visible("#roadOptions")
            page.select_option("#host", "Testbench")
            page.once("dialog", lambda dialog: dialog.accept())
            page.click("#load")
            page.wait_for_selector('#subtitle:has-text("TESTBENCH")')
            page.goto(base + f"/control#run={saved['id']}&frame=0")
            page.wait_for_selector('body.recorded #details:has-text("cautious")')
            page.click("#stepOnce")
            assert page.url.endswith(f"#run={saved['id']}&frame=1")
            assert page.input_value("#timeline") == "1"
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert session.mode == "crossing" and session.target == "Testbench"
            assert not errors
            browser.close()
        finally:
            http.shutdown()
            worker.join()
