"""Measure live snapshots, rendered ball movement and serve timing in desktop Chrome."""
import argparse
from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path
import socket
from statistics import median
import subprocess
from time import sleep
from urllib.request import urlopen

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
PAGES = "https://mamengze.github.io/duo-pong-python/"
PROBE = """(() => {
  const probe = window.timingProbe = {frames: [], draws: [], rtts: []};
  const jitter = false;
  const onmessage = Object.getOwnPropertyDescriptor(WebSocket.prototype, 'onmessage');
  window.WebSocket = class extends WebSocket {
    constructor(...args) {
      super(...args);
      const pending = [];
      let timer = null;
      Object.defineProperty(this, 'onmessage', {set(handler) {
        onmessage.set.call(this, event => {
          const deliver = event => {
            const state = JSON.parse(event.data);
            if (state.type === 'state') probe.frames.push({received: performance.now(), ...state});
            if (state.type === 'pong') probe.rtts.push(performance.now() - state.sent);
            handler.call(this, event);
          };
          // Emulate downstream transport batches without changing the game server.
          if (jitter) {
            pending.push(event);
            if (timer === null) {
              timer = setTimeout(() => {
                for (const queued of pending.splice(0)) deliver(queued);
                timer = null;
              }, 180);
            }
          } else deliver(event);
        });
      }});
    }
  };
  const arc = CanvasRenderingContext2D.prototype.arc;
  CanvasRenderingContext2D.prototype.arc = function(x, y, radius, ...args) {
    if (this.canvas.id === 'board' && radius === 10) {
      const countdown = document.getElementById('countdown');
      probe.draws.push({time: performance.now(), x, y,
        countdown: countdown.hidden ? '' : countdown.textContent});
    }
    return arc.call(this, x, y, radius, ...args);
  };
})()"""


def distribution(values):
    if not values:
        return None
    ordered = sorted(values)
    return {"median": round(median(ordered), 2), "p95": round(ordered[int(.95 * (len(ordered) - 1))], 2),
            "max": round(ordered[-1], 2)}


def summarize(probe):
    frames = [f for f in probe["frames"] if all(f["connected"])]
    first, last = frames[0]["received"], frames[-1]["received"]
    draws = [d for d in probe["draws"] if first <= d["time"] <= last]
    arriving = [b["received"] - a["received"] for a, b in zip(frames, frames[1:])]
    sent = [b["time"] - a["time"] for a, b in zip(frames, frames[1:]) if "time" in a and "time" in b]
    draw_gaps = [b["time"] - a["time"] for a, b in zip(draws, draws[1:])]
    moving_steps, held = [], 0
    for a, b in zip(draws, draws[1:]):
        if a["countdown"] or b["countdown"]:
            continue
        distance = ((b["x"] - a["x"]) ** 2 + (b["y"] - a["y"]) ** 2) ** .5
        if distance < .01:
            held += 1
        else:
            moving_steps.append(distance)
    serves = []
    visual_serves = []
    visible_start = last_visible = None
    for draw in draws:
        if draw["countdown"]:
            if visible_start is None:
                visible_start = draw["time"]
            last_visible = draw["time"]
        elif visible_start is not None and abs(draw["x"] - 480) + abs(draw["y"] - 270) > 1:
            visual_serves.append({"visible_countdown_ms": round(last_visible - visible_start),
                                  "ball_start_after_countdown_ms": round(draw["time"] - last_visible)})
            visible_start = last_visible = None
    start = None
    for frame in frames:
        if frame["countdown"] > 0 and start is None:
            start = frame
        if frame["countdown"] == 0 and start is not None:
            serves.append({"wall_ms": round(frame["received"] - start["received"]),
                           "server_countdown_ms": round(start["countdown"] * 1000)})
            start = None
    buckets = defaultdict(int)
    for frame in frames:
        buckets[int((frame["received"] - first) / 1000)] += 1
    return {"state_hz": round(1000 * (len(frames) - 1) / (last - first), 2),
            "state_arrival_gap_ms": distribution(arriving), "server_send_gap_ms": distribution(sent),
            "round_trip_ms": distribution(probe.get("rtts", [])),
            "states_per_second": list(buckets.values()),
            "render_hz": round(1000 * (len(draws) - 1) / (draws[-1]["time"] - draws[0]["time"]), 2),
            "render_gap_ms": distribution(draw_gaps), "moving_ball_step_px": distribution(moving_steps),
            "identical_ball_draws_outside_countdown": held,
            "moving_ball_draws": len(moving_steps), "serves": serves, "visual_serves": visual_serves}


