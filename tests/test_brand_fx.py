"""The bird's hundred-odd animation styles: all build, none pops or leaks memory."""
import random

import numpy as np

from picframe3.gfx import brand, brand_fx


def test_there_are_over_a_hundred_new_styles_with_unique_names():
    names = [name for name, _ in brand_fx.NEW_STYLES]
    assert len(names) >= 100 and len(set(names)) == len(names)
    assert len(brand.BRAND_STYLES) >= 105
    assert not set(names) & {"dots", "scanline", "pop", "glitch", "focus"}
    assert all(label for _, label in brand.BRAND_STYLES)


def test_style_names_are_stable_across_builds():
    # A saved name must keep meaning the same pairing after an update.
    again = brand_fx._build_style_table()
    assert tuple(row[0] for row in again) == tuple(row[0] for row in brand_fx.STYLE_TABLE)
    assert "wipe_right" in brand_fx.NEW_STYLE_NAMES


def test_every_style_builds_whole_frames_without_error():
    geo = brand._Geometry(96)
    rng = random.Random(0)
    for name, _ in brand_fx.NEW_STYLES:
        cycle = brand_fx.build_cycle(name, geo, rng)
        assert len(cycle) > 30
        for index in (0, len(cycle) // 4, len(cycle) // 2, len(cycle) - 1):
            frame = cycle[index]
            assert frame.size == (96, 96) and frame.mode == "RGBA"
        # the cycle ends on nothing, ready for the next one
        assert np.asarray(cycle[len(cycle) - 1])[..., 3].max() == 0


def test_a_style_keeps_only_the_frame_it_is_showing():
    geo = brand._Geometry(96)
    cycle = brand_fx.build_cycle("melt", geo, random.Random(2))
    first, second = cycle[3], cycle[4]
    assert cycle[4] is second and cycle[3] is not first   # one frame is remembered, not all


def test_the_animator_plays_new_styles_and_ignores_unknown_names():
    animator = brand.BrandAnimator(["melt", "wipe_right+blur", "no-such-style"], 96, seed=1)
    assert animator.styles == [s for s in ["melt", "wipe_right+blur"] if s in brand_fx.NEW_STYLE_NAMES]
    seen = set()
    for i in range(12 * 120):
        image, _ = animator.frame(i / 12)
        assert image is not None
        seen.add(animator._style)
    assert len(seen) >= 1
    assert not animator._cache            # lazy styles are never stored


def test_an_empty_list_means_every_style():
    animator = brand.BrandAnimator([], 96)
    assert len(animator.styles) == len(brand.BRAND_STYLES)
