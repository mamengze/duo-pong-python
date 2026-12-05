import {Timeline} from './timeline.mjs?v=4';

const $ = id => document.getElementById(id);
const canvas = $('board');
const ctx = canvas.getContext('2d');
const W = 960, H = 540;
const PADDLE_HALF = 60, PADDLE_SPEED = 950;
const desktopPointer = matchMedia('(any-pointer: fine)').matches;
const colors = ['#79e2ca', '#ffaf76'];
const initial = {paddles: [270, 270], ball: [480, 270], scores: [0, 0], connected: [false, false], countdown: 0, winner: null};
const params = new URLSearchParams(location.search);
const publicSite = new URL(document.querySelector('meta[name="pong-site-url"]')?.content ||
                           'https://mamengze.github.io/duo-pong-python/');
const pages = location.origin === publicSite.origin;
const configuredService = document.querySelector('meta[name="pong-room-service"]')?.content;
const onlineService = pages && configuredService ? new URL(configuredService) : null;
const serverName = params.has('room') ? params.get('server') || '' : '';
const inviteServer = pages && /^[a-z0-9][a-z0-9-]{0,62}\.app\.lhr\.life$/.test(serverName)
  ? serverName : '';
const isRemote = pages || location.protocol === 'https:';
const launchKey = new URLSearchParams(location.hash.slice(1)).get('host');
let hostKey = launchKey || '';
try {
  if (launchKey) sessionStorage.setItem('pong:host-key', launchKey);
  else hostKey = sessionStorage.getItem('pong:host-key') || '';
} catch {}
if (launchKey) history.replaceState(null, '', location.pathname + location.search);
let snapshot = initial;
let socket;
let room = params.get('room');
let side = null;
let invite = '';
let retry;
let pingTimer;
let timeline = new Timeline();
let ballGeneration = -1;
let displayBall = [...initial.ball];
let stopped = false;
let dragging = null;
let nextTarget = null;
let mouseTarget = null;
let lastMove = 0;
let lastDraw = null;
const displayPaddles = [...initial.paddles];
let pixelWidth = W, pixelHeight = H;
let takeAction = null;
let uiKey = '';

$('networkMode').textContent = isRemote ? '在线联机 · 两人对战' : '两人对战 · 房主页面';

function status(text) {
  if ($('status').textContent !== text) $('status').textContent = text;
}

function panel(title, message, button, action, showInvite = false) {
  $('overlay').hidden = false;
  $('title').textContent = title;
  $('message').textContent = message;
  $('action').hidden = !button;
  $('action').textContent = button || '';
  $('action').disabled = false;
  takeAction = action;
  $('invitePanel').hidden = !showInvite;
  if (showInvite && $('invite').value !== invite) $('invite').value = invite;
}

function store(value) {
  try { sessionStorage.setItem('court:' + room, JSON.stringify(value)); } catch {}
}

function restore() {
  try { return JSON.parse(sessionStorage.getItem('court:' + room)) || {}; } catch { return {}; }
}

function send(data) {
  if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(data));
}

async function createRoom() {
  $('action').disabled = true;
  status('正在创建房间…');
  try {
    const headers = !pages && hostKey ? {'X-Pong-Host-Key': hostKey} : {};
    const endpoint = new URL('api/rooms', onlineService ?? location.origin + '/');
    const res = await fetch(endpoint, {method: 'POST', headers});
    if (res.status === 403) {
      panel('需要房主入口', '请从启动窗口打开房主页面，或使用朋友发来的邀请链接。', '返回首页', goHome);
      status('当前页面没有开房权限。');
      return;
    }
    if (res.status === 429 || res.status === 503) {
      const detail = await res.json();
      panel('暂时无法创建', detail.error, '重试', createRoom);
      status(detail.error);
      return;
    }
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const data = await res.json();
    room = data.room;
    invite = data.invite;
    history.replaceState(null, '', '?room=' + encodeURIComponent(room));
    store({token: data.token, invite});
    connect();
  } catch {
    const detail = onlineService ? '暂时连不上房间服务，请稍后重试。' : '请确认房主程序正在运行，然后重试。';
    panel('创建房间失败', detail, '重试', createRoom);
    status(detail);
  }
}

function markSide(joinedSide) {
  side = joinedSide;
  $('leave').hidden = false;
  $('leftName').textContent = side === 0 ? '你 · 左' : '对手 · 左';
  $('rightName').textContent = side === 1 ? '右 · 你' : '右 · 对手';
}

