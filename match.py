"""Server-owned rules for a two-player paddle match."""
from dataclasses import dataclass, field
from math import cos, sin
from random import Random

WIDTH, HEIGHT = 960, 540
PADDLE_X = (50, WIDTH - 50)
PADDLE_HALF = 60
PADDLE_WIDTH = 14
BALL_RADIUS = 10
PADDLE_SPEED = 950
WIN_SCORE = 7


@dataclass
class Match:
    random: Random = field(default_factory=Random)
    targets: list[float] = field(default_factory=lambda: [HEIGHT / 2, HEIGHT / 2])
    paddles: list[float] = field(default_factory=lambda: [HEIGHT / 2, HEIGHT / 2])
    scores: list[int] = field(default_factory=lambda: [0, 0])
    x: float = WIDTH / 2
    y: float = HEIGHT / 2
    vx: float = 0
    vy: float = 0
    countdown: float = 1.45
    direction: int = 1
    winner: int | None = None
    touches: int = 0
    serve_vy: float = 0

    def move(self, side: int, fraction: float) -> None:
        y = fraction * HEIGHT
        self.targets[side] = max(PADDLE_HALF, min(HEIGHT - PADDLE_HALF, y))

    def tick(self, seconds: float) -> None:
        if self.winner is not None:
            return
        for index, target in enumerate(self.targets):
            delta = target - self.paddles[index]
            distance = PADDLE_SPEED * seconds
            self.paddles[index] += max(-distance, min(distance, delta))
        if self.countdown > 0:
            if not self.serve_vy:
                self.serve_vy = self.random.choice((-1, 1)) * self.random.uniform(95, 220)
            self.countdown = max(0, self.countdown - seconds)
            if not self.countdown:
                self.vx = self.direction * 430
                self.vy = self.serve_vy
            return

        last_x, last_y = self.x, self.y
        self.x += self.vx * seconds
        self.y += self.vy * seconds
        if self.y < BALL_RADIUS:
            self.y = 2 * BALL_RADIUS - self.y
            self.vy = abs(self.vy)
        elif self.y > HEIGHT - BALL_RADIUS:
            self.y = 2 * (HEIGHT - BALL_RADIUS) - self.y
            self.vy = -abs(self.vy)

        side = 0 if self.vx < 0 else 1
        inward = 1 if side == 0 else -1
        contact = PADDLE_X[side] + inward * (PADDLE_WIDTH / 2 + BALL_RADIUS)
        crossed = (last_x - contact) * inward > 0 >= (self.x - contact) * inward
        if crossed:
            fraction = (contact - last_x) / (self.x - last_x)
            hit_y = last_y + fraction * (self.y - last_y)
            offset = (hit_y - self.paddles[side]) / (PADDLE_HALF + BALL_RADIUS)
            if abs(offset) <= 1:
                self.touches += 1
                speed = min(830, 450 + self.touches * 36)
                angle = offset * 1.02
                self.x = contact + inward * 0.1
                self.vx, self.vy = inward * cos(angle) * speed, sin(angle) * speed

        if self.x < -BALL_RADIUS:
            self.point(1)
        elif self.x > WIDTH + BALL_RADIUS:
            self.point(0)

    def point(self, side: int) -> None:
        self.scores[side] += 1
        if self.scores[side] >= WIN_SCORE:
            self.winner = side
        self.x, self.y, self.vx, self.vy = WIDTH / 2, HEIGHT / 2, 0, 0
        self.countdown = 1.45
        self.direction = -1 if side == 1 else 1
        self.touches = 0
        self.serve_vy = 0
