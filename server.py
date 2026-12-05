"""Run independent two-seat matches for the local client or a public site."""
from argparse import ArgumentParser
import asyncio
from collections import deque
from dataclasses import dataclass, field
from hmac import compare_digest
from ipaddress import IPv4Address, ip_address
import json
from math import isfinite
from pathlib import Path
from secrets import token_urlsafe
import socket
from time import monotonic
from urllib.parse import urlencode, urlsplit
import webbrowser

from aiohttp import WSMsgType, web

from match import Match

BASE = Path(__file__).resolve().parent
STEP = 1 / 120
PLAYER_GRACE = 25
ROOM_IDLE = 900
PENDING_ROOM_IDLE = 90
CREATE_WINDOW = 60
CREATES_PER_WINDOW = 8


@dataclass
class Seat:
    token: str = field(default_factory=lambda: token_urlsafe(18))
    socket: web.WebSocketResponse | None = None
    disconnected_at: float = 0

    @property
    def online(self):
        return self.socket is not None and not self.socket.closed


@dataclass
class Room:
    host: Seat = field(default_factory=Seat)
    guest: Seat | None = None
    match: Match = field(default_factory=Match)
    empty_since: float = field(default_factory=monotonic)
    round_id: str = field(default_factory=lambda: token_urlsafe(6))

    @property
    def connected(self):
        return [self.host.online, bool(self.guest and self.guest.online)]

    def snapshot(self):
        match = self.match
        return {
            "type": "state", "connected": self.connected,
            "scores": match.scores, "paddles": [round(y, 2) for y in match.paddles],
            "ball": [round(match.x, 2), round(match.y, 2)],
            "velocity": [round(match.vx, 3), round(match.vy, 3)],
            "serve_velocity": [match.direction * 430, round(match.serve_vy, 3)],
            "time": monotonic() * 1000, "round_id": self.round_id,
            "countdown": round(match.countdown, 2), "winner": match.winner,
        }


ROOMS = web.AppKey("rooms", dict)
INVITE_HOST = web.AppKey("invite_host", str)
PUBLIC_ORIGIN = web.AppKey("public_origin", str)
HOST_KEY = web.AppKey("host_key", str)
SITE_URL = web.AppKey("site_url", str)
CREATE_TIMES = web.AppKey("create_times", dict)
PAGES_ORIGIN = "https://mamengze.github.io"
PAGES_URL = PAGES_ORIGIN + "/duo-pong-python/"


def same_origin(request, allow_pages=False):
    origin = request.headers.get("Origin")
    if site := request.app[SITE_URL]:
        return origin == origin_of(site)
    allowed = {f"{request.scheme}://{request.host}"}
    if request.app[PUBLIC_ORIGIN]:
        allowed.add(request.app[PUBLIC_ORIGIN])
        if allow_pages:
            allowed.add(PAGES_ORIGIN)
    return origin in allowed


def origin_of(url):
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def client_address(request):
    remote = request.remote
    if remote in {"127.0.0.1", "::1"}:
        # A reverse proxy must overwrite this header with the real peer address.
        try:
            return str(ip_address(request.headers.get("X-Pong-Client-IP", "")))
        except ValueError:
            pass
    return remote


def trim_creations(times, now):
    while times and now - times[0] >= CREATE_WINDOW:
        times.popleft()


def lan_ipv4():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))
            return probe.getsockname()[0]
    except OSError:
        return "127.0.0.1"