function connect() {
  if (stopped) return;
  clearInterval(pingTimer);
  timeline = new Timeline();
  ballGeneration = -1;
  const stored = restore();
  invite = stored.invite || '';
  uiKey = '';
  panel('正在加入', '正在连接房主，请稍等。');
  status('正在连接…');
  const base = inviteServer ? 'https://' + inviteServer + '/' : (onlineService ?? location.origin + '/');
  const endpoint = new URL('play', base);
  endpoint.protocol = endpoint.protocol === 'https:' ? 'wss:' : 'ws:';
  const connection = new WebSocket(endpoint);
  socket = connection;
  connection.onopen = () => {
    send({type: 'join', room, token: stored.token || null});
    const ping = () => {
      if (socket === connection && connection.readyState === WebSocket.OPEN) {
        connection.send(JSON.stringify({type: 'ping', sent: performance.now()}));
      }
    };
    ping();
    pingTimer = setInterval(ping, 2000);
  };
  connection.onmessage = event => {
    if (socket !== connection) return;
    const data = JSON.parse(event.data);
    if (data.type === 'error') {
      stopped = true;
      panel('暂时无法加入', data.message, '回到首页', goHome);
      status(data.message);
      return;
    }
    if (data.type === 'joined') {
      markSide(data.side);
      store({token: data.token, invite});
    }
    if (data.type === 'state') {
      timeline.push(data, performance.now());
      snapshot = data;
      renderState();
    }
    if (data.type === 'pong') timeline.pong(data.sent, data.time, performance.now());
  };
  connection.onclose = () => {
    if (stopped || socket !== connection) return;
    clearInterval(pingTimer);
    dragging = null;
    nextTarget = null;
    mouseTarget = null;
    $('countdown').hidden = true;
    panel('连接断开', '正在尝试重新连接房主。');
    status('重新连接中…');
    retry = setTimeout(connect, 1300);
  };
}

function goHome() {
  stopped = true;
  clearTimeout(retry);
  clearInterval(pingTimer);
  socket?.close();
  const url = new URL(location.href);
  url.searchParams.delete('room');
  url.searchParams.delete('server');
  location.assign(url.href);
}

function renderState() {
  const state = snapshot;
  const active = state.connected.every(Boolean);
  if (!active || state.winner !== null) mouseTarget = null;
  $('leftScore').textContent = state.scores[0];
  $('rightScore').textContent = state.scores[1];
  $('roomLabel').textContent = active ? '双人已连接' : '等待玩家';
  const key = [active, state.winner, side].join(':');
  if (key !== uiKey) {
    uiKey = key;
    if (state.winner !== null) {
      const label = state.winner === side ? '你赢了！' : '这局对手赢了';
      panel(label, state.scores.join(' : ') + (side === 1 ? ' · 等房主开始下一局' : ''),
            side === 0 ? '再来一局' : '', () => send({type: 'again'}));
    } else if (!active) {
      panel(side === 0 ? '等好友加入' : '等房主上线',
            side === 0 ? '分享链接，好友加入后自动开局。' : '房主连接后自动开始。',
            '', null, side === 0 && Boolean(invite));
    } else {
      $('overlay').hidden = true;
    }
    status(state.winner !== null ? '本局结束。' : active ? '连接正常，' + (side === 0 ? '你控制左球拍。' : '你控制右球拍。') : '等待另一位玩家。');
  }
}

function move(event) {
  if (side === null || socket?.readyState !== WebSocket.OPEN ||
      !snapshot.connected.every(Boolean) || snapshot.winner !== null) return;
  const rect = canvas.getBoundingClientRect();
  nextTarget = Math.max(0, Math.min(1, (event.clientY - rect.top) / rect.height));
  mouseTarget = null;
  if (desktopPointer && event.pointerType === 'mouse') {
    mouseTarget = Math.max(PADDLE_HALF, Math.min(H - PADDLE_HALF, nextTarget * H));
    sendMove(performance.now());
  }
}

canvas.addEventListener('pointerdown', event => {
  if (event.pointerType !== 'mouse') {
    dragging = event.pointerId;
    canvas.setPointerCapture(event.pointerId);
  }
  move(event);
});
canvas.addEventListener('pointermove', event => {
  if (event.pointerType === 'mouse' || event.pointerId === dragging) move(event);
});
for (const type of ['pointerup', 'pointercancel', 'lostpointercapture']) {
  canvas.addEventListener(type, event => { if (dragging === event.pointerId) dragging = null; });
}

function sendMove(now) {
  if (nextTarget !== null && now - lastMove >= 1000 / 45) {
    send({type: 'move', y: nextTarget});
    nextTarget = null;
    lastMove = now;
  }
}

