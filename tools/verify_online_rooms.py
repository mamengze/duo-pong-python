"""Check both browser roles and independent rooms without recording invite URLs."""
import argparse
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import socket
import subprocess
from threading import Thread
from time import monotonic, sleep
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import urlopen

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
PAGES = "https://mamengze.github.io/duo-pong-python/"
PREFIX = "/duo-pong-python/"


def wait_until(page, ready, label, timeout=15):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        if ready():
            return
        page.wait_for_timeout(75)
    raise AssertionError(label)


def track(page, sockets, errors):
    states = deque(maxlen=1800)

    def watch(ws):
        sockets.append(urlsplit(ws.url).scheme)

        def receive(data):
            frame = json.loads(data)
            if frame.get("type") == "state":
                states.append(frame)

        ws.on("framereceived", receive)

    page.on("websocket", watch)
    page.on("pageerror", lambda error: errors.append(str(error)))
    return states


def create(page, url):
    assert page.goto(url).status == 200
    page.get_by_role("button", name="创建房间", exact=True).click()
    page.locator("#invite").wait_for(state="visible")
    assert page.locator("#leftName").inner_text() == "你 · 左"
    page.bring_to_front()
    page.get_by_role("button", name="复制", exact=True).click()
    page.get_by_text("邀请链接已复制。", exact=True).wait_for()
    copied = page.evaluate("navigator.clipboard.readText()")
    assert copied == page.locator("#invite").input_value()
    assert copied.startswith(url + "?room=") and "token=" not in copied and "&server=" not in copied
    return copied


def join(host, guest, invite):
    assert guest.goto(invite).status == 200
    for page in (host, guest):
        page.get_by_text("双人已连接", exact=True).wait_for(timeout=25_000)
    assert host.locator("#leftName").inner_text() == "你 · 左"
    assert guest.locator("#rightName").inner_text() == "右 · 你"


def move(page, fraction):
    page.bring_to_front()
    rect = page.locator("#board").bounding_box()
    page.mouse.move(rect["x"] + rect["width"] / 2, rect["y"] + rect["height"] * fraction)
    page.wait_for_timeout(100)


def shared_score(host, guest):
    def score(page):
        return page.evaluate("['leftScore','rightScore'].map(id => Number(document.getElementById(id).textContent))")

    shared = []

    def matching_score():
        host_score, guest_score = score(host), score(guest)
        if host_score == guest_score and sum(host_score) > 0:
            shared[:] = host_score
        return bool(shared)

    wait_until(guest, matching_score, "Both clients must show the same nonzero score")
    return shared


def verify(url, live, backend=None):
    with sync_playwright() as playwright:
        browsers = [playwright.chromium.launch(
            executable_path="C:/Program Files/Google/Chrome/Application/chrome.exe",
            headless=True, chromium_sandbox=True,
        ) for _ in range(2)]
        a, b = [browser.new_context(permissions=["clipboard-read", "clipboard-write"],
                                    viewport={"width": 1180, "height": 780}) for browser in browsers]
        a1, b1, b2, a2 = a.new_page(), b.new_page(), b.new_page(), a.new_page()
        sockets, errors = [], []
        a1_frames, b1_frames, b2_frames, a2_frames = [track(page, sockets, errors) for page in (a1, b1, b2, a2)]

        invite_a = create(a1, url)
        join(a1, b1, invite_a)
        move(a1, .05)
        move(b1, .95)
        wait_until(b1, lambda: a1_frames[-1]["paddles"] == b1_frames[-1]["paddles"] == [60, 480], "Room A paddle state")
        score_a = shared_score(a1, b1)
        assert b1.reload().status == 200
        b1.get_by_text("双人已连接", exact=True).wait_for(timeout=25_000)
        assert b1.locator("#rightName").inner_text() == "右 · 你"

        invite_b = create(b2, url)
        assert invite_a != invite_b and b2_frames[-1]["scores"] == [0, 0]
        join(b2, a2, invite_b)
        move(b2, .95)
        move(a2, .05)
        wait_until(a2, lambda: b2_frames[-1]["paddles"] == a2_frames[-1]["paddles"] == [480, 60], "Room B paddle state")
        assert a1_frames[-1]["paddles"] == b1_frames[-1]["paddles"] == [60, 480]
        score_b = shared_score(b2, a2)

        b2.get_by_role("button", name="离开房间", exact=True).click()
        assert b2.url == url and b2.get_by_role("button", name="创建房间", exact=True).is_visible()
        a1.get_by_role("button", name="再来一局", exact=True).wait_for(timeout=75_000)
        wait_until(a1, lambda: b1_frames[-1]["winner"] is not None, "Room A guest sees settlement")
        settled = a1_frames[-1]["scores"]
        assert settled == b1_frames[-1]["scores"] and max(settled) == 7
        a1.get_by_role("button", name="再来一局", exact=True).click()
        wait_until(a1, lambda: a1_frames[-1]["scores"] == b1_frames[-1]["scores"] == [0, 0], "Room A rematch resets both scores")
        if backend:
            response = a.request.post(backend + "api/rooms", headers={"Origin": "https://example.invalid"})
            assert response.status == 403
        assert sockets and set(sockets) == ({"wss"} if live else {"ws"}) and not errors, (sockets, errors)
        for browser in browsers:
            browser.close()
    return {"target": "official GitHub Pages" if live else "local cross-origin Pages equivalent",
            "two_browser_processes": True, "A_host_B_guest_score": score_a, "B_host_A_guest_score": score_b,
            "both_invites_copied": True, "different_rooms_and_independent_paddles": True,
            "guest_refresh_restores_seat": True, "return_to_site_home": True,
            "room_A_final_scores": settled, "rematch_resets_scores": True,
            "websocket_protocol": sockets[0], "page_errors": errors}


def local():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    backend = f"http://127.0.0.1:{port}/"

    class Frontend(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == PREFIX:
                mime = "text/html; charset=utf-8"
                source = (ROOT / "index.html").read_text(encoding="utf-8").replace(PAGES, site)
                data = re.sub(r'name="pong-room-service" content="[^"]*"',
                              f'name="pong-room-service" content="{backend}"', source).encode("utf-8")
            elif path.removeprefix(PREFIX) in ("web/assets/game.js", "web/assets/timeline.mjs", "web/assets/style.css"):
                mime = "text/javascript" if path.endswith((".js", ".mjs")) else "text/css"
                data = (ROOT / path.removeprefix(PREFIX)).read_bytes()
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with ThreadingHTTPServer(("127.0.0.1", 0), Frontend) as front:
        site = f"http://127.0.0.1:{front.server_port}{PREFIX}"
        Thread(target=front.serve_forever, daemon=True).start()
        process = subprocess.Popen(
            [str(ROOT / ".venv/Scripts/python.exe"), "-B", "server.py", "--bind", "127.0.0.1", "--port", str(port), "--site-url", site],
            cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            for _ in range(40):
                try:
                    with urlopen(backend + "healthz", timeout=1) as response:
                        if json.load(response)["public"]:
                            break
                except URLError:
                    sleep(.2)
            else:
                raise RuntimeError("Public-mode Python server did not start")
            return verify(site, False, backend)
        finally:
            front.shutdown()
            if process.poll() is None:
                subprocess.run(["taskkill.exe", "/PID", str(process.pid), "/T", "/F"], capture_output=True)
                process.wait(timeout=10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    evidence = verify(PAGES, True) if args.live else local()
    filename = "online-rooms-live.json" if args.live else "online-rooms-local.json"
    (ROOT / "verification" / filename).write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    print(json.dumps(evidence))
