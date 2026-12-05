import assert from 'node:assert/strict';
import {Timeline} from '../web/assets/timeline.mjs';

const state = (changes = {}) => ({time: 1000, round_id: 'one', scores: [0, 0],
  connected: [true, true], winner: null, countdown: 0,
  ball: [480, 270], velocity: [430, 100], serve_velocity: [430, 100], ...changes});
const fallback = state();

// Legacy servers continue to render their original ball and countdown.
const legacy = new Timeline();
legacy.push({...fallback, time: undefined}, 2000);
assert.deepEqual(legacy.sample(2050, fallback), {ball: [480, 270], countdown: 0});

const clock = new Timeline();
clock.pong(1900, 1000, 2100); // Server is 1000 ms behind, round trip is 200 ms.
clock.push(state(), 2100);
assert.deepEqual(clock.sample(2150, fallback).ball, [523, 280]);
// Prediction is bounded when messages stop arriving.
assert.deepEqual(clock.sample(3000, fallback).ball, [587.5, 295]);

const countdown = new Timeline();
countdown.push(state({countdown: 1.45, velocity: [0, 0]}), 1000);
assert.equal(countdown.sample(1550, fallback).countdown, .95);
assert.equal(countdown.sample(2500, fallback).countdown, 0);
assert.ok(countdown.sample(2600, fallback).ball[0] > 480);

// Vertical reflections and unconfirmed paddle contacts stay inside the court.
const walls = new Timeline();
walls.push(state({ball: [880, 520], velocity: [430, 200]}), 1000);
const point = walls.sample(1150, fallback).ball;
assert.equal(point[0], 893);
assert.ok(Math.abs(point[1] - (520 + 200 * 13 / 430)) < .001);
const rebound = new Timeline();
rebound.push(state({ball: [480, 520], velocity: [430, 200]}), 1000);
assert.equal(rebound.sample(1150, fallback).ball[1], 520);

const paused = new Timeline();
paused.push(state({connected: [true, false], countdown: 1.2}), 1000);
assert.deepEqual(paused.sample(3000, fallback), {ball: [480, 270], countdown: 1.2});
const previousGeneration = paused.generation;
paused.push(state({round_id: 'two'}), 4000);
assert.equal(paused.frames.length, 1);
assert.ok(paused.generation > previousGeneration);

// Interpolation uses snapshots on both sides of the presentation time.
const between = new Timeline();
between.push(state(), 1000);
between.push(state({time: 1100, ball: [523, 280]}), 1100);
assert.deepEqual(between.sample(1100, fallback).ball, [501.5, 275]);
console.log('Timeline clock, interpolation, serve, stale-frame bound, walls, pause and rematch passed.');
