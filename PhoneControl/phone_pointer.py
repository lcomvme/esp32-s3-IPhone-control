"""Locate the AssistiveTouch pointer by comparing AirPlay frames during known movements."""
from collections import deque
from dataclasses import dataclass
import math
import time

import numpy as np


def pixels(frame):
    return np.frombuffer(frame.bgra, dtype=np.uint8).reshape(frame.height, frame.width, 4)


def same_geometry(a, b):
    if (a.width, a.height, a.client) != (b.width, b.height, b.client):
        raise RuntimeError("Mirror geometry changed. Read the new frame before positioning.")


def difference_disks(background, current):
    """Centers of changed, pointer-sized disks. Coordinates include the window frame."""
    x0, y0, x1, y1 = current.client
    radius = min(x1 - x0, y1 - y0) * .025
    step = max(1, round(radius / 6))
    region = np.s_[y0:y1:step, x0:x1:step, :3]
    a, b = background[region], pixels(current)[region]
    delta = np.max(np.abs(np.subtract(a, b, dtype=np.int16)), axis=2)
    mask = delta > 15
    if mask.mean() > .045:
        raise RuntimeError("The phone screen changed during positioning. Inspect the new screen.")
    # Only a few hundred pixels differ on a still page. Connected components
    # exclude the clock, isolated encoder noise and the stationary AssistiveTouch menu.
    yy, xx = np.nonzero(mask)
    points = set(zip(xx.tolist(), yy.tolist()))
    disks = []
    scale = radius / step
    while points:
        first = points.pop()
        component = [first]
        queue = deque([first])
        while queue:
            x, y = queue.popleft()
            for nxt in ((x-1,y), (x+1,y), (x,y-1), (x,y+1)):
                if nxt in points:
                    points.remove(nxt)
                    component.append(nxt)
                    queue.append(nxt)
        if not .52 * math.pi * scale**2 <= len(component) <= 1.5 * math.pi * scale**2:
            continue
        u, v = np.array(component).T
        width, height = np.ptp(u) + 1, np.ptp(v) + 1
        if not (1.45*scale <= min(width,height) and max(width,height) <= 2.65*scale):
            continue
        cx = (float(u.max()) + float(u.min())) / 2
        cy = (float(v.max()) + float(v.min())) / 2
        inside = (u-cx)**2 + (v-cy)**2 <= (1.13*scale)**2
        if inside.mean() >= .92:
            disks.append((x0 + cx * step, y0 + cy * step))
    return disks


def hid_for_distance(distance, scale):
    # Measured on the 13 mini at 500 px mirror width; interpolate travel
    # distances (in image pixels) produced by increasingly large single reports.
    return float(np.interp(distance / scale, [0, 3, 5.5, 14, 66, 112, 211, 340],
                           [0, 4, 6, 10, 25, 33, 45, 58]))


def ordered_pair(candidates, movement, scale):
    dx, dy = movement
    length = math.hypot(dx, dy)
    pairs = []
    for start in candidates:
        for end in candidates:
            vx, vy = end[0] - start[0], end[1] - start[1]
            along = (vx*dx + vy*dy) / length
            across = abs(vx*dy - vy*dx) / length
            if 29*scale < along < 185*scale and across < max(5*scale, .18*along):
                pairs.append((start,end))
    return pairs[0] if len(pairs) == 1 else None


@dataclass
class Observation:
    frame: object
    position: tuple


class Pointer:
    def __init__(self, window, bridge):
        self.window = window
        self.bridge = bridge
        self.geometry = None
        self.background = None
        self.last = None
        self.corrections = 0

    def observe(self, base, choose, timeout=1.85):
        end = time.perf_counter() + timeout
        previous = None
        while time.perf_counter() < end:
            frame = self.window.capture()
            same_geometry(self.geometry, frame)
            candidate = choose(difference_disks(base, frame))
            if candidate is not None:
                if previous is not None and math.dist(candidate, previous) <= 2*self.scale:
                    return Observation(frame, candidate)
                previous = candidate
            else:
                previous = None
            time.sleep(.055)
        return None

    def move(self, dx, dy):
        self.bridge.move(int(dx), int(dy))
        self.bridge.barrier()

    def acquire(self, first, target):
        self.geometry = first
        l,t,r,b = first.client
        self.scale = min(r-l, b-t) / 500
        # Two separated positions identify which changing disk belongs to the
        # pointer even when it was visible in the starting frame.
        axis = 1 if target[0] >= (l+r)/2 else -1
        self.move(25*axis, 0)
        before = self.observe(pixels(first), lambda pts: pts[0] if pts else None, timeout=1.1)
        middle = before.frame if before else self.window.capture()
        # Two same-direction steps give a complete disk pair even if the
        # previous step landed against a screen edge and clipped the circle.
        for dx in (32*axis, -32*axis, -32*axis, 32*axis):
            self.move(dx, 0)
            def endpoint(pts):
                pair = ordered_pair(pts, (dx,0), self.scale)
                return pair[1] if pair else None
            end = self.observe(pixels(middle), endpoint, timeout=1.65)
            if end:
                x, y = map(round, end.position)
                margin = math.ceil(16*self.scale)
                region = np.s_[max(0,y-margin):y+margin+1,max(0,x-margin):x+margin+1]
                self.background = pixels(end.frame).copy()
                self.background[region] = pixels(middle)[region]
                self.last = end
                return
            middle = self.window.capture()
        raise RuntimeError("Cannot verify pointer movement in the mirror. Check AirPlay and AssistiveTouch.")

    def position(self, x, y, tolerance=4):
        first = self.window.capture()
        l,t,r,b = first.client
        if not (l <= x < r and t <= y < b):
            raise ValueError("Target lies outside the AirPlay client area")
        target = (x, y)
        self.acquire(first, target)
        self.corrections = 0
        for _ in range(11):
            px, py = self.last.position
            distance = math.dist(self.last.position, target)
            if distance <= tolerance:
                return self.last
            count = hid_for_distance(distance, self.scale)
            dx = round(count*(x-px)/distance)
            dy = round(count*(y-py)/distance)
            self.move(dx, dy)
            self.corrections += 1
            def match(pts):
                # Progress in the commanded direction distinguishes a fresh frame
                # from a previously encoded pointer and rejects unrelated circles.
                valid = [p for p in pts if ((p[0]-px)*dx+(p[1]-py)*dy) > 0
                         and math.dist(p,(px,py)) > min(3*self.scale, distance*.35)
                         and math.dist(p,target) < max(distance*.86, 7*self.scale)]
                return valid[0] if len(valid)==1 else None
            end = self.observe(self.background, match)
            if not end:
                raise RuntimeError("Cannot verify the new pointer position. No click was sent.")
            self.last = end
        raise RuntimeError("Pointer did not converge. No click was sent.")

    def confirm(self, target, tolerance):
        frame = self.window.capture()
        same_geometry(self.geometry, frame)
        points = difference_disks(self.background, frame)
        return len([p for p in points if math.dist(p,target)<=tolerance]) == 1
