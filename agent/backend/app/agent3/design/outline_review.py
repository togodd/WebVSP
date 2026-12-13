"""Screen a centered, nose-up shaded ortho sheet for abrupt outline turns."""

from io import BytesIO
from math import atan2, degrees

import numpy as np
from PIL import Image


def review_outline(png: bytes) -> dict:
    """Measure apparent corners, not 3D tangency. Ignore disconnected objects and labels."""
    missing = {'status': 'inconclusive', 'reason': 'No usable centered top outline'}
    with Image.open(BytesIO(png)) as image:
        tile = image.width // 2
        if image.width != image.height or tile < 256:
            return missing
        rgb = np.asarray(image.convert('RGB'))[:tile, :tile]
    # Shaded renderer uses a pale background and grid. Follow the connected
    # central run, so legend entries and detached pods cannot pad the outline.
    mask = rgb.min(axis=2) < 175
    mid = tile // 2
    rows = [i for i in range(tile) if mask[i, mid] and mask[i, mid - 1]]
    if not rows:
        return missing
    runs = []
    for i in rows:
        if not runs or i != runs[-1][-1] + 1:
            runs.append([])
        runs[-1].append(i)
    body = max(runs, key=len)
    if len(body) < tile // 3:
        return missing
    # Look for a concentrated positive change in tangent during the sustained
    # expansion towards maximum span, after the nose and before the tip.
    step = max(5, round(len(body) * 0.035))
    sides = {}
    for side, strip in (('left', mask[:, :mid][:, ::-1]), ('right', mask[:, mid:])):
        widths = [int((~strip[i]).argmax()) for i in body]
        peak = max(widths)
        if peak < 4 * step or peak >= mid - 2:
            return missing
        tip = widths.index(peak)
        start = max(step, int(len(body) * 0.28))
        # Discard the falling edge of a separate forward surface.
        for i in range(start, tip - step):
            if widths[i] - widths[i + 1] > step / 2:
                start = i + 1 + step
        turns = []
        for i in range(start, tip - step + 1):
            if not 0.10 * peak <= widths[i] <= 0.68 * peak:
                continue
            before = atan2(widths[i] - widths[i - step], step)
            after = atan2(widths[i + step] - widths[i], step)
            if after > 0:
                turns.append((degrees(after - before), i))
        if len(turns) < step:
            return missing
        turn, index = max(turns)
        sides[side] = {'turn_deg': round(turn, 1), 'row_px': body[index], 'half_width_px': widths[index]}
    # A coarse visual screening threshold, not an aerodynamic design constraint.
    limit = 30
    return {'status': 'flagged' if any(s['turn_deg'] >= limit for s in sides.values()) else 'screened',
            'limit_deg': limit, 'window_px': step, 'sides': sides, 'scope': 'top outline only; 3D continuity unverified'}