async def create_room(request):
    if not same_origin(request):
        raise web.HTTPForbidden()
    site = request.app[SITE_URL]
    response_headers = {"Cache-Control": "no-store"}
    if site:
        response_headers["Access-Control-Allow-Origin"] = origin_of(site)
        response_headers["Vary"] = "Origin"
    host_key = request.app[HOST_KEY]
    supplied_key = request.headers.get("X-Pong-Host-Key", "").encode("utf-8")
    if host_key and not compare_digest(supplied_key, host_key.encode("ascii")):
        raise web.HTTPForbidden()
    rooms = request.app[ROOMS]
    if len(rooms) >= 32:
        return web.json_response({"error": "房间已满，请稍后再试。"}, status=503, headers=response_headers)
    if site:
        now = monotonic()
        times = request.app[CREATE_TIMES].setdefault(client_address(request), deque())
        trim_creations(times, now)
        if len(times) >= CREATES_PER_WINDOW:
            return web.json_response({"error": "开房太频繁，请稍后再试。"}, status=429, headers=response_headers)
        times.append(now)
    key = token_urlsafe(9)
    room = rooms[key] = Room()
    public_origin = request.app[PUBLIC_ORIGIN]
    if site:
        invite = f"{site}?{urlencode({'room': key})}"
    elif public_origin:
        params = urlencode({"room": key, "server": urlsplit(public_origin).hostname})
        invite = f"{PAGES_URL}?{params}"
    else:
        host, separator, port = request.host.rpartition(":")
        display_host = request.host
        if separator and host in ("localhost", "127.0.0.1"):
            display_host = f"{request.app[INVITE_HOST]}:{port}"
        invite = f"{request.scheme}://{display_host}/?room={key}"
    return web.json_response({"room": key, "token": room.host.token, "invite": invite}, headers=response_headers)


async def match_clock(app):
    loop = asyncio.get_running_loop()
    last = loop.time()
    debt = 0
    cleanup_at = 0
    while True:
        await asyncio.sleep(1 / 60)
        now = loop.time()
        debt += min(now - last, .10)
        last = now
        rooms = app[ROOMS]
        while debt >= STEP:
            for room in rooms.values():
                if all(room.connected):
                    room.match.tick(STEP)
            debt -= STEP
        if now >= cleanup_at:
            cleanup_at = now + 5
            current = monotonic()
            hosted = bool(app[SITE_URL])
            for key, room in list(rooms.items()):
                if any(room.connected):
                    room.empty_since = current
                else:
                    pending = hosted and room.guest is None and room.host.disconnected_at == 0
                    if current - room.empty_since > (PENDING_ROOM_IDLE if pending else ROOM_IDLE):
                        del rooms[key]
            creation_times = app[CREATE_TIMES]
            for address, times in list(creation_times.items()):
                trim_creations(times, current)
                if not times:
                    del creation_times[address]


async def run_clock(app):
    task = asyncio.create_task(match_clock(app))
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def decode(message):
    if message.type != WSMsgType.TEXT:
        return {}
    try:
        value = json.loads(message.data)
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def claim_seat(room, token):
    if token == room.host.token:
        return 0, room.host
    guest = room.guest
    if guest and token == guest.token:
        return 1, guest
    if token:
        return None
    if guest and (guest.online or monotonic() - guest.disconnected_at < PLAYER_GRACE):
        return None
    room.guest = Seat()
    if guest:
        room.match = Match()
        room.round_id = token_urlsafe(6)
    return 1, room.guest


async def send_snapshots(socket_, room):
    while not socket_.closed:
        await socket_.send_json(room.snapshot())
        await asyncio.sleep(1 / 30)


