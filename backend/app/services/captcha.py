"""A picture code for the sign-in page, drawn here: no outside service is called.

The code is drawn as strokes, never written as text. A challenge works once and for five
minutes. Challenges are kept in memory, so this assumes one server process.
"""

import base64
import hmac
import math
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.db import utc_now

# Letters and digits that are hard to mistake for one another
ALPHABET = "ACDEFHJKMNPRTUVWXY34679"
LENGTH = 5
LIFETIME = timedelta(minutes=5)
MOST_AT_ONCE = 10_000  # caps memory if someone asks for challenges in a loop
WIDTH, HEIGHT = 180, 60

Stroke = list[tuple[float, float]]

# Each character as strokes on a grid 4 wide and 6 high, x to the right and y down
GLYPHS: dict[str, list[Stroke]] = {
    "A": [[(0, 6), (2, 0), (4, 6)], [(1, 3.6), (3, 3.6)]],
    "C": [[(4, 1), (3, 0), (1, 0), (0, 1), (0, 5), (1, 6), (3, 6), (4, 5)]],
    "D": [[(0, 0), (0, 6), (3, 6), (4, 5), (4, 1), (3, 0), (0, 0)]],
    "E": [[(4, 0), (0, 0), (0, 6), (4, 6)], [(0, 3), (3, 3)]],
    "F": [[(4, 0), (0, 0), (0, 6)], [(0, 3), (3, 3)]],
    "H": [[(0, 0), (0, 6)], [(4, 0), (4, 6)], [(0, 3), (4, 3)]],
    "J": [[(4, 0), (4, 5), (3, 6), (1, 6), (0, 5)]],
    "K": [[(0, 0), (0, 6)], [(4, 0), (0, 3.6)], [(1.3, 2.6), (4, 6)]],
    "M": [[(0, 6), (0, 0), (2, 3), (4, 0), (4, 6)]],
    "N": [[(0, 6), (0, 0), (4, 6), (4, 0)]],
    "P": [[(0, 6), (0, 0), (3, 0), (4, 1), (4, 2), (3, 3), (0, 3)]],
    "R": [[(0, 6), (0, 0), (3, 0), (4, 1), (4, 2), (3, 3), (0, 3)], [(2, 3), (4, 6)]],
    "T": [[(0, 0), (4, 0)], [(2, 0), (2, 6)]],
    "U": [[(0, 0), (0, 5), (1, 6), (3, 6), (4, 5), (4, 0)]],
    "V": [[(0, 0), (2, 6), (4, 0)]],
    "W": [[(0, 0), (1, 6), (2, 2.5), (3, 6), (4, 0)]],
    "X": [[(0, 0), (4, 6)], [(4, 0), (0, 6)]],
    "Y": [[(0, 0), (2, 3), (4, 0)], [(2, 3), (2, 6)]],
    "3": [[(0, 0), (4, 0), (2, 2.5), (3, 2.5), (4, 3.5), (4, 5), (3, 6), (1, 6), (0, 5)]],
    "4": [[(3, 6), (3, 0), (0, 4), (4, 4)]],
    "6": [[(3.5, 0), (1.5, 0), (0, 2), (0, 5), (1, 6), (3, 6), (4, 5), (4, 4), (3, 3), (0, 3)]],
    "7": [[(0, 0), (4, 0), (1.5, 6)]],
    "9": [[(4, 3), (1, 3), (0, 2), (0, 1), (1, 0), (3, 0), (4, 1), (4, 4), (2.5, 6)]],
}

_random = secrets.SystemRandom()


def _path(points: str, colour: str, width: float, extra: str = "") -> str:
    return f'<path d="{points}" stroke="{colour}" stroke-width="{width:.1f}" fill="none"{extra}/>'


