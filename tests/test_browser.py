"""Browser tests: open the real page in headless Chrome and check the switches and the queued changes.

Chrome is driven through the DevTools protocol over two OS pipes (--remote-debugging-pipe), so this needs
only the standard library. It needs Chrome (or Chromium) and internet access (Pyodide and Three.js come
from a CDN); without either, the tests are skipped, not failed.

Run only these:    python -m pytest tests/test_browser.py -v
Skip them:         python -m pytest -m "not browser"
"""

import fcntl
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time

import pytest

import serve

pytestmark = pytest.mark.browser

CHROME = next((shutil.which(n) for n in ("google-chrome", "chromium", "chromium-browser") if shutil.which(n)), None)
GOLD = "rgb(247, 215, 79)"          # --on
GREY = "rgb(139, 152, 168)"         # --muted


class Chrome:
    """Headless Chrome with one page. js(expr) runs JavaScript in the page and returns its value."""

    def __init__(self):
        self.profile = tempfile.mkdtemp(prefix="chrome-test-")
        to_chrome_r, self.to_chrome = os.pipe()           # Chrome reads commands on its fd 3 ...
        self.from_chrome, from_chrome_w = os.pipe()       # ... and writes replies on its fd 4
        def fds():                                        # runs in the child, just before Chrome starts
            r = fcntl.fcntl(to_chrome_r, fcntl.F_DUPFD, 10)   # copy both above 10 first, so putting one
            w = fcntl.fcntl(from_chrome_w, fcntl.F_DUPFD, 10) # on fd 3 cannot overwrite the other
            os.dup2(r, 3)
            os.dup2(w, 4)
        self.proc = subprocess.Popen(
            [CHROME, "--headless=new", "--remote-debugging-pipe", "--window-size=1400,900", "--no-first-run",
             f"--user-data-dir={self.profile}", "about:blank"],
            preexec_fn=fds, pass_fds=(3, 4),              # keep fds 3 and 4 open in the child
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.close(to_chrome_r)
        os.close(from_chrome_w)
        self.buffer, self.next_id, self.session = b"", 0, None
        target = self.send("Target.createTarget", url="about:blank")["targetId"]
        self.session = self.send("Target.attachToTarget", targetId=target, flatten=True)["sessionId"]

    def send(self, method, **params):
        """Send one command and wait for its reply (messages are JSON, each ended by a zero byte)."""
        self.next_id += 1
        message = {"id": self.next_id, "method": method, "params": params}
        if self.session:
            message["sessionId"] = self.session
        os.write(self.to_chrome, json.dumps(message).encode() + b"\0")
        while True:
            while b"\0" not in self.buffer:
                chunk = os.read(self.from_chrome, 1 << 16)
                if not chunk:
                    raise RuntimeError("Chrome closed the pipe")
                self.buffer += chunk
            raw, self.buffer = self.buffer.split(b"\0", 1)
            reply = json.loads(raw)
            if reply.get("id") == self.next_id:          # anything else is an event: ignore it
                if "error" in reply:
                    raise RuntimeError(reply["error"])
                return reply["result"]

    def js(self, expression):
        result = self.send("Runtime.evaluate", expression=expression, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in result:
            raise RuntimeError(result["exceptionDetails"])
        return result["result"].get("value")

    def wait_for(self, expression, timeout=120):
        end = time.time() + timeout
        while time.time() < end:
            if self.js(expression):
                return True
            time.sleep(0.25)
        return False

    def close(self):
        self.proc.terminate()
        self.proc.wait(timeout=10)
        shutil.rmtree(self.profile, ignore_errors=True)


# Small JavaScript helpers used by the tests.
E = "document.getElementById"
CLICK = lambda id: f"{E}('{id}').click()"
TEXT = lambda id: f"{E}('{id}').textContent"
# Set an input's value the way a person would (fires the same 'input' and 'change' events).
TYPE = lambda id, v: (f"(() => {{ const el = {E}('{id}'); el.value = {json.dumps(str(v))};"
                      f" el.dispatchEvent(new Event('input', {{bubbles: true}}));"
                      f" el.dispatchEvent(new Event('change', {{bubbles: true}})); }})()")
# The padlock that queued.js puts right after an input (or after a switch's label).
LOCK_SHOWN = lambda id: (f"(() => {{ const el = {E}('{id}'); const icon = (el.closest('label.chk') || el).nextElementSibling;"
                         f" return !!icon && icon.classList.contains('q-lock') && !icon.hasAttribute('hidden'); }})()")
QUEUED_IDS = ["lat", "lon", "speed", "tr-on", "tr-angle-num", "mc-n", "mc-seed", "mc-pdop", "mc-window", "mc-lcm"]


@pytest.fixture(scope="module")
def page():
    if CHROME is None:
        pytest.skip("Chrome/Chromium not installed")
    server = serve.make_server(port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    chrome = Chrome()
    try:
        chrome.send("Page.navigate", url=f"http://127.0.0.1:{server.server_address[1]}/")
        if not chrome.wait_for("document.getElementById('loader')?.classList.contains('done') || false"):
            pytest.skip("the page did not load (no internet for Pyodide / Three.js?)")
        yield chrome
    finally:
        chrome.close()
        server.shutdown()
        server.server_close()


def test_switches_are_drawn_as_switches(page):
    assert page.js("document.querySelectorAll('input.switch[role=switch]').length") == 11
    assert page.js(f"getComputedStyle({E}('set-sun')).backgroundColor") == GOLD          # on: gold track
    assert page.js(f"getComputedStyle({E}('mc-viz')).borderColor") == GREY               # off: grey outline
    for id in QUEUED_IDS:                                                                 # no run: no padlocks
        assert not page.js(LOCK_SHOWN(id)), id


def test_geostationary_greys_out_elliptical_with_a_reason(page):
    page.js(CLICK("cs-geo"))                                          # Geostationary on
    assert page.js(f"{E}('cs-ell').disabled")
    assert not page.js(f"{E}('cs-ell-why').hidden")
    page.js(CLICK("cs-geo"))                                          # and off again
    assert not page.js(f"{E}('cs-ell').disabled")
    assert page.js(f"{E}('cs-ell-why').hidden")


def test_changes_during_a_run_are_queued_until_it_ends(page):
    # Start a long, paced run (visualization on: about 200 trials/s), once the Monte Carlo worker is ready.
    # Opening the Monte Carlo tab starts loading the worker.
    page.js(CLICK("tab-btn-mc"))
    page.js(f"{E}('mc-viz').checked || {CLICK('mc-viz')}")
    page.js(TYPE("mc-n", 1000000))
    assert page.wait_for(f"!{E}('mc-run').disabled"), "the Monte Carlo worker did not get ready"
    page.js(CLICK("mc-run"))
    assert page.wait_for(f"{TEXT('mc-run')} === 'Cancel'", timeout=60), "the run did not start"

    # Everything queueable stays usable and shows a padlock; the time controls are hard-locked with a reason.
    for id in QUEUED_IDS:
        if id != "tr-angle-num":                                      # the wall angle needs the valley on (below)
            assert not page.js(f"{E}('{id}').disabled"), id
        assert page.js(LOCK_SHOWN(id)), id
    for id in ("date", "time", "play"):
        assert page.js(f"{E}('{id}').disabled"), id
    assert not page.js(f"{E}('time-lock-note').hidden")

    # Valley: a queued change shows the warning but does not touch the live view.
    tr_msg = page.js(TEXT("tr-msg"))
    page.js(CLICK("tr-on"))
    assert "open sky (no valley)" in page.js(TEXT("tr-queued"))
    assert not page.js(f"{E}('tr-angle').disabled")                   # the wall angle can now be set, mid-run
    page.js(TYPE("tr-angle", 30))                                     # moving the slider also counts
    assert page.js(f"{E}('tr-angle-num').value") == "30"
    assert page.js(TEXT("tr-msg")) == tr_msg                          # live terrain unchanged
    page.js(CLICK("tr-on"))
    page.js(TYPE("tr-angle", 20))
    assert page.js(TEXT("tr-queued")) == ""                           # back to the run's values: nothing queued
    page.js(CLICK("tr-on"))
    page.js(TYPE("tr-angle", 30))                                     # queue: valley on, 30° walls

    # Run settings: the window box and the legend keep the run's values.
    window_days = page.js(f"{E}('mc-window').value")
    legend = page.js(TEXT("mc-legend-mid"))
    page.js(CLICK("mc-lcm"))
    page.js(TYPE("mc-pdop", 3))
    page.js(TYPE("mc-seed", 7))
    warning = page.js(TEXT("mc-queued"))
    for words in ("the typed window", "PDOP ≤ 6", "a random seed"):
        assert words in warning, (words, warning)
    assert page.js(f"{E}('mc-window').value") == window_days
    assert page.js(TEXT("mc-legend-mid")) == legend

    # Receiver and speed.
    page.js(TYPE("lat", 10))
    assert "Queued" in page.js(TEXT("live-queued"))
    page.js(TYPE("speed", 60))
    assert "Queued" in page.js(TEXT("speed-queued"))

    # Constellation: colours can change, the rest is locked.
    assert not page.js(f"document.querySelector('#cs-list input[data-act=grp-color]').disabled")
    assert page.js(f"document.querySelector('#cs-list input[data-act=grp-toggle]').disabled")
    assert not page.js(f"{E}('cs-lock-note').hidden")

    # End the run: every queued change takes effect and the warnings and padlocks go away.
    page.js(CLICK("mc-run"))                                          # Cancel
    assert page.wait_for(f"{TEXT('mc-run')} === 'Run'", timeout=20)
    for warn in ("tr-queued", "mc-queued", "live-queued", "speed-queued"):
        assert page.js(TEXT(warn)) == "", warn
    for id in QUEUED_IDS:
        assert not page.js(LOCK_SHOWN(id)), id
    assert "30°" in page.js(TEXT("tr-msg"))                           # queued valley applied
    assert page.js(f"{E}('mc-window').disabled")                      # queued LCM applied: the box follows the period
    assert page.js(TEXT("mc-legend-mid")).startswith("3")             # queued PDOP limit applied to the legend
    assert not page.js(f"{E}('date').disabled")
    assert page.js(f"{E}('time-lock-note').hidden")