async def play(request):
    if not same_origin(request, allow_pages=True):
        raise web.HTTPForbidden()
    socket_ = web.WebSocketResponse(heartbeat=12, max_msg_size=1024, compress=False, timeout=2)
    await socket_.prepare(request)
    try:
        initial = decode(await socket_.receive(timeout=5))
    except (TimeoutError, ConnectionError):
        await socket_.close()
        return socket_

    room_id = initial.get("room")
    room = request.app[ROOMS].get(room_id) if isinstance(room_id, str) else None
    if room is None:
        await socket_.send_json({"type": "error", "message": "房间不存在或已经结束。请找房主领取新链接。"})
        await socket_.close()
        return socket_
    claim = claim_seat(room, initial.get("token"))
    if claim is None:
        await socket_.send_json({"type": "error", "message": "房间已有两位玩家，或这个席位已过期。"})
        await socket_.close()
        return socket_

    side, seat = claim
    previous = seat.socket
    seat.socket = socket_
    if previous is not None and not previous.closed:
        await previous.close()

    writer = None
    try:
        await socket_.send_json({"type": "joined", "side": side, "token": seat.token})
        writer = asyncio.create_task(send_snapshots(socket_, room))
        last_input = 0.0
        last_ping = 0.0
        async for message in socket_:
            if seat.socket is not socket_:
                break
            data = decode(message)
            if data.get("type") == "move":
                value = data.get("y")
                now = monotonic()
                if (type(value) in (float, int) and 0 <= value <= 1
                        and isfinite(value) and now - last_input >= 1 / 100):
                    room.match.move(side, value)
                    last_input = now
            elif data.get("type") == "again" and side == 0 and room.match.winner is not None:
                room.match = Match()
                room.round_id = token_urlsafe(6)
            elif data.get("type") == "ping":
                now = monotonic()
                sent = data.get("sent")
                if type(sent) in (int, float) and isfinite(sent) and now - last_ping >= .5:
                    await socket_.send_json({"type": "pong", "sent": sent, "time": monotonic() * 1000})
                    last_ping = now
    finally:
        if seat.socket is socket_:
            seat.socket = None
            seat.disconnected_at = monotonic()
            room.empty_since = seat.disconnected_at
        if writer:
            writer.cancel()
            await asyncio.gather(writer, return_exceptions=True)
    return socket_


async def home(_request):
    return web.FileResponse(BASE / "index.html")


async def health(request):
    return web.json_response({"status": "ok", "service": "duo-pong", "public": bool(request.app[SITE_URL])})


async def close_matches(app):
    for room in app[ROOMS].values():
        for seat in (room.host, room.guest):
            if seat and seat.online:
                await seat.socket.close(code=1001)


def build_app(invite_host, public_origin="", host_key="", *, site_url=""):
    app = web.Application(client_max_size=4096)
    app[ROOMS] = {}
    app[INVITE_HOST] = invite_host
    app[PUBLIC_ORIGIN] = public_origin
    app[HOST_KEY] = host_key
    app[SITE_URL] = site_url
    app[CREATE_TIMES] = {}
    app.cleanup_ctx.append(run_clock)
    app.on_shutdown.append(close_matches)
    app.router.add_get("/healthz", health)
    app.router.add_post("/api/rooms", create_room)
    app.router.add_get("/play", play)
    if site_url:
        return app
    app.router.add_get("/", home)
    for filename in ("game.js", "timeline.mjs", "style.css"):
        async def asset(_request, name=filename):
            return web.FileResponse(BASE / "web" / "assets" / name)
        app.router.add_get("/web/assets/" + filename, asset)
    return app


def main():
    parser = ArgumentParser(description="双人乒乓房间服务")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--bind", default="0.0.0.0", help="服务监听地址")
    parser.add_argument("--invite-host", type=IPv4Address, help="多网卡时指定 Wi-Fi 的 IPv4")
    parser.add_argument("--open", action="store_true", help="服务启动后打开房主页面")
    parser.add_argument("--site-url", default="", help="启用公网房间模式并指定 HTTPS 游戏页面")
    args = parser.parse_args()
    if args.site_url:
        site = urlsplit(args.site_url)
        if (site.scheme not in {"https", "http"} or not site.hostname or
                site.username or site.password or site.query or site.fragment or
                (site.scheme == "http" and site.hostname not in {"127.0.0.1", "localhost", "::1"})):
            parser.error("--site-url 必须为 HTTPS 页面，或测试用的本机 HTTP 页面")
        web.run_app(build_app("", site_url=args.site_url), host=args.bind, port=args.port)
        return
    invite_host = str(args.invite_host or lan_ipv4())
    print(f"房主打开 http://127.0.0.1:{args.port}/")
    print(f"同网络地址 http://{invite_host}:{args.port}/")
    def on_listen(_addresses):
        if args.open:
            webbrowser.open(f"http://127.0.0.1:{args.port}/")

    web.run_app(build_app(invite_host), host=args.bind, port=args.port, print=on_listen)


if __name__ == "__main__":
    main()
