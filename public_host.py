"""Serve the Python match over a temporary localhost.run HTTPS tunnel."""
import argparse
import asyncio
import json
from pathlib import Path
import re
from secrets import token_urlsafe
from socket import AF_INET, SOCK_STREAM, socket
from subprocess import CREATE_NO_WINDOW
import webbrowser

from aiohttp import web

from server import build_app

KNOWN_HOSTS = Path(__file__).resolve().parent / "relay_known_hosts"
TUNNEL_HOST = re.compile(r"[a-z0-9][a-z0-9-]{0,62}\.app\.lhr\.life")


async def wait_for_tunnel(stdout):
    while line := await stdout.readline():
        try:
            event = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if event.get("type") != "run.localhost.tunnel.registered":
            continue
        hostname = event.get("data", {}).get("address", "")
        if TUNNEL_HOST.fullmatch(hostname):
            return f"https://{hostname}"
        raise RuntimeError("连接服务返回了无法识别的域名。")
    raise RuntimeError("公网连接服务提前断开。")


async def drain_output(stdout):
    while await stdout.readline():
        pass


async def run(open_browser):
    with socket(AF_INET, SOCK_STREAM) as bound_socket:
        bound_socket.bind(("127.0.0.1", 0))
        port = bound_socket.getsockname()[1]
        local_url = f"http://127.0.0.1:{port}/"
        tunnel = await asyncio.create_subprocess_exec(
            "ssh.exe", "-F", "NUL", "-T", "-n",
            "-o", "BatchMode=yes", "-o", "ConnectTimeout=12",
            "-o", "ExitOnForwardFailure=yes",
            "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=2",
            "-o", "StrictHostKeyChecking=yes",
            "-o", "HostKeyAlgorithms=ssh-ed25519",
            "-o", f"UserKnownHostsFile={KNOWN_HOSTS.as_posix()}",
            "-o", "GlobalKnownHostsFile=NUL",
            "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none",
            "-R", f"80:127.0.0.1:{port}", "nokey@localhost.run",
            "--", "--output", "json",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW,
        )
        runner = drainer = None
        try:
            print("正在建立异地连接…", flush=True)
            public_origin = await asyncio.wait_for(wait_for_tunnel(tunnel.stdout), 35)
            drainer = asyncio.create_task(drain_output(tunnel.stdout))
            host_key = token_urlsafe(24)
            host_url = local_url + "#host=" + host_key
            runner = web.AppRunner(build_app("127.0.0.1", public_origin, host_key))
            await runner.setup()
            await web.SockSite(runner, bound_socket).start()
            print("只在本机打开此房主地址 " + host_url, flush=True)
            print("创建房间后复制邀请链接。对局期间请保持本窗口打开。", flush=True)
            if open_browser:
                webbrowser.open(host_url)
            await tunnel.wait()
            raise RuntimeError("公网连接已结束，可以重新启动并开房。")
        finally:
            if runner:
                await runner.cleanup()
            if tunnel.returncode is None:
                try:
                    tunnel.terminate()
                except ProcessLookupError:
                    pass
                await tunnel.wait()
            if drainer:
                await drainer


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="启动异地双人乒乓房主")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    try:
        asyncio.run(run(not args.no_browser))
    except KeyboardInterrupt:
        pass
    except (RuntimeError, TimeoutError, OSError) as error:
        print("异地房主启动失败。", error or "连接超时，请稍后重试。")
        raise SystemExit(1) from None
