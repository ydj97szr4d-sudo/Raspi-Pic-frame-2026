"""More animation styles for the badge in ``gfx/brand.py``.

The five original cycles each hand-build their own frames.  These are made
from parts instead, so there can be a hundred of them without a hundred
hand-written functions:

* an **entrance** effect brings the mark in (``presence`` 0 -> 1) -- wipes,
  irises, blinds, spins, flips, slides, bounces, melts, glitches, blurs ...
* a **hold** effect keeps it quietly alive while it is settled -- breathing,
  bobbing, swaying, a shine passing over it, sparkles ...
* an **exit** is an entrance played backwards, either the same effect (a
  *mirror* style) or a different one (a *mixed* style: "Spin in, melt out")
* an **outline** effect draws and erases the thin rounded frame around it.

Every style is the cycle  outline in -> mark in -> hold -> mark out ->
outline out -> a beat of nothing.

Frames are computed one at a time as they are needed and only the current one
is kept.  Pre-building every frame of every style would be around 7 MB per
style (a 160 px badge at 12 fps) -- fine for five styles, not for a hundred on
a Pi.  A mark this small makes each frame a millisecond or two of work.

Nothing here imports ``brand.py`` (it imports this module), so the helpers it
needs are small copies; the geometry object is handed in.
"""
from __future__ import annotations

import math
import random
from functools import lru_cache

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

_FPS = 12


