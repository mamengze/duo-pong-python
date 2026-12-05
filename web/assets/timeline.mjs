// Present server snapshots on a continuous clock, with bounded prediction during jitter.
export class Timeline {
  constructor() {
    this.frames = [];
    this.offset = null;
    this.bestRtt = Infinity;
    this.epoch = '';
    this.generation = 0;
  }

  push(state, received) {
    if (!Number.isFinite(state.time)) return;
    const epoch = [state.round_id, ...state.scores, ...state.connected, state.winner].join(':');
    if (epoch !== this.epoch) {
      this.frames = [];
      this.epoch = epoch;
      this.generation++;
    }
    if (this.offset === null) this.offset = received - state.time;
    if (this.bestRtt === Infinity) this.offset = Math.min(this.offset, received - state.time);
    this.frames.push(state);
    if (this.frames.length > 60) this.frames.shift();
  }

  pong(sent, serverTime, received) {
    const rtt = received - sent;
    if (rtt >= 0 && rtt < this.bestRtt) {
      this.bestRtt = rtt;
      this.offset = (sent + received) / 2 - serverTime;
    }
  }

  sample(now, fallback) {
    if (!this.frames.length) return {ball: fallback.ball, countdown: fallback.countdown};
    // A small interpolation window smooths ordinary 30 Hz updates.
    const time = now - this.offset - 50;
    while (this.frames.length > 1 && this.frames[1].time <= time) this.frames.shift();
    const frame = this.frames[0];
    if (!frame.connected.every(Boolean) || frame.winner !== null) {
      return {ball: frame.ball, countdown: frame.countdown};
    }
    const next = this.frames[1];
    if (next && time >= frame.time && frame.countdown === 0 && next.countdown === 0) {
      const fraction = (time - frame.time) / (next.time - frame.time);
      return {ball: frame.ball.map((value, i) => value + (next.ball[i] - value) * fraction), countdown: 0};
    }
    let elapsed = Math.max(0, time - frame.time) / 1000;
    const countdown = Math.max(0, frame.countdown - elapsed);
    let velocity = frame.velocity;
    if (frame.countdown > 0) {
      if (countdown > 0 || !frame.serve_velocity?.[1]) return {ball: frame.ball, countdown};
      elapsed -= frame.countdown;
      velocity = frame.serve_velocity;
    }
    // Stop predicting after 250 ms to avoid inventing play through a stalled connection.
    elapsed = Math.min(elapsed, .25);
    // Wait at an unconfirmed paddle contact. The next server frame resolves the hit.
    if (velocity[0] > 0 && frame.ball[0] <= 893) elapsed = Math.min(elapsed, (893 - frame.ball[0]) / velocity[0]);
    if (velocity[0] < 0 && frame.ball[0] >= 67) elapsed = Math.min(elapsed, (67 - frame.ball[0]) / velocity[0]);
    const ball = frame.ball.map((value, i) => value + velocity[i] * elapsed);
    // Reflect against the top and bottom walls in the same 960 x 540 world.
    const folded = ((ball[1] - 10) % 1040 + 1040) % 1040;
    ball[1] = 10 + (folded <= 520 ? folded : 1040 - folded);
    return {ball, countdown};
  }
}