def measure(direct, script_path, url=PAGES, jitter=False):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path="C:/Program Files/Google/Chrome/Application/chrome.exe",
            headless=True, chromium_sandbox=True, args=["--no-proxy-server"] if direct else [],
        )
        contexts = [browser.new_context(viewport={"width": 1180, "height": 780}) for _ in range(2)]
        for context in contexts:
            context.add_init_script(PROBE.replace('const jitter = false;', f'const jitter = {str(jitter).lower()};'))
            if script_path:
                context.route("**/web/assets/game.js*", lambda route: route.fulfill(
                    path=str(script_path), content_type="text/javascript"))
                context.route("**/web/assets/timeline.mjs*", lambda route: route.fulfill(
                    path=str(ROOT / "web/assets/timeline.mjs"), content_type="text/javascript"))
        host, guest = [context.new_page() for context in contexts]
        errors = []
        for page in (host, guest):
            page.on("pageerror", lambda error: errors.append(str(error)))
        assert host.goto(url).status == 200
        host.get_by_role("button", name="创建房间", exact=True).click()
        host.locator("#invite").wait_for(state="visible")
        invite = host.locator("#invite").input_value()
        assert guest.goto(invite).status == 200
        for page in (host, guest):
            page.get_by_text("双人已连接", exact=True).wait_for(timeout=25_000)
        for page, fraction in ((host, .05), (guest, .95)):
            page.bring_to_front()
            rect = page.locator("#board").bounding_box()
            page.mouse.move(rect["x"] + 120, rect["y"] + fraction * rect["height"])
            page.wait_for_timeout(200)
        guest.wait_for_timeout(12_000)
        result = {"at": datetime.now().astimezone().isoformat(), "direct_browser": direct,
                  "page": "local test server" if url != PAGES else PAGES,
                  "script": str(script_path.name) if script_path else "served", "emulated_jitter": jitter,
                  "host": summarize(host.evaluate("timingProbe")),
                  "guest": summarize(guest.evaluate("timingProbe")), "page_errors": errors}
        browser.close()
        assert not errors, errors
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--direct", action="store_true")
    parser.add_argument("--candidate", action="store_true")
    parser.add_argument("--script", type=Path)
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--jitter", action="store_true")
    parser.add_argument("--report", default="ball-timing-baseline.json")
    args = parser.parse_args()
    candidate = args.script or (ROOT / "web/assets/game.js" if args.candidate else None)
    process = None
    url = PAGES
    try:
        if args.local:
            with socket.socket() as bound:
                bound.bind(("127.0.0.1", 0))
                port = bound.getsockname()[1]
            url = f"http://127.0.0.1:{port}/"
            process = subprocess.Popen([str(ROOT / ".venv/Scripts/python.exe"), "-B", "server.py", "--bind", "127.0.0.1", "--invite-host", "127.0.0.1", "--port", str(port)],
                                       cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       creationflags=subprocess.CREATE_NO_WINDOW)
            for _ in range(40):
                try:
                    with urlopen(url, timeout=1):
                        break
                except OSError:
                    sleep(.2)
            else:
                raise RuntimeError("Local server did not start")
        report = measure(args.direct, candidate, url, args.jitter)
    finally:
        if process is not None and process.poll() is None:
            subprocess.run(["taskkill.exe", "/PID", str(process.pid), "/T", "/F"], capture_output=True)
            process.wait(timeout=10)
    (ROOT / "verification" / args.report).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report))