# ------------------------------------------------------------------ helpers
def _ss(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def _back_out(t: float, overshoot: float = 1.9) -> float:
    t = t - 1
    return t * t * ((overshoot + 1) * t + overshoot) + 1


def _bounce_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    if t < 1 / 2.75:
        return 7.5625 * t * t
    if t < 2 / 2.75:
        t -= 1.5 / 2.75
        return 7.5625 * t * t + 0.75
    if t < 2.5 / 2.75:
        t -= 2.25 / 2.75
        return 7.5625 * t * t + 0.9375
    t -= 2.625 / 2.75
    return 7.5625 * t * t + 0.984375


def _mul_alpha(img: Image.Image, m: float) -> Image.Image:
    if m >= 0.999:
        return img
    a = img.split()[3].point(lambda v: int(v * max(0.0, m)))
    out = img.copy()
    out.putalpha(a)
    return out


def _tint(img: Image.Image, rgb: tuple[int, int, int]) -> Image.Image:
    out = Image.new("RGBA", img.size, (*rgb, 0))
    out.putalpha(img.split()[3])
    return out


def _place(geo, img, *, sx=1.0, sy=1.0, rot=0.0, dx=0.0, dy=0.0, alpha=1.0,
           pivot=(0.0, 0.0), into=None):
    """The mark (or any image the size of it) drawn on a transparent badge
    canvas, scaled by (sx, sy) and rotated ``rot`` degrees counter-clockwise
    about ``pivot`` (pixels from the image's centre), then moved by (dx, dy).
    ``into`` draws onto an existing canvas instead of a fresh one."""
    canvas = into if into is not None else geo.blank()
    if sx <= 0.01 or sy <= 0.01 or alpha <= 0.004:
        return canvas
    w, h = img.size
    nw, nh = max(1, round(w * sx)), max(1, round(h * sy))
    im = img if (nw, nh) == (w, h) else img.resize((nw, nh), Image.BILINEAR)
    if alpha < 0.999:
        im = _mul_alpha(im, alpha)
    px, py = pivot
    vsx, vsy = px * sx, py * sy              # the pivot, after scaling
    shift_x, shift_y = px - vsx, py - vsy    # scaling about the pivot keeps it still
    if rot:
        th = math.radians(rot)
        rx = vsx * math.cos(th) + vsy * math.sin(th)
        ry = -vsx * math.sin(th) + vsy * math.cos(th)
        shift_x, shift_y = px - rx, py - ry
        im = im.rotate(rot, resample=Image.BICUBIC, expand=True)
    x = geo.cx_off + w / 2 + dx + shift_x - im.width / 2
    y = geo.cy_off + h / 2 + dy + shift_y - im.height / 2
    canvas.alpha_composite(im, (int(round(x)), int(round(y))))
    return canvas


def _settled(geo):
    c = geo.blank()
    c.alpha_composite(geo.raster, (geo.cx_off, geo.cy_off))
    return c


def _with_alpha_array(img: Image.Image, alpha: np.ndarray) -> Image.Image:
    """``img`` with its alpha multiplied by ``alpha`` (0..1, same height/width)."""
    a = np.asarray(img.split()[3], dtype=np.float32) / 255.0 * alpha
    out = img.copy()
    out.putalpha(Image.fromarray(np.clip(a * 255.0, 0, 255).astype(np.uint8), "L"))
    return out


@lru_cache(maxsize=8)
def _grid(w: int, h: int):
    """Per-pixel keys (all 0..1) the reveal effects threshold against."""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    u = (xx + 0.5) / w
    v = (yy + 0.5) / h
    cx, cy = u - 0.5, v - 0.5
    radius = np.sqrt(cx * cx + cy * cy) / 0.7072
    angle = (np.arctan2(cy, cx) + math.pi) / (2 * math.pi)
    return {"u": u, "v": v, "radius": np.clip(radius, 0, 1), "angle": angle,
            "xx": xx, "yy": yy}


class _Ctx:
    """Per-cycle random data and caches, so the effects stay pure functions of
    (geometry, progress) and a cycle looks the same on every frame."""

    def __init__(self, geo, rng: random.Random):
        self.geo = geo
        self.rng = np.random.default_rng(rng.randrange(1 << 30))
        self._cache: dict = {}

    def get(self, name, make):
        if name not in self._cache:
            self._cache[name] = make()
        return self._cache[name]

    def noise(self):
        g = self.geo
        return self.get("noise", lambda: self.rng.random((g.rh, g.rw)).astype(np.float32))

    def blocks(self, size: int):
        g = self.geo

        def make():
            gh, gw = -(-g.rh // size), -(-g.rw // size)
            cells = self.rng.random((gh, gw)).astype(np.float32)
            return np.kron(cells, np.ones((size, size), np.float32))[:g.rh, :g.rw]
        return self.get(f"blocks{size}", make)

    def row_keys(self):
        g = self.geo
        return self.get("rows", lambda: np.repeat(
            self.rng.random((g.rh, 1)).astype(np.float32), g.rw, axis=1))

    def col_keys(self):
        g = self.geo
        return self.get("cols", lambda: np.repeat(
            self.rng.random((1, g.rw)).astype(np.float32), g.rh, axis=0))

    def padded(self, pad: int = 28):
        """The mark on a roomier canvas, for effects that push pixels outside
        its own bounding box.  Returns (image, pad)."""
        g = self.geo

        def make():
            im = Image.new("RGBA", (g.rw + 2 * pad, g.rh + 2 * pad), (0, 0, 0, 0))
            im.alpha_composite(g.raster, (pad, pad))
            return im
        return self.get(f"padded{pad}", make), pad

    def band_offsets(self, n: int):
        return self.get(f"bands{n}", lambda: self.rng.uniform(-1, 1, n))

    def spark_points(self):
        g = self.geo

        def make():
            a = np.asarray(g.raster.split()[3])
            ys, xs = np.where(a > 120)
            if len(xs) == 0:
                return []
            idx = self.rng.choice(len(xs), size=min(7, len(xs)), replace=False)
            return [(int(xs[i]), int(ys[i]), float(self.rng.random())) for i in idx]
        return self.get("sparks", make)


def _paste_padded(geo, img, pad, ox=0.0, oy=0.0):
    c = geo.blank()
    c.alpha_composite(img, (int(round(geo.cx_off - pad + ox)), int(round(geo.cy_off - pad + oy))))
    return c


# ------------------------------------------------------- reveal (key) effects
def _reveal(key_fn, soft=0.14):
    def fx(g, p, c):
        k = key_fn(g, c)
        m = np.clip((p * (1 + soft) - k) / soft, 0.0, 1.0)
        return _place(g, _with_alpha_array(g.raster, m))
    return fx


def _k(name):
    return lambda g, c: _grid(g.rw, g.rh)[name]


def _k_inv(name):
    return lambda g, c: 1.0 - _grid(g.rw, g.rh)[name]


def _k_diag(sign_u, sign_v):
    def key(g, c):
        gr = _grid(g.rw, g.rh)
        u = gr["u"] if sign_u > 0 else 1 - gr["u"]
        v = gr["v"] if sign_v > 0 else 1 - gr["v"]
        return (u + v) / 2.0
    return key


def _k_blinds(axis, count=7):
    def key(g, c):
        gr = _grid(g.rw, g.rh)
        return np.mod(gr[axis] * count, 1.0)
    return key


def _k_checker(g, c):
    return c.blocks(8)


def _k_dissolve(g, c):
    return c.noise()


def _k_blocks(g, c):
    return c.blocks(5)


def _k_interlace(g, c):
    gr = _grid(g.rw, g.rh)
    row = gr["yy"]
    return ((np.mod(row, 2) * 0.5) + (row / max(1.0, g.rh)) * 0.5)


def _k_center(axis):
    return lambda g, c: np.abs(_grid(g.rw, g.rh)[axis] - 0.5) * 2.0


def _k_diamond(g, c):
    gr = _grid(g.rw, g.rh)
    return np.clip((np.abs(gr["u"] - 0.5) + np.abs(gr["v"] - 0.5)) * 1.0, 0, 1)


def _k_spiral(g, c):
    gr = _grid(g.rw, g.rh)
    return np.clip(gr["angle"] * 0.55 + gr["radius"] * 0.45, 0, 1)


def _k_angle_ccw(g, c):
    return 1.0 - _grid(g.rw, g.rh)["angle"]


# ---------------------------------------------------------- transform effects
def _e_fade(g, p, c):
    return _place(g, g.raster, alpha=_ss(p))


def _e_zoom_in(g, p, c):
    s = _ss(p)
    return _place(g, g.raster, sx=s, sy=s, alpha=min(1.0, p * 2.5))


def _e_zoom_out(g, p, c):
    s = 1.0 + 1.4 * (1 - _ss(p))
    return _place(g, g.raster, sx=s, sy=s, alpha=_ss(p))


def _e_spring(g, p, c):
    s = max(0.0, _back_out(p))
    return _place(g, g.raster, sx=s, sy=s, alpha=min(1.0, p * 3))


def _e_elastic(g, p, c):
    s = 1.0 - (1 - p) * math.exp(-4 * p) * math.cos(p * math.pi * 5)
    s = max(0.0, s)
    return _place(g, g.raster, sx=s, sy=s, alpha=min(1.0, p * 4))


def _e_heartbeat(g, p, c):
    if p < 0.45:
        s = 1.28 * _ss(p / 0.45)
    elif p < 0.7:
        s = 1.28 - 0.38 * _ss((p - 0.45) / 0.25)
    elif p < 0.85:
        s = 0.9 + 0.17 * _ss((p - 0.7) / 0.15)
    else:
        s = 1.07 - 0.07 * _ss((p - 0.85) / 0.15)
    return _place(g, g.raster, sx=s, sy=s, alpha=min(1.0, p * 3))


def _e_spin_cw(g, p, c):
    e = _ss(p)
    return _place(g, g.raster, sx=e, sy=e, rot=-360 * (1 - e), alpha=min(1.0, p * 3))


def _e_spin_ccw(g, p, c):
    e = _ss(p)
    return _place(g, g.raster, sx=e, sy=e, rot=360 * (1 - e), alpha=min(1.0, p * 3))


def _e_flip_h(g, p, c):
    return _place(g, g.raster, sx=math.sin(p * math.pi / 2), alpha=min(1.0, p * 3))


def _e_flip_v(g, p, c):
    return _place(g, g.raster, sy=math.sin(p * math.pi / 2), alpha=min(1.0, p * 3))


def _slide(vx, vy):
    def fx(g, p, c):
        d = (1 - _ss(p)) * g.out * 0.8
        return _place(g, g.raster, dx=vx * d, dy=vy * d, alpha=min(1.0, p * 3))
    return fx


def _e_drop_bounce(g, p, c):
    return _place(g, g.raster, dy=-(1 - _bounce_out(p)) * g.out * 0.7, alpha=min(1.0, p * 5))


def _e_rise_bounce(g, p, c):
    return _place(g, g.raster, dy=(1 - _bounce_out(p)) * g.out * 0.7, alpha=min(1.0, p * 5))


def _e_swing(g, p, c):
    rot = 70 * (1 - p) ** 1.5 * math.cos(p * math.pi * 5)
    return _place(g, g.raster, rot=rot, pivot=(0.0, -g.rh / 2), alpha=min(1.0, p * 4))


def _e_stretch_x(g, p, c):
    e = _ss(p)
    return _place(g, g.raster, sx=1 + 2.2 * (1 - e), alpha=e)


def _e_stretch_y(g, p, c):
    e = _ss(p)
    return _place(g, g.raster, sy=1 + 2.2 * (1 - e), alpha=e)


def _e_shear(g, p, c):
    e = _ss(p)
    sh = 0.7 * (1 - e)
    im, pad = c.padded()
    w, h = im.size
    out = im.transform((w, h), Image.AFFINE, (1, sh, -sh * h / 2, 0, 1, 0), Image.BICUBIC)
    return _paste_padded(g, _mul_alpha(out, e), pad)


def _e_unfold_down(g, p, c):
    return _place(g, g.raster, sy=_ss(p), pivot=(0.0, -g.rh / 2), alpha=min(1.0, p * 4))


def _e_grow_up(g, p, c):
    return _place(g, g.raster, sy=_ss(p), pivot=(0.0, g.rh / 2), alpha=min(1.0, p * 4))


def _e_orbit(g, p, c):
    e = _ss(p)
    ang = (1 - e) * 2 * math.pi * 1.2
    r = (1 - e) * g.out * 0.45
    s = 0.4 + 0.6 * e
    return _place(g, g.raster, sx=s, sy=s, dx=math.cos(ang) * r, dy=math.sin(ang) * r,
                  alpha=min(1.0, p * 3))


def _e_spiral_in(g, p, c):
    e = _ss(p)
    ang = (1 - e) * 2 * math.pi * 1.5
    r = (1 - e) * g.out * 0.5
    return _place(g, g.raster, sx=e, sy=e, rot=(1 - e) * 360, dx=math.cos(ang) * r,
                  dy=math.sin(ang) * r, alpha=min(1.0, p * 3))


def _e_shoot(g, p, c):
    e = _ss(p)
    canvas = g.blank()
    for i in range(4, 0, -1):
        d = (1 - e) * (1 + 0.12 * i) * g.out * 0.9      # the trail closes up as it lands
        _place(g, g.raster, dx=-d, dy=-d,
               alpha=0.18 * (5 - i) / 4 * min(1.0, p * 3) * min(1.0, (1 - e) * 5), into=canvas)
    d = (1 - e) * g.out * 0.9
    return _place(g, g.raster, dx=-d, dy=-d, alpha=min(1.0, p * 3), into=canvas)


def _e_echo(g, p, c):
    e = _ss(p)
    canvas = g.blank()
    for i in range(4, 0, -1):
        _place(g, g.raster, dx=(1 - e) * i * g.out * 0.09,
               alpha=0.2 * (5 - i) / 4 * e * min(1.0, (1 - e) * 5), into=canvas)
    return _place(g, g.raster, alpha=e, into=canvas)


# ------------------------------------------------ distortion / colour effects
def _shift_rows(arr: np.ndarray, shifts) -> np.ndarray:
    out = np.zeros_like(arr)
    w = arr.shape[1]
    for y, s in enumerate(shifts):
        s = int(s)
        if s == 0:
            out[y] = arr[y]
        elif s > 0:
            if s < w:
                out[y, s:] = arr[y, :w - s]
        else:
            if -s < w:
                out[y, :w + s] = arr[y, -s:]
    return out


def _from_array(arr: np.ndarray) -> Image.Image:
    return Image.fromarray(arr, "RGBA")


def _e_ripple(g, p, c):
    im, pad = c.padded()
    a = np.asarray(im)
    e = _ss(p)
    ys = np.arange(a.shape[0])
    shifts = np.round(14 * (1 - e) * np.sin(ys * 0.45 + p * 14))
    return _paste_padded(g, _mul_alpha(_from_array(_shift_rows(a, shifts)), min(1.0, p * 2.5)), pad)


def _e_wave_v(g, p, c):
    im, pad = c.padded()
    a = np.asarray(im).transpose(1, 0, 2)
    e = _ss(p)
    xs = np.arange(a.shape[0])
    shifts = np.round(12 * (1 - e) * np.sin(xs * 0.4 + p * 12))
    out = _shift_rows(np.ascontiguousarray(a), shifts).transpose(1, 0, 2)
    return _paste_padded(g, _mul_alpha(_from_array(np.ascontiguousarray(out)), min(1.0, p * 2.5)), pad)


def _e_slices_h(g, p, c):
    im, pad = c.padded()
    a = np.asarray(im)
    bands = 12
    offs = c.band_offsets(bands)
    decay = max(0.0, 1 - p * 1.25)
    height = a.shape[0]
    shifts = [offs[min(bands - 1, int(y * bands / height))] * decay * g.out * 0.4 for y in range(height)]
    return _paste_padded(g, _mul_alpha(_from_array(_shift_rows(a, shifts)), min(1.0, 0.4 + p)), pad)


def _e_slices_v(g, p, c):
    im, pad = c.padded()
    a = np.ascontiguousarray(np.asarray(im).transpose(1, 0, 2))
    bands = 12
    offs = c.band_offsets(bands)
    decay = max(0.0, 1 - p * 1.25)
    width = a.shape[0]
    shifts = [offs[min(bands - 1, int(x * bands / width))] * decay * g.out * 0.4 for x in range(width)]
    out = np.ascontiguousarray(_shift_rows(a, shifts).transpose(1, 0, 2))
    return _paste_padded(g, _mul_alpha(_from_array(out), min(1.0, 0.4 + p)), pad)


def _e_melt(g, p, c):
    im, pad = c.padded()
    a = np.ascontiguousarray(np.asarray(im).transpose(1, 0, 2))     # columns as rows
    delays = c.get("melt", lambda: c.rng.random(a.shape[0]).astype(np.float32) * 0.5)
    drop = g.out * 0.6
    shifts = np.round(-(1 - np.clip(p * 1.5 - delays, 0, 1)) * drop)
    out = np.ascontiguousarray(_shift_rows(a, shifts).transpose(1, 0, 2))
    return _paste_padded(g, _from_array(out), pad)


def _remap(g, c, src_x, src_y, alpha=1.0):
    im, pad = c.padded()
    a = np.asarray(im)
    h, w = a.shape[:2]
    xi = np.clip(np.round(src_x), 0, w - 1).astype(np.int32)
    yi = np.clip(np.round(src_y), 0, h - 1).astype(np.int32)
    return _paste_padded(g, _mul_alpha(_from_array(np.ascontiguousarray(a[yi, xi])), alpha), pad)


def _padded_grid(g, c):
    im, _ = c.padded()
    w, h = im.size
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    return xx - w / 2, yy - h / 2, math.hypot(w, h) / 2


def _e_swirl(g, p, c):
    dx, dy, r_max = _padded_grid(g, c)
    e = _ss(p)
    r = np.sqrt(dx * dx + dy * dy)
    twist = 5.0 * (1 - e) * (1 - np.clip(r / (r_max * 0.8), 0, 1)) ** 2
    cs, sn = np.cos(twist), np.sin(twist)
    sx = dx * cs - dy * sn
    sy = dx * sn + dy * cs
    return _remap(g, c, sx + dx.shape[1] / 2, sy + dx.shape[0] / 2, alpha=min(1.0, p * 2.5))


def _e_bulge(g, p, c):
    dx, dy, r_max = _padded_grid(g, c)
    e = _ss(p)
    r = np.sqrt(dx * dx + dy * dy) / (r_max * 0.7)
    k = 1.0 + 1.6 * (1 - e) * np.clip(1 - r, 0, 1)
    return _remap(g, c, dx / k + dx.shape[1] / 2, dy / k + dx.shape[0] / 2, alpha=min(1.0, p * 2.5))


def _e_pixelate(g, p, c):
    e = _ss(p)
    block = max(1, int(1 + (1 - e) * 16))
    w2, h2 = max(1, g.rw // block), max(1, g.rh // block)
    small = g.raster.resize((w2, h2), Image.NEAREST).resize((g.rw, g.rh), Image.NEAREST)
    return _place(g, _mul_alpha(small, min(1.0, p * 3)))


def _e_blur(g, p, c):
    e = _ss(p)
    r = (1 - e) * 7.0
    im = g.raster.filter(ImageFilter.GaussianBlur(r)) if r > 0.15 else g.raster
    return _place(g, im, alpha=0.3 + 0.7 * e)


def _e_blur_zoom(g, p, c):
    e = _ss(p)
    r = (1 - e) * 6.0
    im = g.raster.filter(ImageFilter.GaussianBlur(r)) if r > 0.15 else g.raster
    s = 1 + 0.5 * (1 - e)
    return _place(g, im, sx=s, sy=s, alpha=0.2 + 0.8 * e)


def _e_rgb_split(g, p, c):
    e = _ss(p)
    d = (1 - e) * g.out * 0.07
    canvas = g.blank()
    _place(g, _tint(g.raster, (60, 220, 255)), dx=-d, alpha=0.8 * (1 - e) + 0.0, into=canvas)
    _place(g, _tint(g.raster, (255, 60, 90)), dx=d, alpha=0.8 * (1 - e), into=canvas)
    return _place(g, g.raster, alpha=0.2 + 0.8 * e, into=canvas)


def _e_flicker(g, p, c):
    step = int(p * 16)
    on = random.Random(step * 7919 + 13).random() < (p ** 1.3)
    return _place(g, g.raster, alpha=1.0 if (on or p > 0.92) else 0.12)


def _e_strobe(g, p, c):
    if p > 0.8:
        return _place(g, g.raster)
    return _place(g, g.raster, alpha=1.0 if int(p * 10) % 2 == 1 else 0.08)


def _e_glow_up(g, p, c):
    e = _ss(p)
    glow = c.get("glow", lambda: g.raster.filter(ImageFilter.GaussianBlur(6)))
    canvas = _place(g, glow, alpha=0.9 * (1 - e) * min(1.0, p * 4 + 0.2))
    return _place(g, g.raster, alpha=e, into=canvas)


def _e_curtain(g, p, c):
    d = (1 - _ss(p)) * g.out * 0.6
    half = g.rw // 2
    left = g.raster.crop((0, 0, half, g.rh))
    right = g.raster.crop((half, 0, g.rw, g.rh))
    canvas = g.blank()
    a = min(1.0, p * 3)
    canvas.alpha_composite(_mul_alpha(left, a), (round(g.cx_off - d), g.cy_off))
    canvas.alpha_composite(_mul_alpha(right, a), (round(g.cx_off + half + d), g.cy_off))
    return canvas


def _e_split_v(g, p, c):
    d = (1 - _ss(p)) * g.out * 0.6
    half = g.rh // 2
    top = g.raster.crop((0, 0, g.rw, half))
    bottom = g.raster.crop((0, half, g.rw, g.rh))
    canvas = g.blank()
    a = min(1.0, p * 3)
    canvas.alpha_composite(_mul_alpha(top, a), (g.cx_off, round(g.cy_off - d)))
    canvas.alpha_composite(_mul_alpha(bottom, a), (g.cx_off, round(g.cy_off + half + d)))
    return canvas


#: (key, label, effect), in the order the settings page lists them.
ENTRANCES: tuple[tuple[str, str, object], ...] = (
    ("wipe_right", "Wipe from the left", _reveal(_k("u"))),
    ("wipe_left", "Wipe from the right", _reveal(_k_inv("u"))),
    ("wipe_down", "Wipe from the top", _reveal(_k("v"))),
    ("wipe_up", "Wipe from the bottom", _reveal(_k_inv("v"))),
    ("diag_br", "Diagonal wipe, top-left start", _reveal(_k_diag(1, 1))),
    ("diag_tl", "Diagonal wipe, bottom-right start", _reveal(_k_diag(-1, -1))),
    ("diag_tr", "Diagonal wipe, bottom-left start", _reveal(_k_diag(1, -1))),
    ("diag_bl", "Diagonal wipe, top-right start", _reveal(_k_diag(-1, 1))),
    ("iris_open", "Iris opening", _reveal(_k("radius"))),
    ("iris_close", "Iris closing in", _reveal(_k_inv("radius"))),
    ("clock_cw", "Clock wipe", _reveal(_k("angle"))),
    ("clock_ccw", "Clock wipe, backwards", _reveal(_k_angle_ccw)),
    ("blinds_h", "Horizontal blinds", _reveal(_k_blinds("v"), 0.25)),
    ("blinds_v", "Vertical blinds", _reveal(_k_blinds("u"), 0.25)),
    ("checker", "Checkerboard", _reveal(_k_checker, 0.1)),
    ("dissolve", "Pixel dissolve", _reveal(_k_dissolve, 0.1)),
    ("blocks", "Block dissolve", _reveal(_k_blocks, 0.1)),
    ("interlace", "Interlaced lines", _reveal(_k_interlace, 0.1)),
    ("rain_rows", "Random rows", _reveal(lambda g, c: c.row_keys(), 0.1)),
    ("rain_cols", "Random columns", _reveal(lambda g, c: c.col_keys(), 0.1)),
    ("center_h", "Opens from the middle (across)", _reveal(_k_center("v"))),
    ("center_v", "Opens from the middle (down)", _reveal(_k_center("u"))),
    ("diamond", "Diamond reveal", _reveal(_k_diamond)),
    ("spiral_reveal", "Spiral reveal", _reveal(_k_spiral)),
    ("fade", "Fade", _e_fade),
    ("zoom_in", "Zoom in", _e_zoom_in),
    ("zoom_out", "Settle from large", _e_zoom_out),
    ("spring", "Spring pop", _e_spring),
    ("elastic", "Elastic", _e_elastic),
    ("heartbeat", "Heartbeat", _e_heartbeat),
    ("spin_cw", "Spin in, clockwise", _e_spin_cw),
    ("spin_ccw", "Spin in, anticlockwise", _e_spin_ccw),
    ("flip_h", "Flip open (sideways)", _e_flip_h),
    ("flip_v", "Flip open (upright)", _e_flip_v),
    ("slide_left", "Slide in from the left", _slide(-1, 0)),
    ("slide_right", "Slide in from the right", _slide(1, 0)),
    ("slide_up", "Slide in from the top", _slide(0, -1)),
    ("slide_down", "Slide in from the bottom", _slide(0, 1)),
    ("drop_bounce", "Drop and bounce", _e_drop_bounce),
    ("rise_bounce", "Rise and bounce", _e_rise_bounce),
    ("swing", "Swing from a hook", _e_swing),
    ("stretch_x", "Stretch in (wide)", _e_stretch_x),
    ("stretch_y", "Stretch in (tall)", _e_stretch_y),
    ("shear", "Straighten up", _e_shear),
    ("unfold_down", "Unfold downwards", _e_unfold_down),
    ("grow_up", "Grow upwards", _e_grow_up),
    ("orbit", "Orbit in", _e_orbit),
    ("spiral_in", "Spiral in", _e_spiral_in),
    ("shoot", "Shoot in with a trail", _e_shoot),
    ("echo", "Echo", _e_echo),
    ("ripple", "Ripple", _e_ripple),
    ("wave_v", "Wave (upright)", _e_wave_v),
    ("slices_h", "Slices (sideways)", _e_slices_h),
    ("slices_v", "Slices (upright)", _e_slices_v),
    ("melt", "Melt up", _e_melt),
    ("swirl", "Swirl", _e_swirl),
    ("bulge", "Bulge", _e_bulge),
    ("pixelate", "Pixelate", _e_pixelate),
    ("blur", "Blur in", _e_blur),
    ("blur_zoom", "Blur and zoom", _e_blur_zoom),
    ("rgb_split", "Colour split", _e_rgb_split),
    ("flicker", "Neon flicker", _e_flicker),
    ("strobe", "Strobe", _e_strobe),
    ("glow_up", "Glow up", _e_glow_up),
    ("curtain", "Curtains open", _e_curtain),
    ("split_v", "Split from top and bottom", _e_split_v),
)
_ENTRANCE = {key: fx for key, _label, fx in ENTRANCES}
_ENTRANCE_LABEL = {key: label for key, label, _fx in ENTRANCES}


# ------------------------------------------------------------- hold effects
def _h_still(g, t, c):
    return _settled(g)


def _h_breathe(g, t, c):
    s = 1 + 0.03 * math.sin(2 * math.pi * t * 1.5)
    return _place(g, g.raster, sx=s, sy=s)


def _h_bob(g, t, c):
    return _place(g, g.raster, dy=math.sin(2 * math.pi * t * 1.5) * g.out * 0.014)


def _h_sway(g, t, c):
    return _place(g, g.raster, rot=3.5 * math.sin(2 * math.pi * t * 1.2))


def _h_glow(g, t, c):
    glow = c.get("hglow", lambda: g.raster.filter(ImageFilter.GaussianBlur(5)))
    a = 0.14 + 0.26 * (0.5 + 0.5 * math.sin(2 * math.pi * t * 1.5))
    canvas = _place(g, glow, alpha=a)
    return _place(g, g.raster, into=canvas)


def _h_shine(g, t, c):
    gr = _grid(g.rw, g.rh)
    key = (gr["u"] + gr["v"]) / 2.0
    centre = -0.25 + 1.5 * t
    band = np.exp(-(((key - centre) / 0.09) ** 2)) * 0.75
    a = np.asarray(g.raster).astype(np.float32)
    rgb = a[..., :3] + (255.0 - a[..., :3]) * band[..., None]
    out = np.dstack([rgb, a[..., 3]])
    return _place(g, Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGBA"))


def _h_flap(g, t, c):
    ph = math.sin(2 * math.pi * t * 3)
    return _place(g, g.raster, sx=1 - 0.02 * ph, sy=1 + 0.035 * ph)


def _h_flicker(g, t, c):
    on = random.Random(int(t * 24) * 31 + 5).random()
    return _place(g, g.raster, alpha=0.55 if on < 0.12 else 1.0)


def _h_wobble(g, t, c):
    return _place(g, g.raster, rot=7 * math.exp(-3 * t) * math.sin(2 * math.pi * t * 3.5))


def _h_float(g, t, c):
    r = g.out * 0.012
    return _place(g, g.raster, dx=math.cos(2 * math.pi * t) * r, dy=math.sin(2 * math.pi * t) * r)


def _h_sparkle(g, t, c):
    canvas = _settled(g)
    d = ImageDraw.Draw(canvas, "RGBA")
    arm = max(2, g.out * 0.03)
    for x, y, phase in c.spark_points():
        life = (t * 1.6 + phase) % 1.0
        a = math.sin(math.pi * life) ** 2
        if a < 0.05:
            continue
        cx, cy = g.cx_off + x, g.cy_off + y
        s = arm * (0.4 + a)
        col = (255, 255, 255, int(235 * a))
        d.line([(cx - s, cy), (cx + s, cy)], fill=col, width=1)
        d.line([(cx, cy - s), (cx, cy + s)], fill=col, width=1)
    return canvas


def _h_lean(g, t, c):
    ph = math.sin(2 * math.pi * t * 1.0)
    return _place(g, g.raster, rot=2.5 * ph, dx=ph * g.out * 0.01)


HOLDS = (_h_still, _h_breathe, _h_bob, _h_sway, _h_glow, _h_shine, _h_flap, _h_flicker,
         _h_wobble, _h_float, _h_sparkle, _h_lean)


# --------------------------------------------------------- outline effects
def _outline(geo, variant: str, p: float):
    """The badge's outline drawn ``p`` (0..1) of the way."""
    c = geo.blank()
    if p <= 0.002:
        return c
    if p >= 0.999 or variant == "none":
        geo.with_outline(c)
        return c
    e = _ss(p)
    if variant == "cw":
        geo.with_outline(c, geo.outline_sweep_mask(e))
    elif variant == "ccw":
        geo.with_outline(c, ImageOps.mirror(geo.outline_sweep_mask(e)))
    elif variant == "bottom":
        geo.with_outline(c, geo.outline_sweep_mask(e, start_angle=math.pi / 2))
    elif variant == "iris":
        geo.with_outline(c, geo.outline_iris_mask(e))
    elif variant == "fade":
        ol = geo.outline.copy()
        ol.putalpha(ol.split()[3].point(lambda v: int(v * e)))
        c.alpha_composite(ol)
    elif variant == "wipe":
        w = geo.out
        cols = ((np.arange(w, dtype=np.float32) + 0.5) / w <= e).astype(np.uint8) * 255
        geo.with_outline(c, Image.fromarray(np.tile(cols, (w, 1)), "L"))
    else:                                   # "grow"
        s = 0.55 + 0.45 * e
        w = max(1, int(geo.out * s))
        im = geo.outline.resize((w, w), Image.BILINEAR)
        im = _mul_alpha(im, e)
        c.alpha_composite(im, ((geo.out - w) // 2, (geo.out - w) // 2))
    return c


OUTLINES = ("cw", "ccw", "bottom", "iris", "fade", "wipe", "grow")


# ----------------------------------------------------------------- styles
def _label_for(key: str) -> str:
    if "+" in key:
        a, b = key.split("+", 1)
        return f"{_ENTRANCE_LABEL[a]} \u2192 {_ENTRANCE_LABEL[b]}"      # arrives, then leaves
    return _ENTRANCE_LABEL[key]


def _build_style_table() -> tuple[tuple[str, str, str, str], ...]:
    """(style key, label, entrance key, exit key) for every style:

    one *mirror* style per entrance (it leaves the way it arrived), then a
    batch of *mixed* styles pairing different entrances for the arrival and
    the departure.  The pairs are a fixed arithmetic walk, not random, so a
    saved style name means the same thing after every update.
    """
    keys = [k for k, _l, _f in ENTRANCES]
    table = [(k, _ENTRANCE_LABEL[k], k, k) for k in keys]
    n = len(keys)
    seen = set()
    i = 0
    while len(table) < n + 45 and i < n * 4:
        a = keys[(i * 5 + 1) % n]
        b = keys[(i * 11 + 7) % n]
        i += 1
        if a == b or (a, b) in seen:
            continue
        seen.add((a, b))
        key = f"{a}+{b}"
        table.append((key, _label_for(key), a, b))
    return tuple(table)


STYLE_TABLE = _build_style_table()
NEW_STYLES: tuple[tuple[str, str], ...] = tuple((k, label) for k, label, _a, _b in STYLE_TABLE)
NEW_STYLE_NAMES = frozenset(k for k, _l in NEW_STYLES)
_STYLE_PARTS = {k: (a, b, idx) for idx, (k, _l, a, b) in enumerate(STYLE_TABLE)}

# Seconds per phase.
_T_OUTLINE_IN, _T_MARK_IN, _T_HOLD, _T_MARK_OUT, _T_OUTLINE_OUT, _T_BLANK = 0.9, 1.0, 1.3, 0.9, 0.6, 0.3


class LazyFrames:
    """A cycle whose frames are drawn when asked for.  Behaves like the list of
    images the other styles return (``len`` and indexing) but keeps only the
    last frame, so memory does not grow with the number of styles played."""

    def __init__(self, count: int, render):
        self._count = count
        self._render = render
        self._last: tuple[int, Image.Image] | None = None

    def __len__(self) -> int:
        return self._count

    def __getitem__(self, index: int) -> Image.Image:
        index = max(0, min(self._count - 1, int(index)))
        if self._last is not None and self._last[0] == index:
            return self._last[1]
        image = self._render(index)
        self._last = (index, image)
        return image


def build_cycle(name: str, geo, rng: random.Random) -> LazyFrames:
    """The frames of style ``name`` (a key of ``NEW_STYLE_NAMES``)."""
    enter_key, exit_key, idx = _STYLE_PARTS[name]
    enter, leave = _ENTRANCE[enter_key], _ENTRANCE[exit_key]
    hold = HOLDS[(idx * 5 + 3) % len(HOLDS)]
    outline = OUTLINES[(idx * 3 + 1) % len(OUTLINES)]
    ctx_in, ctx_out, ctx_hold = _Ctx(geo, rng), _Ctx(geo, rng), _Ctx(geo, rng)

    def n(seconds: float) -> int:
        return max(2, int(_FPS * seconds))

    phases = [("ol_in", n(_T_OUTLINE_IN)), ("in", n(_T_MARK_IN)), ("hold", n(_T_HOLD)),
              ("out", n(_T_MARK_OUT)), ("ol_out", n(_T_OUTLINE_OUT)), ("blank", n(_T_BLANK))]
    total = sum(count for _name, count in phases)

    def render(i: int) -> Image.Image:
        for phase, count in phases:
            if i < count:
                break
            i -= count
        t = i / (count - 1) if count > 1 else 1.0
        if phase == "ol_in":
            return _outline(geo, outline, t)
        if phase == "ol_out":
            return _outline(geo, outline, 1.0 - t)
        if phase == "blank":
            return geo.blank()
        if phase == "hold":
            body = hold(geo, t, ctx_hold)
        elif phase == "in":
            body = _settled(geo) if t >= 0.999 else enter(geo, t, ctx_in)
            # Nothing may pop into view on the first frame, whatever the effect.
            body = _mul_alpha(body, _ss(t / 0.12)) if t < 0.12 else body
        else:
            p = 1.0 - t
            body = geo.blank() if p <= 0.002 else (_settled(geo) if p >= 0.999
                                                   else leave(geo, p, ctx_out))
            body = _mul_alpha(body, _ss(p / 0.12)) if p < 0.12 else body
        body.alpha_composite(geo.outline)
        return body

    return LazyFrames(total, render)
