"""Exercise the actual Studio assets on loopback without running a simulator."""

from pathlib import Path
from threading import Thread

import pytest

from robotics_viz.studio import PAGES, Library, Record, Session, server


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
