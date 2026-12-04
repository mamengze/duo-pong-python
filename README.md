# 双人乒乓

电脑移动鼠标，触屏在球场上下拖动。先拿 7 分的一方获胜。

## 异地联机

1. 在 Windows 房主电脑上双击 `启动异地房主.bat`。需要 Python 3.12 或 3.13 与 Windows 的 OpenSSH 客户端。首次会安装 Python 依赖。
2. 打开的本机网页中点击「创建房间」，复制邀请链接发给朋友。
3. 朋友点邀请链接，就能在另一张 Wi-Fi 或手机移动网络加入。两人连接后自动开局，先得 7 分获胜。
4. 对局期间保持房主的启动窗口和网页开着。重启房主程序后，从新房间复制链接。

[GitHub Pages 邀请入口](https://mamengze.github.io/duo-pong-python/)

GitHub Pages 托管页面。Python 在房主电脑上处理球拍、碰撞和计分，WebSocket 通过 [localhost.run](https://localhost.run/docs) 的临时 HTTPS 转发连到房主。免费转发地址可能变化，连接中断时可重启房主再分享新链接。

## 公网房间服务部署

在 Python 3.10 或更新版的主机上，把 `server.py`、`match.py` 和 `requirements.txt` 放到 `/srv/duo-pong/app`，在该目录创建 `.venv` 及安装依赖。使用 `deploy/duo-pong.service` 作为独立 systemd 服务，绑定到 `127.0.0.1:4180`。

在现有 HTTPS 站点内引入 `deploy/caddy-route.caddy` 的路由，验证 Caddy 配置后重载。`/duo-pong/healthz` 应显示 `"public":true`。反代会去掉 `/duo-pong` 前缀，向 Python 传递 `/api/rooms` 与 `/play`。反代应覆盖 `X-Pong-Client-IP`，公网入口只需 HTTPS。

确认服务可访问后，将 `index.html` 的 `pong-room-service` 设置为公网服务地址，例如 `https://部署地址/duo-pong/`（保留尾部斜杠），再发布 GitHub Pages。`pong-site-url` 和服务启动参数 `--site-url` 都使用正式游戏网址。发布后，用两个独立浏览器互相邀请和开房，验证两间房各自的比分、球拍、刷新复位和重开。

房间由单个 Python 进程维护，无数据库依赖。刷新可恢复席位。服务重启后，玩家可以通过首页创建新房间。

## 同网运行

1. 房主电脑安装 Python 3.12 或 3.13，双击 `启动房主.bat`。首次会安装项目依赖。
2. 在自动打开的页面点「创建房间」，将显示的邀请链接发给同一网络的朋友。
3. 朋友在手机或电脑浏览器打开链接。两人连上后自动开局，结束后由房主点「再来一局」。
4. 房主保持启动窗口开着，关闭它会结束本机服务。

如果首次装依赖失败，可在项目目录运行 `py -3 -m venv .venv` 和 `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`，再双击启动。也可以在已有 Python 环境中安装 requirements 后运行 `python server.py --open`。

如果链接上的地址选错，可运行 `python server.py --invite-host 你的Wi-Fi地址 --open`。若找不到房主，先核对双方能否在同一网络互访，以及房主是否允许该 Python 程序接收入站连接。部分来宾或校园网络会隔离同一无线网络中的设备。此版本使用房主的局域网地址。

## 源码和参考

- `match.py` 处理球拍、球的运动、碰撞和计分。两名玩家看到同一个 Python 服务保存的比赛状态。
- `server.py` 同时提供网页和 WebSocket，通过邀请链接加入房间。断线时暂停比赛，刷新可尝试拿回原席位。
- `web/` 绘制球场并收集鼠标和触屏输入。球场、界面和项目代码另行编写。
- 房间与邀请流程参考 [Python websockets 官方多人教程](https://websockets.readthedocs.io/en/stable/intro/tutorial2.html)（BSD-3-Clause）。HTTP 和 WebSocket 使用 [aiohttp](https://docs.aiohttp.org/en/stable/web_quickstart.html)（Apache-2.0）。
- `public_host.py` 使用 Windows OpenSSH 建立临时转发，并在本机启动 Python 房主。SSH 公钥指纹对照 [localhost.run 安全说明](https://localhost.run/docs/security)。
