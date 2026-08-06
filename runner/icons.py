"""Tray icons, drawn at runtime with Pillow.

Generated rather than shipped so the build has no binary image assets to keep in
sync with the code.
"""
from __future__ import annotations

from PIL import Image, ImageDraw

from runner.supervisor import RunnerState as S

_SIZE = 64

# connecting and offline share grey: to a user both mean "not working right
# now". They are told apart by the status line, not the icon.
_COLOR = {
    S.UNPAIRED: (150, 150, 150, 255),
    S.CONNECTING: (150, 150, 150, 255),
    S.OFFLINE: (150, 150, 150, 255),
    S.IDLE: (25, 135, 84, 255),
    S.RUNNING: (13, 110, 253, 255),
}


def make(state: str) -> Image.Image:
    img = Image.new("RGBA", (_SIZE, _SIZE), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((6, 6, _SIZE - 6, _SIZE - 6),
              fill=_COLOR.get(state, _COLOR[S.OFFLINE]))
    if state == S.UNPAIRED:
        # A hole marks "needs setup", so it differs from plain grey at a glance.
        d.ellipse((26, 26, _SIZE - 26, _SIZE - 26), fill=(0, 0, 0, 0))
    return img