function paddleY(index, elapsed) {
  const received = snapshot.paddles[index];
  if (!desktopPointer || !snapshot.connected.every(Boolean) || snapshot.winner !== null ||
      socket?.readyState !== WebSocket.OPEN) return received;

  // Mouse input can be drawn immediately. The host still resolves every collision.
  const ownPaddle = index === side;
  if (ownPaddle && mouseTarget === null) return received;
  const target = ownPaddle ? mouseTarget : received;
  const distance = PADDLE_SPEED * elapsed * (ownPaddle ? 1 : 1.5);
  const delta = target - displayPaddles[index];
  return displayPaddles[index] + Math.max(-distance, Math.min(distance, delta));
}

function draw(now) {
  sendMove(now);
  const elapsed = lastDraw === null ? 1 / 60 : Math.min(now - lastDraw, 50) / 1000;
  lastDraw = now;
  const presentation = timeline.sample(now, snapshot);
  const live = socket?.readyState === WebSocket.OPEN && snapshot.connected.every(Boolean) && snapshot.winner === null;
  const countdown = live ? presentation.countdown : 0;
  $('countdown').hidden = countdown <= 0;
  if (countdown > 0) {
    const text = String(Math.ceil(countdown));
    if ($('countdown').textContent !== text) $('countdown').textContent = text;
  }
  if (ballGeneration !== timeline.generation || !live || countdown > 0) {
    displayBall = [...presentation.ball];
    ballGeneration = timeline.generation;
  } else {
    const blend = 1 - Math.exp(-25 * elapsed);
    displayBall = displayBall.map((value, i) => value + (presentation.ball[i] - value) * blend);
  }

  ctx.setTransform(pixelWidth / W, 0, 0, pixelHeight / H, 0, 0);
  ctx.fillStyle = '#10282b';
  ctx.fillRect(0, 0, W, H);
  ctx.strokeStyle = '#426963';
  ctx.lineWidth = 2;
  ctx.strokeRect(18, 21, W - 36, H - 42);
  ctx.beginPath();
  ctx.setLineDash([7, 11]);
  ctx.moveTo(W / 2, 21);
  ctx.lineTo(W / 2, H - 21);
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.beginPath();
  ctx.arc(W / 2, H / 2, 75, 0, Math.PI * 2);
  ctx.stroke();

  for (let i = 0; i < 2; i++) {
    const x = i === 0 ? 50 : W - 50;
    displayPaddles[i] = paddleY(i, elapsed);
    ctx.fillStyle = colors[i];
    ctx.beginPath();
    ctx.roundRect(x - 7, displayPaddles[i] - PADDLE_HALF, 14, 2 * PADDLE_HALF, 7);
    ctx.fill();
  }
  ctx.fillStyle = '#fff4cb';
  ctx.beginPath();
  ctx.arc(displayBall[0], displayBall[1], 10, 0, Math.PI * 2);
  ctx.fill();
  requestAnimationFrame(draw);
}

new ResizeObserver(() => {
  const ratio = Math.min(devicePixelRatio || 1, 2);
  pixelWidth = Math.max(1, Math.round(canvas.clientWidth * ratio));
  pixelHeight = Math.max(1, Math.round(canvas.clientHeight * ratio));
  canvas.width = pixelWidth;
  canvas.height = pixelHeight;
}).observe(canvas);
$('action').onclick = () => takeAction?.();
$('leave').onclick = goHome;
$('invite').onclick = () => $('invite').select();
$('copy').onclick = async () => {
  const box = $('invite');
  let copied = false;
  if (navigator.clipboard) {
    try { await navigator.clipboard.writeText(invite); copied = true; } catch {}
  }
  if (!copied) {
    box.focus();
    box.select();
    try { copied = document.execCommand('copy'); } catch {}
  }
  status(copied ? '邀请链接已复制。' : '链接已选中，可以手动复制。');
};
if (room && (!pages || inviteServer || onlineService)) {
  connect();
} else if (pages && !onlineService) {
  panel('等房主发邀请链接', '朋友从房主发来的链接加入。要自己开异地房，可从项目仓库运行房主程序。',
        '查看开房说明', () => location.assign('https://github.com/mamengze/duo-pong-python#异地联机'));
  status('等候邀请链接。');
} else {
  const detail = onlineService ? '创建房间后，你先上场。把邀请链接发给朋友就能对战。' : '开一个房间，把邀请链接发给朋友。';
  panel('约一局？', detail, '创建房间', createRoom);
  if (onlineService) status('创建一间房，邀请一位朋友加入。');
}
requestAnimationFrame(draw);