def draw_code(code: str) -> str:
    """The code as an SVG made only of paths, bent and with noise over it."""
    between = _random.uniform
    parts = [f'<rect width="{WIDTH}" height="{HEIGHT}" rx="8" fill="#F8F5EE"/>']
    for colour in ("#A1998B", "#C9D0EC", "#D3CBBA", "#A1998B"):
        curve = (
            f"M{between(0, 20):.1f} {between(5, 55):.1f} "
            f"C{between(40, 80):.1f} {between(0, 60):.1f} "
            f"{between(100, 140):.1f} {between(0, 60):.1f} "
            f"{between(160, 180):.1f} {between(5, 55):.1f}"
        )
        parts.append(_path(curve, colour, between(1, 2)))
    step = (WIDTH - 24) / len(code)
    for place, character in enumerate(code):
        scale = between(5.2, 6.4)
        centre_x = 12 + step * place + step / 2
        centre_y = HEIGHT / 2 + between(-4, 4)
        angle = math.radians(between(-22, 22))
        skew = between(-0.25, 0.25)
        colour = _random.choice(["#1B2340", "#212E73", "#433D35", "#1A245C"])
        for stroke in GLYPHS[character]:
            points = []
            for x, y in stroke:
                # Centre the glyph, shake, skew and turn it, then move it into place
                down = y - 3 + between(-0.22, 0.22)
                across = x - 2 + between(-0.22, 0.22) + skew * down
                turned_x = across * math.cos(angle) - down * math.sin(angle)
                turned_y = across * math.sin(angle) + down * math.cos(angle)
                points.append(
                    f"{centre_x + turned_x * scale:.1f} {centre_y + turned_y * scale:.1f}"
                )
            rounded = ' stroke-linecap="round" stroke-linejoin="round"'
            parts.append(_path("M" + " L".join(points), colour, between(2.2, 3), rounded))
    crossing = (
        f"M0 {between(20, 40):.1f} Q{WIDTH / 2:.1f} {between(0, 60):.1f} "
        f"{WIDTH} {between(20, 40):.1f}"
    )
    parts.append(_path(crossing, "#675F53", 1.4, ' opacity="0.7"'))
    parts.extend(
        f'<circle cx="{between(0, WIDTH):.1f}" cy="{between(0, HEIGHT):.1f}" '
        f'r="{between(0.6, 1.4):.1f}" fill="#675F53" opacity="0.5"/>'
        for _ in range(30)
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
        f'viewBox="0 0 {WIDTH} {HEIGHT}">{"".join(parts)}</svg>'
    )


@dataclass(frozen=True)
class Challenge:
    id: str
    image: str  # the picture as a data: address


class Captcha:
    """Gives out one-time challenges and checks the answers."""

    def __init__(self, now: Callable[[], datetime] = utc_now) -> None:
        self._now = now
        self._live: dict[str, tuple[str, datetime]] = {}

    def issue(self) -> Challenge:
        self._sweep()
        challenge_id = secrets.token_hex(16)
        code = "".join(_random.choice(ALPHABET) for _ in range(LENGTH))
        self._live[challenge_id] = (code, self._now() + LIFETIME)
        picture = base64.b64encode(draw_code(code).encode()).decode()
        return Challenge(challenge_id, f"data:image/svg+xml;base64,{picture}")

    def verify(self, challenge_id: str, answer: str) -> bool:
        """Whether the answer is right. A challenge can be answered once, right or wrong."""
        code, expires = self._live.pop(challenge_id, ("", self._now()))
        if not code or self._now() > expires:
            return False
        given = "".join(answer.split()).upper()
        return hmac.compare_digest(given.encode(), code.encode())

    def peek(self, challenge_id: str) -> str | None:
        """For tests only: the code of a live challenge."""
        return self._live.get(challenge_id, (None, None))[0]

    def _sweep(self) -> None:
        now = self._now()
        for challenge_id in [key for key, (_, expires) in self._live.items() if expires < now]:
            del self._live[challenge_id]
        while len(self._live) >= MOST_AT_ONCE:  # still too many: drop the oldest
            del self._live[next(iter(self._live))]
