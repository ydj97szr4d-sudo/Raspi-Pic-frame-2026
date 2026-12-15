import calendar as calendar_module
import datetime
import io
import json
import math
import os
import socket
import subprocess
import threading
import time
import urllib.request
import board
import adafruit_dht
import paho.mqtt.client as mqtt
import yaml
from PIL import Image, ImageDraw, ImageFont, ImageFilter, features as pil_features

try:   # sits next to this file on the Pi; only the Hindi calendar needs it
    import panchang
except ImportError:
    panchang = None

try:   # the clock-face tile's renderer, also beside this file; needs numpy
    import faces
except ImportError:
    faces = None

BROKER = "localhost"
PORT = 1883
TOPIC_TEMP = "home/dht11/temperature"
TOPIC_HUM = "home/dht11/humidity"
TOPIC_JSON = "home/dht11/state"
TOPIC_OUT = "home/outside/temperature"
TOPIC_OUT_MAX = "home/outside/temperature_max"   # today's highest outside temperature (retained, degrees C)
TOPIC_OUT_MIN = "home/outside/temperature_min"   # today's lowest outside temperature (retained, degrees C)
TOPIC_OUTDOOR = "home/outdoor/temperature"   # published by the outdoor Pico W
TOPIC_OUTDOOR_HUM = "home/outdoor/humidity"  # published by the outdoor Pico W
TOPIC_INDOOR_PM25 = "home/indoor_pm25"       # published by pms5003_mqtt.py
TOPIC_INDOOR_PM10 = "home/indoor_pm10"       # published by pms5003_mqtt.py
TOPIC_NP_STATE = "home/music/state"   # retained JSON {"state": playing|paused|idle, "title", "artist",
                                      # "album", "player", "ts"}, published by the JBLPie display
TOPIC_NP_COVER = "home/music/cover"   # retained JPEG bytes of the cover art; an empty payload = no cover
NP_MAX_AGE = 90   # seconds; the publisher repeats the state about every 15 s, so a tile older than this
                  # means the publisher (or its feed from Home Assistant) has stopped -> hide it
TOPIC_TM_STATUS = "home/mac/timemachine_status"    # "ok"/"running"/"stale"/"error",
                                                    # published by mac_timemachine_status.py
TOPIC_TM_AGE_H = "home/mac/timemachine_age_hours"  # hours since the last successful backup
TOPIC_TM_PERCENT = "home/mac/timemachine_percent"  # 0-100, only while status == "running"
TOPIC_TM_GB_DONE = "home/mac/timemachine_gb_done"    # GB copied so far, only while running
TOPIC_TM_GB_TOTAL = "home/mac/timemachine_gb_total"  # GB this backup expects to copy, only while running
OUTDOOR_MAX_AGE = 30 * 60   # seconds; older than this -> fall back to OpenWeather
TM_REPORT_MAX_AGE = 3 * 60 * 60   # seconds; older than this -> treat as "no data from
                                   # the Mac" (asleep, off, or the launchd job stopped),
                                   # same idea as OUTDOOR_MAX_AGE above
WIFI_MAX_AGE = 2 * 60   # seconds; older than this -> hide the Wi-Fi line rather than
                        # show a reading that may no longer be true. PicFrame3 itself
                        # publishes its state roughly every 5s, so this only trips if
                        # the frame's own process (or the broker) has actually stopped.
INTERVAL = 10            # seconds between DHT reads


def _picframe_state_topic():
    """PicFrame3's own MQTT state topic, "<topic_prefix>/<device_id>/state"
    (default "picframe/picframe/state" -- see control/mqtt.py's MqttBridge),
    read once at startup from the same config.yaml this script already
    reads everything else from. mqtt.topic_prefix/device_id aren't treated
    as "live" settings anywhere else in picframe3 either -- changing them
    needs a restart, since they're also baked into Home Assistant discovery
    payloads -- so reading them once here rather than on every call matches
    that."""
    prefix, device_id = "picframe", "picframe"
    try:
        with open(_cfg_path, encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
        mqtt_cfg = cfg.get("mqtt") or {}
        prefix = mqtt_cfg.get("topic_prefix", prefix)
        device_id = mqtt_cfg.get("device_id", device_id)
    except OSError:
        pass
    return f"{prefix}/{device_id}/state"
WEATHER_INTERVAL = 600   # seconds between weather fetches (10 min)

EXTRA_FILE = os.path.expanduser("~/clock_extra.txt")
COUNTDOWN_FILE = os.path.expanduser("~/display_countdown.txt")  # written by motion_display.py

OWM_KEY = "__OWM_KEY__"
LAT, LON = __LAT__, __LON__
WEATHER_URL = (
    "https://api.openweathermap.org/data/2.5/weather"
    f"?lat={LAT}&lon={LON}&units=metric&appid={OWM_KEY}"
)

def write_extra(text):
    tmp = EXTRA_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, EXTRA_FILE)


# ---------------------------------------------------------------------
# Dot-grid + weather-line overlay image, plus the upper-left calendar
# widget (today's date and a small month grid, settings under Config
# section "calendar" / web Settings page "Calendar"). Both live on the
# same PNG, at opposite corners, so they share one viewer.overlay_image
# slot instead of needing a second one from PicFrame3 itself.
#
# PicFrame3's native clock_extra_file mechanism draws text with its own
# bundled font, which turned out to have very sparse glyph coverage (only
# a handful of symbols render; most Unicode dot/circle glyphs show as
# tofu boxes). So instead of feeding text through that path, this writes
# clock_extra_file as an empty string (silencing PicFrame3's own second
# line) and draws the ENTIRE weather line -- text and the idle-countdown
# dot grid together -- as one PNG, via PicFrame3's separate
# viewer.overlay_image mechanism (app.py: _tick_user_overlay(), which
# just watches a PNG's mtime and alpha-composites it full-screen).
#
# The positioning math below is a deliberate replica of PicFrame3's own
# gfx/overlays.py:clock() and gfx/textstyle.py:render_text(), using the
# SAME font, size formula, wrap algorithm and padding/shadow geometry, so
# our line lands pixel-for-pixel where the native text would have been.
# If PicFrame3 changes that layout code in a future update, this will
# need to be re-synced by hand -- it is not calling into their code.
#
# One useful derived identity (not obvious from their source, worth
# keeping documented here): the caption/extra line's BOTTOM edge in their
# native layout always equals screen_height - bottom_margin, regardless
# of the time line's own height or the negative "gap" the two lines are
# merged with -- those terms cancel exactly in the compositing math. So
# we don't need the time line's own metrics at all to place our line.
# ---------------------------------------------------------------------

_cfg_path = os.path.expanduser("~/.config/picframe3/config.yaml")
try:
    with open(_cfg_path, encoding="utf-8") as f:
        _cfg = yaml.safe_load(f) or {}
except OSError:
    _cfg = {}
_viewer_cfg = (_cfg.get("viewer") or {})

FONT_PATH = _viewer_cfg.get("font") or "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"

#: media.fontlib's catalog, copied by hand rather than imported -- this
#: script runs in its own standalone venv (packaging/install_companions.sh),
#: with no picframe3 install to import from, the same reason _wrap_in_panel
#: below is its own copy of gfx/overlays.py's _panel_wrap rather than a
#: shared import. Keep this dict in step with
#: src/picframe3/media/fontlib.py's _LIBRARY by hand.
_FONT_LIBRARY = {
    "DejaVu Sans": ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",),
    "DejaVu Sans Bold": ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",),
    "DejaVu Sans Oblique": ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf",),
    "DejaVu Sans Condensed": ("/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed.ttf",),
    "DejaVu Serif": ("/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",),
    "DejaVu Serif Bold": ("/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",),
    "DejaVu Sans Mono": ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",),
    "Liberation Sans": ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
                        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"),
    "Liberation Sans Bold": ("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
                             "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"),
    "Liberation Sans Italic": ("/usr/share/fonts/truetype/liberation/LiberationSans-Italic.ttf",
                               "/usr/share/fonts/truetype/liberation2/LiberationSans-Italic.ttf"),
    "Liberation Serif": ("/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
                         "/usr/share/fonts/truetype/liberation2/LiberationSerif-Regular.ttf"),
    "Liberation Serif Bold": ("/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
                              "/usr/share/fonts/truetype/liberation2/LiberationSerif-Bold.ttf"),
    "Liberation Mono": ("/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
                        "/usr/share/fonts/truetype/liberation2/LiberationMono-Regular.ttf"),
    "Noto Sans": ("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",),
    "Noto Sans Bold": ("/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",),
    "Noto Serif": ("/usr/share/fonts/truetype/noto/NotoSerif-Regular.ttf",),
    "FreeSans": ("/usr/share/fonts/truetype/freefont/FreeSans.ttf",),
}


def _resolve_font(name):
    """The first installed path for a media.fontlib catalog *name*, or
    FONT_PATH (the frame-wide default) when name is empty, unknown, or none
    of its candidate files exist here -- a bad per-widget font choice falls
    back quietly rather than taking a redraw down."""
    for path in _FONT_LIBRARY.get(name or "", ()):
        if os.path.exists(path):
            return path
    return FONT_PATH
CLOCK_SIZE = int(_viewer_cfg.get("clock_size", 48))
CLOCK_OFFSET_PCT = tuple(_viewer_cfg.get("clock_offset_pct", [3.0, 3.0]))
CLOCK_OPACITY = float(_viewer_cfg.get("clock_opacity", 1.0))
OVERLAY_IMAGE = _viewer_cfg.get("overlay_image") or "/dev/shm/picframe-overlay.png"

# Screen resolution -- PicFrame3 resizes the overlay PNG to fill the real
# screen regardless of the canvas size we draw at, but drawing at the
# WRONG aspect ratio would stretch our circles into ellipses. Confirmed
# via `fbset -s` on this Pi; update here if the display ever changes.
SCREEN_W, SCREEN_H = __SCREEN_W__, __SCREEN_H__

EXTRA_SCALE = 0.34          # overlays.py: clock(..., extra_scale=0.34)
LINE_SPACING = 1.25         # textstyle.TextStyle.line_spacing default
SHADOW_RADIUS = 3.0         # textstyle.TextStyle.shadow_radius default
SHADOW_OPACITY = 0.75       # textstyle.TextStyle.shadow_opacity default
PAD = int(SHADOW_RADIUS * 3)   # textstyle.render_text(): pad if shadow else 2
MAX_WIDTH_FRAC = 0.45       # overlays.py: max_width=int(w * 0.45)

#: Used only if config.yaml has no "overlay" section yet.
DEFAULT_OVERLAY_SETTINGS = {
    "font_size": 0,           # weather line text size in px; 0 = automatic (from viewer.clock_size)
    "dot_count": 16,          # 4x4 grid
    "gap_to_text": 14,        # px between the dot grid and the start of the text
    "show_minmax": True,      # today's high/low under the weather line
    "minmax_size_pct": 72,    # its text size, % of the weather line's
    "minmax_font_family": "",  # "" = same font as the weather line
    "minmax_align": "C",      # L | C | R within the weather text block
    "minmax_gap": 8,          # px from the weather text to the high/low text
    "minmax_style": "below",  # below | fraction (Max over a rule over Min, after AQI)
    "avoid_overlap": True,    # keep the overlay widgets from covering each other
    "avoid_gap": 12,          # px kept clear between widgets when they are moved
    "filled_alpha": 235,
    "unfilled_alpha": 60,
    "background_color": [0, 0, 0],
    "background_opacity": 0.0,   # 0 = old drop-shadowed look, no panel
    "background_padding": 20,
    "font_family": "",
    "border_color": [255, 255, 255],
    "border_width": 0,
    "border_opacity": 0.9,
    "align": "L",
    "min_width_pct": 0.0,
    "corner_radius": -1,
}


def load_overlay_settings():
    """overlay.* from config.yaml, read fresh every call so a change made
    on the web Settings page (section "Weather overlay") reaches this
    already-running process without a restart."""
    settings = dict(DEFAULT_OVERLAY_SETTINGS)
    try:
        with open(_cfg_path, encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
    except OSError:
        return settings
    settings.update(cfg.get("overlay") or {})
    return settings


# ---------------------------------------------------------------------
# Today's outdoor high and low. Tracked from whatever the loop treats as
# "outside" (the outdoor sensor, or OpenWeather when it is silent), kept
# for the calendar day and reset at midnight. Saved to a small file so a
# restart (or a power cut) at 3pm does not forget the morning's low.
MINMAX_FILE = os.path.expanduser("~/outdoor_minmax.json")
daily_minmax = {"date": None, "min": None, "max": None}


def _load_minmax():
    try:
        with open(MINMAX_FILE, encoding="utf-8") as f:
            saved = json.load(f)
        if saved.get("date") == datetime.date.today().isoformat():
            daily_minmax.update({k: saved.get(k) for k in ("date", "min", "max")})
    except (OSError, ValueError):
        pass


def note_outside_temperature(value):
    """Fold one outside reading into today's high/low. Returns True when
    either changed."""
    if value is None:
        return False
    today = datetime.date.today().isoformat()
    changed = False
    if daily_minmax["date"] != today:
        daily_minmax.update({"date": today, "min": value, "max": value})
        changed = True
    else:
        if daily_minmax["min"] is None or value < daily_minmax["min"]:
            daily_minmax["min"] = value
            changed = True
        if daily_minmax["max"] is None or value > daily_minmax["max"]:
            daily_minmax["max"] = value
            changed = True
    if changed:
        try:
            tmp = MINMAX_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(daily_minmax, f)
            os.replace(tmp, MINMAX_FILE)
        except OSError:
            pass
    return changed


def minmax_line():
    """"Max 27°C|Min 14°C", or None before the first reading (or
    when yesterday's numbers are all there is)."""
    if daily_minmax["date"] != datetime.date.today().isoformat():
        return None
    lo, hi = daily_minmax["min"], daily_minmax["max"]
    if lo is None or hi is None:
        return None
    return f"Max {hi:.0f}°C|Min {lo:.0f}°C"


def minmax_values():
    """(max, min) for today, or None -- what minmax_line() formats."""
    if daily_minmax["date"] != datetime.date.today().isoformat():
        return None
    if daily_minmax["min"] is None or daily_minmax["max"] is None:
        return None
    return daily_minmax["max"], daily_minmax["min"]


_load_minmax()


#: Used only if config.yaml has no "calendar" section yet.
DEFAULT_CALENDAR_SETTINGS = {
    "enabled": True,
    "style": "english",
    "offset_pct": [3.0, 3.0],
    "size": 34,
    "grid_size": 20,
    "grid_row_gap": 0,
    "square_padding": 1,
    "text_color": [255, 255, 255],
    "text_opacity": 0.9,
    "background_color": [0, 0, 0],
    "background_opacity": 0.35,
    "holiday_color": "dull_red",
    "show_restricted": True,
    "restricted_color": "amber",
    "font_family": "",
    "border_color": [255, 255, 255],
    "border_width": 0,
    "border_opacity": 0.9,
    "divider_width": 0,
    "divider_color": [255, 255, 255],
    "divider_opacity": 0.5,
    "grid_align_h": "center",
    "grid_align_v": "center",
    "today_fill_color": [255, 255, 255],
    "today_fill_opacity": 0.92,
    "today_border_color": [255, 255, 255],
    "today_border_width": 0,
    "today_border_opacity": 0.9,
    "holiday_align": "L",
    "corner_radius": -1,
}


def load_calendar_settings():
    """calendar.* from config.yaml, read fresh every call so a change made
    on the web Settings page (section "Calendar") reaches this already-
    running process without a restart."""
    settings = dict(DEFAULT_CALENDAR_SETTINGS)
    try:
        with open(_cfg_path, encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
    except OSError:
        return settings
    settings.update(cfg.get("calendar") or {})
    return settings


# Monday=0 .. Sunday=6, matching Python's calendar module. The grid always
# starts the week on Monday -- there is no setting for this yet.
_WEEKDAY_HEADERS = ["M", "T", "W", "T", "F", "S", "S"]

#: Gazetted ("Closed") holidays, copied by hand from the Army Postal Service
#: Corps 2026 calendar (Delhi). Keyed by (month, day) -> festival name. This
#: is the static stand-in for calendar.py's long-deferred "sync to some
#: online calendar to get Indian holidays" -- there's no live source yet,
#: so a new year's dates need adding here by hand until there is one.
HOLIDAYS_BY_YEAR = {
    2026: {
        (1, 26): "Republic Day",
        (3, 4): "Holi",
        (3, 21): "Id-ul-Fitr",
        (3, 26): "Ram Navami",
        (3, 31): "Mahavir Jayanti",
        (4, 3): "Good Friday",
        (5, 1): "Buddha Purnima",
        (5, 27): "Id-ul-Zuha (Bakrid)",
        (6, 26): "Muharram",
        (8, 15): "Independence Day",
        (8, 26): "Milad-un-Nabi",
        (9, 4): "Janmashtami",
        (10, 2): "Gandhi Jayanti",
        (10, 20): "Dussehra",
        (11, 8): "Diwali",
        (11, 24): "Guru Nanak's Birthday",
        (12, 25): "Christmas Day",
    },
    # 2027: the Central Government's gazetted list for Delhi / New Delhi
    # (DoPT order dated 16 July 2026), read from two reproductions of it, not
    # the order itself -- worth a glance against the Army Postal Service
    # Corps calendar when that is out. Independence Day and Milad-un-Nabi
    # both fall on 15 Aug, and this table holds one name per date, so they
    # share an entry.
    2027: {
        (1, 26): "Republic Day",
        (3, 10): "Id-ul-Fitr",
        (3, 23): "Holi",
        (3, 26): "Good Friday",
        (4, 15): "Ram Navami",
        (4, 19): "Mahavir Jayanti",
        (5, 17): "Id-ul-Zuha (Bakrid)",
        (5, 20): "Buddha Purnima",
        (6, 16): "Muharram",
        (8, 15): "Independence Day / Milad-un-Nabi",
        (8, 25): "Janmashtami",
        (10, 2): "Gandhi Jayanti",
        (10, 9): "Dussehra",
        (10, 29): "Diwali",
        (11, 14): "Guru Nanak's Birthday",
        (12, 25): "Christmas Day",
    },
}

#: Optional ("Restricted", RH) holidays -- the second column on the Army
#: Postal Corps calendar. Same shape as HOLIDAYS_BY_YEAR, drawn in
#: calendar.restricted_color so they read apart from the closed ones. One
#: name per date, so dates the calendar prints twice (14 Jan, 14 Apr) are
#: merged, and a few names are shortened to what a small widget can hold.
RESTRICTED_BY_YEAR = {
    2027: {
        (1, 1): "New Year's Day",
        (1, 14): "Makar Sankranti / Pongal / Guru Gobind Singh's Birthday",
        (2, 11): "Basant Panchami",
        (2, 19): "Shivaji Jayanti",
        (2, 20): "Guru Ravidas's Birthday",
        (3, 2): "Dayananda Saraswati's Birthday",
        (3, 5): "Jamat-Ul-Vida",
        (3, 6): "Maha Shivratri",
        (3, 22): "Holika Dahan / Dolyatra",
        (3, 28): "Easter Sunday",
        (4, 7): "Gudi Padava / Ugadi / 1st Navratra",
        (4, 14): "Vaisakhi / Vishu / Bahag Bihu",
        (5, 19): "Rabindranath Tagore's Birthday",
        (7, 5): "Rath Yatra",
        (8, 15): "Parsi New Year / Navroz",
        (8, 17): "Raksha Bandhan",
        (9, 4): "Ganesh Chaturthi",
        (9, 12): "Onam",
        (10, 6): "Dussehra (Saptami)",
        (10, 7): "Dussehra (Mahashtami)",
        (10, 8): "Dussehra (Mahanavami)",
        (10, 15): "Valmiki's Birthday",
        (10, 18): "Karwa Chauth",
        (10, 28): "Naraka Chaturdashi",
        (10, 30): "Govardhan Puja",
        (10, 31): "Bhai Duj",
        (11, 4): "Chhat Puja",
        (11, 24): "Guru Teg Bahadur's Martyrdom Day",
        (12, 12): "Hazrat Ali's Birthday",
        (12, 24): "Christmas Eve",
    },
}

#: The palette calendar.holiday_color picks from (web Settings page,
#: section "Calendar", "Holiday colour") -- a dropdown of named swatches
#: rather than a 3-number RGB field, so it reads as "pick a colour" rather
#: than "mix one". Keep this in lock-step with CHOICES["calendar.holiday_color"]
#: in src/picframe3/uischema.py -- that's what the Settings page offers, and
#: a name picked there that isn't a key here falls back to "dull_red" below.
HOLIDAY_PALETTE = {
    "dull_red": (168, 76, 70),
    "crimson": (196, 46, 58),
    "orange": (214, 115, 40),
    "amber": (209, 155, 40),
    "olive": (121, 128, 56),
    "forest_green": (63, 125, 88),
    "teal": (52, 128, 128),
    "sky_blue": (70, 130, 190),
    "indigo": (90, 86, 180),
    "violet": (140, 86, 180),
    "magenta": (186, 76, 150),
    "slate_grey": (120, 128, 138),
    "white": (255, 255, 255),
}


#: Breathing room (px) between the text/grid content and the translucent
#: panel's own edge, scaled with the widget's own size setting below.
_PANEL_PAD_FRAC = 0.45


def _trim_to_ink(img):
    """Crop an RGBA image to its own non-transparent pixels.

    A content image built from a font's ascent+descent (its full
    line-height metric box) is NOT the same as the box its actual glyphs
    occupy -- descent alone reserves room for the tallest descender in the
    font regardless of whether the text drawn has one, so a string of plain
    digits or capitals (a clock, "Out sensor OK", a day number) leaves a
    sizeable stripe of blank space at the bottom of that box that a top
    anchored draw never fills. Centring that box with equal padding on
    every side then visibly centres the *box*, not the text -- the glyphs
    end up sitting above centre, every time. Trimming to the real ink (and
    any shadow blur around it, which also has nonzero alpha and is meant to
    stay) removes that built-in asymmetry before panel padding is applied,
    so symmetric padding actually produces a centred result."""
    bbox = img.getbbox()
    return img.crop(bbox) if bbox else img

#: How much lighter/darker than the background highlight circle has to read,
#: on a 0-255 luminance scale, to pick black vs. white for the "today"
#: number -- lets the circle itself always be drawn in text_color while the
#: number on top of it stays legible against either a light or a dark pick.
def _contrast_text(rgb):
    r, g, b = rgb
    luminance = 0.299 * r + 0.587 * g + 0.114 * b
    return (0, 0, 0, 255) if luminance > 150 else (255, 255, 255, 255)


def _calendar_widget_image(today, font_path, size, grid_size, grid_row_gap,
                           square_padding, text_color, text_opacity, holiday_color, *,
                           divider_width=0, divider_color=(255, 255, 255), divider_opacity=0.5,
                           grid_align_h="center", grid_align_v="center",
                           today_fill_color=None, today_fill_opacity=0.92,
                           today_border_color=None, today_border_width=0,
                           today_border_opacity=0.9, holiday_align="L",
                           restricted_color=None, show_restricted=True):
    """Today's date/day-name, and a small month grid below it with today
    highlighted. One RGBA image, sized to its own content -- the caller
    places it, so this knows nothing about screen position or the
    translucent background panel (that's write_calendar's job, below).

    size and grid_size are independent: size is the "today" line's own
    point size, grid_size the day-numbers'/weekday-header's. grid_row_gap
    adds extra vertical space between every row of the grid -- between the
    weekday-header row and the first week, and between each week after
    that. text_color is an (r, g, b) tuple and text_opacity 0-1; both apply
    to the date line, the weekday headers and the day numbers alike.
    holiday_color is an (r, g, b) tuple too, already resolved from the
    calendar.holiday_color palette name by the caller.

    divider_width > 0 draws a horizontal rule, in divider_color at
    divider_opacity, across the gap between the "today" line and the month
    grid below it -- 0 (default) draws nothing there, as before this
    existed.

    grid_align_h/grid_align_v ("center"/"center" by default, matching the
    original always-centred placement exactly) say where each day number
    sits within its own cell: left/center/right across, top/center/bottom
    down.

    The "today" highlight square's fill and outline are independent of
    text_color/holiday_color -- today_fill_color defaults to text_color at
    today_fill_opacity 0.92 (235/255, the exact look this had before these
    existed), and today_border_width > 0 adds a stroked outline around the
    square alone in today_border_color/today_border_opacity. Its own
    day-number is still switched to black or white for contrast against
    whatever today_fill_color ends up being. square_padding shrinks the
    square by this many pixels on every side, so it reads as a mark inside
    its cell rather than a tile that fills it edge to edge.

    holiday_align ("L" by default, matching the original always-flush-left
    placement exactly) justifies the "D: Festival Name" lines below the
    grid -- L/C/R -- within the widget's own full width."""
    try:
        date_font = ImageFont.truetype(font_path, size)
        grid_font = ImageFont.truetype(font_path, grid_size)
    except OSError:
        fallback = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
        date_font = ImageFont.truetype(fallback, size)
        grid_font = ImageFont.truetype(fallback, grid_size)

    text_alpha = max(0, min(255, round(255 * text_opacity)))
    text_rgba = (*text_color, text_alpha)
    header_rgba = (*text_color, round(text_alpha * 0.75))   # weekday row, a touch dimmer
    holiday_rgba = (*holiday_color, text_alpha)
    holiday_header_rgba = (*holiday_color, round(text_alpha * 0.75))
    today_fill_color = today_fill_color if today_fill_color is not None else text_color
    today_fill_rgba = (*today_fill_color, max(0, min(255, round(255 * today_fill_opacity))))
    today_border_color = today_border_color if today_border_color is not None else (255, 255, 255)
    today_border_rgba = (*today_border_color, max(0, min(255, round(255 * today_border_opacity))))
    today_number_rgba = _contrast_text(today_fill_color)

    holidays = HOLIDAYS_BY_YEAR.get(today.year, {})
    # Optional holidays only count on a date that is not already a closed
    # one -- the closed name wins, and the date keeps the closed colour.
    restricted = {k: v for k, v in RESTRICTED_BY_YEAR.get(today.year, {}).items()
                  if show_restricted and k not in holidays}
    restricted_color = restricted_color if restricted_color is not None else (209, 155, 40)
    restricted_rgba = (*restricted_color, text_alpha)
    # (day, name, colour) for the month, in date order, closed and optional
    # interleaved -- the colour is what tells them apart.
    this_month_holidays = sorted(
        [(day, name, holiday_rgba) for (month, day), name in holidays.items()
         if month == today.month]
        + [(day, name, restricted_rgba) for (month, day), name in restricted.items()
           if month == today.month])

    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    date_line = today.strftime("%A, %-d %B")
    date_w = int(probe.textlength(date_line, font=date_font))
    date_ascent, date_descent = date_font.getmetrics()
    date_h = date_ascent + date_descent

    # One grid row's natural height: the font's own line height, with no
    # added padding -- grid_row_gap alone controls any extra breathing
    # room, so a setting of 0 really does pack the rows as tight as the
    # font allows, rather than leaving a fixed cushion around each row
    # regardless of what grid_row_gap says.
    cell_h = max(14, sum(grid_font.getmetrics()))
    grid_gap_y = round(size * 0.3)          # gap between the date line and the grid

    cal = calendar_module.Calendar(firstweekday=0)   # Monday first
    weeks = cal.monthdayscalendar(today.year, today.month)

    grid_w_natural = cell_h * 7
    # One "row pitch" (top of one row to the top of the next) covers the
    # weekday-header row and every week row alike -- grid_row_gap is the
    # extra space folded into each step, on top of the row's own cell_h.
    row_pitch = cell_h + grid_row_gap
    num_rows = len(weeks) + 1   # the header row, plus one per week
    grid_h = cell_h * num_rows + grid_row_gap * (num_rows - 1)

    # One entry per holiday this month, "D: Festival Name" -- reuses
    # grid_font, so it tracks the same size setting as the day numbers.
    # Two adjacent entries share one line, separated by " | ", whenever
    # they both fit within the panel's base width (the date line / grid's
    # own width, before any holiday text is considered) -- otherwise the
    # second one starts a fresh line of its own. An entry too long for a
    # line by itself (some optional holidays carry three names) wraps at
    # spaces to that same base width rather than stretching the panel.
    # Each line is a list of (text, colour) pieces, because one line can
    # hold a closed and an optional holiday, which are drawn in different
    # colours.
    base_width = max(date_w, grid_w_natural)
    separator = "   |   "

    def _text_w(text):
        return int(probe.textlength(text, font=grid_font))

    def _wrap_entry(text):
        rows, current = [], ""
        for word in text.split(" "):
            trial = f"{current} {word}" if current else word
            if current and _text_w(trial) > base_width:
                rows.append(current)
                current = word
            else:
                current = trial
        rows.append(current)
        return rows

    entries = [(f"{day}: {name}", colour) for day, name, colour in this_month_holidays]
    holiday_lines = []        # each: [(text, rgba), ...]
    i = 0
    while i < len(entries):
        text, colour = entries[i]
        if _text_w(text) > base_width:
            for row in _wrap_entry(text):
                holiday_lines.append([(row, colour)])
            i += 1
            continue
        if i + 1 < len(entries):
            nxt, nxt_colour = entries[i + 1]
            if _text_w(text + separator + nxt) <= base_width:
                holiday_lines.append([(text, colour), (separator, header_rgba),
                                      (nxt, nxt_colour)])
                i += 2
                continue
        holiday_lines.append([(text, colour)])
        i += 1
    holiday_line_h = sum(grid_font.getmetrics())
    holiday_gap_y = round(grid_size * 0.4) if holiday_lines else 0
    holiday_block_h = holiday_gap_y + holiday_line_h * len(holiday_lines)
    holiday_widths = [sum(_text_w(t) for t, _ in line) for line in holiday_lines]

    width = max(date_w, grid_w_natural, *holiday_widths) if holiday_widths \
        else max(date_w, grid_w_natural)
    height = date_h + grid_gap_y + grid_h + holiday_block_h

    # The grid's columns stretch to fill the panel's full width (whichever
    # of the date line / natural 7-column grid is wider), rather than
    # staying at their natural size and floating centred with empty space
    # down the sides -- cell_w can come out wider than cell_h when the date
    # line is the wider of the two, which is the common case. The day-
    # number font itself stays at grid_size regardless (set above), so
    # widening the columns doesn't change how big the numbers read.
    cell_w = width / 7.0

    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # If the date line itself is the narrower one (a short month name, a
    # small locale format), centre it over the full-width grid below it.
    date_x = (width - date_w) // 2

    draw.text((date_x, 0), date_line, font=date_font, fill=text_rgba)

    if divider_width > 0:
        divider_alpha = max(0, min(255, round(255 * divider_opacity)))
        divider_y = date_h + grid_gap_y / 2
        draw.line([(0, divider_y), (width, divider_y)],
                 fill=(*divider_color, divider_alpha), width=divider_width)

    grid_top = date_h + grid_gap_y
    for col, label in enumerate(_WEEKDAY_HEADERS):
        cx = col * cell_w + cell_w / 2
        lw = probe.textlength(label, font=grid_font)
        is_sunday = col == 6
        draw.text((cx - lw / 2, grid_top), label, font=grid_font,
                  fill=holiday_header_rgba if is_sunday else header_rgba)

    # The "today" highlight is a sharp-edged square (not stretched into a
    # rectangle even when columns are wider than tall), sized to the
    # smaller of the two and centred within its own column/row.
    # square_padding is per side, so it comes off twice.
    highlight_d = max(1, min(cell_w, cell_h) - 2 * square_padding)
    # Breathing room between a day number and its cell's own edge, when
    # grid_align_h/v pins it to a side rather than the centre.
    cell_pad = max(2, round(min(cell_w, cell_h) * 0.08))
    grid_align_h = (grid_align_h or "center").lower()
    grid_align_v = (grid_align_v or "center").lower()

    for row, week in enumerate(weeks):
        for col, day in enumerate(week):
            if day == 0:
                continue   # padding day from the previous/next month
            cy = grid_top + row_pitch * (row + 1)   # row 0 of the grid is the header
            cx = col * cell_w
            ccx, ccy = cx + cell_w / 2, cy + cell_h / 2   # column/row centre
            is_today = day == today.day
            is_sunday = col == 6
            is_holiday = (today.month, day) in holidays
            label = str(day)
            # The glyph's own ink box (left, top, right, bottom), relative
            # to wherever draw.text's anchor point lands -- NOT the nominal
            # advance width/font size, which (same reasoning as
            # _trim_to_ink above) reserves room a plain digit never uses
            # and used to leave "21" sitting low and left of its cell/
            # highlight square's true centre instead of in the middle of
            # it, regardless of what grid_align_h/v was set to.
            ink_l, ink_t, ink_r, ink_b = grid_font.getbbox(label)
            if grid_align_h == "left":
                tx = cx + cell_pad - ink_l
            elif grid_align_h == "right":
                tx = cx + cell_w - cell_pad - ink_r
            else:
                tx = ccx - (ink_l + ink_r) / 2
            if grid_align_v == "top":
                ty = cy + cell_pad - ink_t
            elif grid_align_v == "bottom":
                ty = cy + cell_h - cell_pad - ink_b
            else:
                ty = ccy - (ink_t + ink_b) / 2
            if is_today:
                # Centred on the number's OWN ink (tx/ty plus its bbox),
                # not the cell's centre -- otherwise grid_align_h/v moves
                # the day number but leaves the highlight square behind at
                # the cell's middle, so the two drift apart the moment
                # alignment is anything but centred.
                hcx = tx + (ink_l + ink_r) / 2
                hcy = ty + (ink_t + ink_b) / 2
                box = [hcx - highlight_d / 2, hcy - highlight_d / 2,
                      hcx + highlight_d / 2, hcy + highlight_d / 2]
                draw.rectangle(box, fill=today_fill_rgba)
                if today_border_width > 0:
                    draw.rectangle(box, outline=today_border_rgba, width=today_border_width)
            if is_today:
                day_rgba = today_number_rgba
            elif is_sunday or is_holiday:
                day_rgba = holiday_rgba
            elif (today.month, day) in restricted:
                day_rgba = restricted_rgba
            else:
                day_rgba = text_rgba
            draw.text((tx, ty), label, font=grid_font, fill=day_rgba)

    holiday_top = grid_top + grid_h + holiday_gap_y
    holiday_align = (holiday_align or "L").upper()
    for i, line in enumerate(holiday_lines):
        ly = holiday_top + i * holiday_line_h
        lw = holiday_widths[i]
        if holiday_align == "C":
            lx = (width - lw) / 2
        elif holiday_align == "R":
            lx = width - lw
        else:
            lx = 0
        for text, colour in line:
            draw.text((lx, ly), text, font=grid_font, fill=colour)
            lx += _text_w(text)

    return img


def _corner_radius(settings, default=-1):
    """`corner_radius` from a widget's settings, as the `radius` that
    _wrap_in_panel takes: pixels, or None (any negative value, or a bad one)
    for its automatic proportional rounding."""
    try:
        value = int(settings.get("corner_radius", default))
    except (TypeError, ValueError):
        return None
    return value if value >= 0 else None


def _wrap_in_panel(content, pad, bg_color, bg_opacity, *,
                    border_color=None, border_width=0, border_opacity=1.0,
                    min_width=0, justify="L", radius=None):
    """Common look shared by the calendar, clock, status and weather-
    overlay widgets: a rounded translucent panel sized to `content` plus
    `pad` on every side, with `content` composited on top. No panel at all
    (just `content` on its own transparent canvas) when bg_opacity is 0.

    `pad` is either a single number (same margin on every side) or an
    (x, y) pair -- horizontal margin, vertical margin -- for a widget like
    the clock whose text is wide but only one line tall, where an equal
    pixel margin on every side reads as barely-there sideways and
    disproportionate top/bottom.

    The corner radius always scales off the panel's own shorter side
    (gfx/overlays.py's _panel_wrap, the caption panel's counterpart to this
    function, uses the exact same formula, so every widget's corners read
    the same -- this used to scale off padding instead for every widget but
    the clock, which made the calendar/status/weather panels read noticeably
    squarer than the clock/caption ones at typical padding values, and
    flattened near to a plain rectangle whenever padding was set small/tight
    regardless of how big the panel actually was).

    `border_width` > 0 strokes the same rounded rectangle's outline, in
    `border_color` at `border_opacity`, on top of the fill (or on its own,
    over a transparent panel, when bg_opacity is 0 -- an outline-only
    look). The stroke is drawn inset by half its own width so it doesn't
    get clipped at the panel's edge.

    `min_width` (0 by default -- the panel hugs `content` exactly, as
    before this existed) stretches the panel to at least that many pixels
    wide, with `content` kept aligned inside per `justify` (L/C/R) rather
    than left-packed unconditionally -- this is what makes `justify` mean
    anything at all; at the default min_width=0 the panel is always
    exactly content-sized and justify has nothing to do.

    `radius` (None by default -- the automatic proportional radius above)
    overrides the corner radius in pixels; 0 gives a plain sharp rectangle."""
    pad_x, pad_y = pad if isinstance(pad, (tuple, list)) else (pad, pad)
    inner_w = max(content.width, max(0, min_width - pad_x * 2))
    panel_w = inner_w + pad_x * 2
    panel_h = content.height + pad_y * 2
    widget = Image.new("RGBA", (panel_w, panel_h), (0, 0, 0, 0))
    if bg_opacity > 0 or border_width > 0:
        panel_draw = ImageDraw.Draw(widget)
        if radius is None:
            radius = max(8, min(60, round(min(panel_w, panel_h) * 0.28)))
        radius = max(0, int(radius))
        if bg_opacity > 0:
            bg_alpha = round(255 * bg_opacity)
            panel_draw.rounded_rectangle(
                [0, 0, panel_w - 1, panel_h - 1], radius=radius,
                fill=(*bg_color, bg_alpha))
        if border_width > 0:
            inset = border_width / 2
            border_alpha = round(255 * border_opacity)
            panel_draw.rounded_rectangle(
                [inset, inset, panel_w - 1 - inset, panel_h - 1 - inset],
                radius=max(0, radius - round(inset)),
                outline=(*(border_color or (255, 255, 255)), border_alpha),
                width=border_width)
    justify = (justify or "L").upper()
    if justify == "C":
        cx = pad_x + (inner_w - content.width) // 2
    elif justify == "R":
        cx = pad_x + (inner_w - content.width)
    else:
        cx = pad_x
    widget.alpha_composite(content, (cx, pad_y))
    return widget


def _anchor_xy(position, offset_pct, widget_size):
    """Top-left (x, y) to composite a widget of widget_size so it sits
    inset from the named corner -- TL/TC/TR/BL/BC/BR, same scheme as
    viewer.clock_position -- by offset_pct percent of the screen."""
    x_pct, y_pct = offset_pct
    ox = int(SCREEN_W * float(x_pct) / 100)
    oy = int(SCREEN_H * float(y_pct) / 100)
    w, h = widget_size
    vert, horiz = position[0], position[1]
    y = oy if vert == "T" else SCREEN_H - oy - h
    if horiz == "L":
        x = ox
    elif horiz == "C":
        x = (SCREEN_W - w) // 2
    else:   # "R"
        x = SCREEN_W - ox - w
    return x, y


def write_calendar(canvas):
    """Composites the calendar widget onto `canvas` at its configured
    top-left inset, on top of its own translucent background panel, if
    calendar.enabled. Drawn independently of the weather line/dot grid --
    it shows even with no weather data."""
    settings = load_calendar_settings()
    if not settings["enabled"]:
        return
    if str(settings.get("style", "english")).lower() == "hindi":
        write_hindi_calendar(canvas)
        return

    size = int(settings["size"])
    grid_size = int(settings["grid_size"])
    grid_row_gap = int(settings["grid_row_gap"])
    square_padding = int(settings.get("square_padding", 1))
    text_color = tuple(int(v) for v in settings["text_color"])
    text_opacity = max(0.0, min(1.0, float(settings["text_opacity"])))
    bg_color = tuple(int(v) for v in settings["background_color"])
    bg_opacity = max(0.0, min(1.0, float(settings["background_opacity"])))
    holiday_color = HOLIDAY_PALETTE.get(settings["holiday_color"], HOLIDAY_PALETTE["dull_red"])
    font_path = _resolve_font(settings.get("font_family", ""))
    border_color = tuple(int(v) for v in settings.get("border_color", [255, 255, 255]))
    border_width = int(settings.get("border_width", 0))
    border_opacity = max(0.0, min(1.0, float(settings.get("border_opacity", 0.9))))
    divider_width = int(settings.get("divider_width", 0))
    divider_color = tuple(int(v) for v in settings.get("divider_color", [255, 255, 255]))
    divider_opacity = max(0.0, min(1.0, float(settings.get("divider_opacity", 0.5))))
    grid_align_h = settings.get("grid_align_h", "center")
    grid_align_v = settings.get("grid_align_v", "center")
    today_fill_color = tuple(int(v) for v in settings.get("today_fill_color", [255, 255, 255]))
    today_fill_opacity = max(0.0, min(1.0, float(settings.get("today_fill_opacity", 0.92))))
    today_border_color = tuple(int(v) for v in settings.get("today_border_color", [255, 255, 255]))
    today_border_width = int(settings.get("today_border_width", 0))
    today_border_opacity = max(0.0, min(1.0, float(settings.get("today_border_opacity", 0.9))))
    holiday_align = settings.get("holiday_align", "L")
    restricted_color = HOLIDAY_PALETTE.get(settings.get("restricted_color", "amber"),
                                           HOLIDAY_PALETTE["amber"])
    show_restricted = bool(settings.get("show_restricted", True))

    content = _calendar_widget_image(
        datetime.date.today(), font_path, size, grid_size, grid_row_gap, square_padding,
        text_color, text_opacity, holiday_color,
        divider_width=divider_width, divider_color=divider_color, divider_opacity=divider_opacity,
        grid_align_h=grid_align_h, grid_align_v=grid_align_v,
        today_fill_color=today_fill_color, today_fill_opacity=today_fill_opacity,
        today_border_color=today_border_color, today_border_width=today_border_width,
        today_border_opacity=today_border_opacity, holiday_align=holiday_align,
        restricted_color=restricted_color, show_restricted=show_restricted)

    pad = max(6, round(size * _PANEL_PAD_FRAC))
    widget = _wrap_in_panel(content, pad, bg_color, bg_opacity,
                            border_color=border_color, border_width=border_width,
                            border_opacity=border_opacity,
                            radius=_corner_radius(settings))

    x_pct, y_pct = settings["offset_pct"]
    x = int(SCREEN_W * float(x_pct) / 100)
    y = int(SCREEN_H * float(y_pct) / 100)
    canvas.alpha_composite(widget, (x, y))



#: Used only if config.yaml has no "hindi_calendar" section yet.
DEFAULT_HINDI_CALENDAR_SETTINGS = {
    "offset_pct": [3.0, 3.0],
    "cell_width": 100,
    "text_color": [255, 255, 255],
    "text_opacity": 0.92,
    "background_color": [0, 0, 0],
    "background_opacity": 0.45,
    "holiday_color": "dull_red",
    "show_restricted": True,
    "restricted_color": "amber",
    "show_tithi": True,
    "show_list": True,
    "font_family": "",
    "border_color": [255, 255, 255],
    "border_width": 0,
    "border_opacity": 0.9,
    "today_fill_color": [255, 255, 255],
    "today_fill_opacity": 0.92,
    "corner_radius": -1,
}


def load_hindi_calendar_settings():
    """hindi_calendar.* from config.yaml, read fresh every call (web Settings
    page, section "Hindi calendar")."""
    settings = dict(DEFAULT_HINDI_CALENDAR_SETTINGS)
    try:
        with open(_cfg_path, encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
    except OSError:
        return settings
    settings.update(cfg.get("hindi_calendar") or {})
    return settings


#: Fonts that can draw Devanagari, best first. The Pi install pulls in
#: fonts-lohit-deva (small); fonts-noto-core / Mukta win when present.
_DEVANAGARI_FONT_GLOBS = [
    "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansDevanagari*.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansDevanagari*.ttf",
    "/usr/share/fonts/truetype/mukta/Mukta-Regular.ttf",
    "/usr/share/fonts/truetype/lohit-devanagari/Lohit-Devanagari.ttf",
    "/usr/share/fonts/truetype/**/*Devanagari*.ttf",
    "/usr/share/fonts/**/*Devanagari*.[to]tf",
    "/usr/share/fonts/**/Mukta-Regular.ttf",
]
_warned_hindi = set()


def _warn_hindi_once(key, message):
    if key not in _warned_hindi:
        _warned_hindi.add(key)
        print(f"[hindi calendar] {message}", flush=True)


def _resolve_devanagari_font(override=""):
    """Path of a font file with Devanagari glyphs, or None."""
    import glob
    if override and os.path.isfile(os.path.expanduser(override)):
        return os.path.expanduser(override)
    for pattern in _DEVANAGARI_FONT_GLOBS:
        hits = sorted(glob.glob(pattern, recursive=True))
        if hits:
            return hits[0]
    return None


def _deva_font(path, px):
    """A Devanagari-capable font at `px`. Conjuncts and vowel signs only come
    out right with Pillow's RAQM layout (libraqm); without it text is drawn
    unshaped and a warning is logged once."""
    px = max(6, int(px))
    if pil_features.check("raqm"):
        return ImageFont.truetype(path, px, layout_engine=ImageFont.Layout.RAQM)
    _warn_hindi_once("raqm", "Pillow has no libraqm, so Devanagari conjuncts "
                              "will not shape correctly (apt install libraqm0 libfribidi0)")
    return ImageFont.truetype(path, px)


_PANCHANG_MONTH_CACHE = {}


def _panchang_month(year, month):
    """{day: panchang.Day} for every day of the month, cached."""
    key = (year, month)
    hit = _PANCHANG_MONTH_CACHE.get(key)
    if hit is None:
        if len(_PANCHANG_MONTH_CACHE) > 6:
            _PANCHANG_MONTH_CACHE.clear()
        last = calendar_module.monthrange(year, month)[1]
        hit = {d: panchang.panchang(datetime.date(year, month, d))
               for d in range(1, last + 1)}
        _PANCHANG_MONTH_CACHE[key] = hit
    return hit


def _fit_ellipsis(draw, text, font, max_w):
    if draw.textlength(text, font=font) <= max_w:
        return text
    while text and draw.textlength(text + "…", font=font) > max_w:
        text = text[:-1]
    return text + "…" if text else ""


def _hindi_calendar_image(today, font_path, cell_w, text_rgba, holiday_rgba,
                           restricted_rgba, *, show_restricted=True, show_tithi=True,
                           show_list=True, today_fill_rgba=(255, 255, 255, 235)):
    """Whole-month wall calendar page for `today`'s month, in Hindi:
    Devanagari numerals, Sunday-first, a tithi under each date, festivals in
    Hindi, Vikram Samvat and lunar months in the title. Transparent RGBA."""
    year, month = today.year, today.month
    days = _panchang_month(year, month)
    holidays = HOLIDAYS_BY_YEAR.get(year, {})
    restricted = {k: v for k, v in RESTRICTED_BY_YEAR.get(year, {}).items()
                  if k not in holidays} if show_restricted else {}

    cell_h = round(cell_w * 1.18)
    num_f = _deva_font(font_path, cell_w * 0.36)
    tithi_f = _deva_font(font_path, cell_w * 0.135)
    fest_f = _deva_font(font_path, cell_w * 0.12)
    head_f = _deva_font(font_path, cell_w * 0.14)
    title_f = _deva_font(font_path, cell_w * 0.42)
    sub_f = _deva_font(font_path, cell_w * 0.17)
    list_f = _deva_font(font_path, cell_w * 0.15)

    first_wd = (datetime.date(year, month, 1).weekday() + 1) % 7   # Sunday = 0
    rows = (first_wd + len(days) + 6) // 7
    grid_w = cell_w * 7
    gap = round(cell_w * 0.1)

    # Title: "जनवरी २०२७" + samvat and the lunar months the page spans.
    first, last = days[1], days[len(days)]
    spans = []
    for d in days.values():
        label = (("अधिक " if d.adhika else "") + panchang.MONTHS[d.month])
        if label not in spans:
            spans.append(label)
    samvats = sorted({d.samvat for d in days.values()})
    sub = ("विक्रम संवत् " + " / ".join(panchang.devanagari_digits(v) for v in samvats)
           + "  ·  " + " – ".join(spans))
    title = f"{panchang.GREGORIAN_MONTHS_HI[month - 1]} {panchang.devanagari_digits(year)}"

    # Festival list under the grid (closed + optional), Hindi, in date order.
    entries = []
    for d in range(1, len(days) + 1):
        if (month, d) in holidays:
            entries.append((d, panchang.festival_hi(holidays[(month, d)]), holiday_rgba))
        elif (month, d) in restricted:
            entries.append((d, panchang.festival_hi(restricted[(month, d)]), restricted_rgba))

    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    title_h = round(cell_w * 0.55)
    sub_h = round(cell_w * 0.24)
    head_h = round(cell_w * 0.26)
    list_line = round(cell_w * 0.21)
    per_col = (len(entries) + 1) // 2
    list_h = (gap + per_col * list_line) if (show_list and entries) else 0
    total_h = title_h + sub_h + head_h + rows * cell_h + list_h
    img = Image.new("RGBA", (grid_w, total_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    draw.text((0, 0), title, font=title_f, fill=text_rgba)
    draw.text((0, title_h), _fit_ellipsis(probe, sub, sub_f, grid_w), font=sub_f,
              fill=(*text_rgba[:3], round(text_rgba[3] * 0.75)))

    y0 = title_h + sub_h
    for i, name in enumerate(panchang.WEEKDAYS_HI_SUN_FIRST):
        colour = holiday_rgba if i == 0 else (*text_rgba[:3], round(text_rgba[3] * 0.8))
        tw = draw.textlength(name, font=head_f)
        draw.text((i * cell_w + (cell_w - tw) / 2, y0), name, font=head_f, fill=colour)
    y0 += head_h

    dim = (*text_rgba[:3], round(text_rgba[3] * 0.72))
    prev = panchang.panchang(datetime.date(year, month, 1) - datetime.timedelta(days=1))
    for dnum, info in days.items():
        pos = first_wd + dnum - 1
        col, row = pos % 7, pos // 7
        x, y = col * cell_w, y0 + row * cell_h
        is_today = (dnum == today.day)
        closed = (month, dnum) in holidays
        optional = (month, dnum) in restricted
        sunday = (col == 0)
        if is_today:
            draw.rounded_rectangle([x + 2, y + 2, x + cell_w - 3, y + cell_h - 3],
                                   radius=round(cell_w * 0.12), fill=today_fill_rgba)
        if is_today:
            ink = _contrast_text(today_fill_rgba[:3])
            sub_ink = ink
        elif closed or sunday:
            ink = sub_ink = holiday_rgba
        elif optional:
            ink = sub_ink = restricted_rgba
        else:
            ink, sub_ink = text_rgba, dim

        num = panchang.devanagari_digits(dnum)
        draw.text((x + cell_w * 0.08, y + cell_w * 0.02), num, font=num_f, fill=ink)

        # Moon marker top-right: full = open ring, new = solid disc.
        r = cell_w * 0.07
        cx, cy = x + cell_w - cell_w * 0.14, y + cell_w * 0.13
        if info.tithi == 15:
            draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=sub_ink, width=max(1, round(cell_w * 0.025)))
        elif info.tithi == 30:
            draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=sub_ink)

        ty = y + cell_w * 0.46
        if show_tithi:
            text = info.tithi_text
            if info.tithi not in (15, 30):
                text = ("शु॰ " if info.paksha == panchang.SHUKLA else "कृ॰ ") + text
            draw.text((x + cell_w * 0.08, ty), _fit_ellipsis(probe, text, tithi_f, cell_w * 0.88),
                      font=tithi_f, fill=sub_ink)
            ty += cell_w * 0.17
        # The day a (purnimanta) lunar month begins: say which.
        label = None
        if closed:
            label = panchang.festival_hi(holidays[(month, dnum)])
        elif optional:
            label = panchang.festival_hi(restricted[(month, dnum)])
        elif info.sankranti is not None:
            label = panchang.RASHI_HI[info.sankranti] + " संक्रांति"
        elif prev is None or (prev.month, prev.adhika) != (info.month, info.adhika):
            label = ("अधिक " if info.adhika else "") + panchang.MONTHS[info.month]
        if label:
            draw.text((x + cell_w * 0.08, ty),
                      _fit_ellipsis(probe, label, fest_f, cell_w * 0.9),
                      font=fest_f, fill=ink if (closed or optional) else dim)
        prev = info

    if show_list and entries:
        ly = y0 + rows * cell_h + gap
        col_w = grid_w // 2
        for n, (d, name, rgba) in enumerate(entries):
            cx_ = (n // per_col) * col_w
            cy_ = ly + (n % per_col) * list_line
            line = f"{panchang.devanagari_digits(d)}  {name}"
            draw.text((cx_, cy_), _fit_ellipsis(probe, line, list_f, col_w - gap),
                      font=list_f, fill=rgba)
    return img


def write_hindi_calendar(canvas):
    """The Hindi (panchang) calendar page, composited where the English
    calendar widget would sit. Chosen with calendar.style: hindi."""
    if panchang is None:
        _warn_hindi_once("module", "panchang.py is missing next to dht_mqtt.py; "
                                   "Hindi calendar skipped")
        return
    settings = load_hindi_calendar_settings()
    font_path = _resolve_devanagari_font(settings.get("font_family", ""))
    if font_path is None:
        _warn_hindi_once("font", "no Devanagari font found (apt install fonts-lohit-deva "
                                 "or fonts-noto-core); Hindi calendar skipped")
        return

    def _opacity(key, default):
        return max(0.0, min(1.0, float(settings.get(key, default))))

    text_rgb = tuple(int(v) for v in settings["text_color"])
    text_rgba = (*text_rgb, round(255 * _opacity("text_opacity", 0.92)))
    holiday_rgb = HOLIDAY_PALETTE.get(settings.get("holiday_color", "dull_red"),
                                      HOLIDAY_PALETTE["dull_red"])
    restricted_rgb = HOLIDAY_PALETTE.get(settings.get("restricted_color", "amber"),
                                         HOLIDAY_PALETTE["amber"])
    today_rgb = tuple(int(v) for v in settings.get("today_fill_color", [255, 255, 255]))
    cell_w = max(40, min(400, int(settings.get("cell_width", 100))))

    content = _hindi_calendar_image(
        datetime.date.today(), font_path, cell_w, text_rgba,
        (*holiday_rgb, 255), (*restricted_rgb, 255),
        show_restricted=bool(settings.get("show_restricted", True)),
        show_tithi=bool(settings.get("show_tithi", True)),
        show_list=bool(settings.get("show_list", True)),
        today_fill_rgba=(*today_rgb, round(255 * _opacity("today_fill_opacity", 0.92))))

    pad = max(8, round(cell_w * 0.14))
    widget = _wrap_in_panel(
        content, pad, tuple(int(v) for v in settings["background_color"]),
        _opacity("background_opacity", 0.45),
        border_color=tuple(int(v) for v in settings.get("border_color", [255, 255, 255])),
        border_width=int(settings.get("border_width", 0)),
        border_opacity=_opacity("border_opacity", 0.9),
        radius=_corner_radius(settings))
    x_pct, y_pct = settings["offset_pct"]
    canvas.alpha_composite(widget, (int(SCREEN_W * float(x_pct) / 100),
                                    int(SCREEN_H * float(y_pct) / 100)))


#: Used only if config.yaml has no "clock" section yet.
DEFAULT_CLOCK_SETTINGS = {
    "enabled": False,
    "position": "TR",
    "offset_pct": [3.0, 3.0],
    "size": 64,
    "format_24h": True,
    "text_color": [255, 255, 255],
    "text_opacity": 0.9,
    "background_color": [0, 0, 0],
    "background_opacity": 0.35,
    "panel_padding_x": 40,
    "panel_padding_y": 16,
    "font_family": "",
    "border_color": [255, 255, 255],
    "border_width": 0,
    "border_opacity": 0.9,
    "align": "L",
    "min_width_pct": 0.0,
    "corner_radius": -1,
}


def load_clock_settings():
    """clock.* from config.yaml, read fresh every call so a change made on
    the web Settings page (section "Clock") reaches this already-running
    process without a restart."""
    settings = dict(DEFAULT_CLOCK_SETTINGS)
    try:
        with open(_cfg_path, encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
    except OSError:
        return settings
    settings.update(cfg.get("clock") or {})
    return settings


def write_clock(canvas):
    """Composites a custom-drawn clock onto `canvas`, on its own
    translucent panel, if clock.enabled. This exists because PicFrame3's
    own built-in clock (viewer.show_clock) is drawn by the core app, not
    this overlay, so it can't get a panel -- this is a from-scratch
    replacement for it, not something layered on top of it. Turn off
    viewer.show_clock if you enable this, so you don't get two clocks."""
    settings = load_clock_settings()
    if not settings["enabled"]:
        return

    size = int(settings["size"])
    text_color = tuple(int(v) for v in settings["text_color"])
    text_opacity = max(0.0, min(1.0, float(settings["text_opacity"])))
    bg_color = tuple(int(v) for v in settings["background_color"])
    bg_opacity = max(0.0, min(1.0, float(settings["background_opacity"])))
    font_path = _resolve_font(settings.get("font_family", ""))
    border_color = tuple(int(v) for v in settings.get("border_color", [255, 255, 255]))
    border_width = int(settings.get("border_width", 0))
    border_opacity = max(0.0, min(1.0, float(settings.get("border_opacity", 0.9))))
    align = settings.get("align", "L")
    min_width_pct = max(0.0, float(settings.get("min_width_pct", 0.0)))

    try:
        clock_font = ImageFont.truetype(font_path, size)
    except OSError:
        clock_font = ImageFont.truetype(
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", size)

    now = datetime.datetime.now()
    time_fmt = "%H:%M" if settings["format_24h"] else "%-I:%M %p"
    time_text = now.strftime(time_fmt)

    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    text_w = int(probe.textlength(time_text, font=clock_font))
    ascent, descent = clock_font.getmetrics()
    text_h = ascent + descent

    text_alpha = max(0, min(255, round(255 * text_opacity)))
    content = Image.new("RGBA", (text_w, text_h), (0, 0, 0, 0))
    ImageDraw.Draw(content).text((0, 0), time_text, font=clock_font,
                                  fill=(*text_color, text_alpha))
    # text_h above is ascent+descent -- the font's full line-height
    # allowance, not how tall "14:07" actually draws. Trimming to the real
    # ink before panel padding is applied is what makes the time actually
    # sit in the middle of its panel instead of visibly above centre.
    content = _trim_to_ink(content)

    pad_x = max(0, int(settings.get("panel_padding_x", 40)))
    pad_y = max(0, int(settings.get("panel_padding_y", 16)))
    min_width = round(SCREEN_W * min_width_pct / 100) if min_width_pct > 0 else 0
    widget = _wrap_in_panel(content, (pad_x, pad_y), bg_color, bg_opacity,
                            border_color=border_color, border_width=border_width,
                            border_opacity=border_opacity, min_width=min_width, justify=align,
                            radius=_corner_radius(settings))

    x, y = _anchor_xy(settings["position"], settings["offset_pct"],
                      (widget.width, widget.height))
    canvas.alpha_composite(widget, (x, y))


#: Used only if config.yaml has no "status" section yet.
DEFAULT_STATUS_SETTINGS = {
    "enabled": True,
    "position": "TR",
    "offset_pct": [3.0, 3.0],
    "size": 26,
    "text_color": [255, 255, 255],
    "text_opacity": 0.9,
    "background_color": [0, 0, 0],
    "background_opacity": 0.35,
    "font_family": "",
    "border_color": [255, 255, 255],
    "border_width": 0,
    "border_opacity": 0.9,
    "align": "L",
    "min_width_pct": 0.0,
    "corner_radius": 0,
}


def load_status_settings():
    """status.* from config.yaml, read fresh every call so a change made on
    the web Settings page (section "Status strip") reaches this already-
    running process without a restart."""
    settings = dict(DEFAULT_STATUS_SETTINGS)
    try:
        with open(_cfg_path, encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
    except OSError:
        return settings
    settings.update(cfg.get("status") or {})
    return settings


def _wifi_icon(size, linked, rgba):
    """A small hand-drawn Wi-Fi glyph -- three nested arcs and a dot when
    linked, one dim arc crossed out when not. Drawn with PIL primitives
    rather than an emoji character, since the Pi's own fonts have no emoji
    glyphs and would just show a missing-character box.

    The glyph fills its `size` x `size` box from the very top (the outer arc)
    to the very bottom (the dot), because the caller makes `size` the height
    of a capital letter and the two must match exactly. Drawn four times over
    and scaled down so the arcs stay smooth."""
    scale = 4
    big = size * scale
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    dot_r = max(scale + 1, round(big * 0.09))
    width = max(scale, round(big * 0.11))
    cx = big / 2
    cy = big - 1 - dot_r                  # dot centre: its bottom touches the box
    outer = cy                            # outer edge of the top arc touches y = 0
    start, end = 232, 308                 # +-38 degrees: keeps the glyph inside the box
    radii = (outer, outer * 0.66, outer * 0.33) if linked else (outer,)
    for rad in radii:
        d.arc([cx - rad, cy - rad, cx + rad, cy + rad], start=start, end=end,
              fill=rgba, width=width)
    d.ellipse([cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r], fill=rgba)
    if not linked:
        d.line([(big * 0.08, big * 0.10), (big * 0.92, big * 0.90)],
               fill=rgba, width=width)
    return img.resize((size, size), Image.LANCZOS)


def _signal_bars_icon(size, percent, rgba):
    """The Pi's own Wi-Fi link as a vertical battery-style bar: an outlined,
    upright cell, shaded from the bottom up to `percent` (0-100). Same name as before so the caller is unchanged; a separate
    glyph from _wifi_icon() above, which actually means "is the outdoor
    Pico W sensor's data fresh", not the Pi's own radio.

    Drawn four times over and scaled down, so the rounded corners and the
    thin outline stay smooth at the small size a status line needs."""
    scale = 4
    big = size * scale
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pct = max(0.0, min(100.0, float(percent or 0)))

    body_w = round(big * 0.46)
    x0 = (big - body_w) // 2
    x1 = x0 + body_w
    top = 0
    bottom = big - 1
    line = max(scale, round(big * 0.07))
    radius = round(body_w * 0.22)

    # The outline.
    d.rounded_rectangle([x0, top, x1, bottom], radius=radius,
                        outline=rgba, width=line)

    # The shading: inside the outline, from the bottom up to `percent`.
    gap = max(scale, round(big * 0.04))
    in_x0, in_x1 = x0 + line + gap, x1 - line - gap
    in_top, in_bottom = top + line + gap, bottom - line - gap
    if pct > 0 and in_bottom > in_top and in_x1 > in_x0:
        fill_h = max(round((in_bottom - in_top) * pct / 100.0), scale)
        d.rounded_rectangle([in_x0, in_bottom - fill_h, in_x1, in_bottom],
                            radius=max(1, radius // 2), fill=rgba)
    return img.resize((size, size), Image.LANCZOS)


def _tm_status_text(tm):
    """The Time Machine line's text, from the last report relayed over MQTT
    by mac_timemachine_status.py. `tm` is the module-level tm_backup dict."""
    status, age_h, percent = tm["status"], tm["age_h"], tm["percent"]
    gb_done, gb_total = tm["gb_done"], tm["gb_total"]
    if status == "running":
        if percent is None:
            return "TM: backup running"
        if gb_done is not None and gb_total is not None:
            return f"TM: {percent:.0f}% ({gb_done:.1f}/{gb_total:.1f} GB)"
        return f"TM: {percent:.0f}%"
    if status == "error":
        return "TM: backup error"
    if age_h is None:
        return f"TM: {status}"
    age_text = f"{round(age_h)}h ago" if age_h >= 1 else f"{max(1, round(age_h * 60))}m ago"
    prefix = "stale, last " if status == "stale" else "last "
    return f"TM: {prefix}{age_text}"


def write_status(canvas):
    """Composites the status strip onto `canvas`, on its own translucent
    panel, if status.enabled. Rows, in order: whether the outdoor Pico W is
    still being heard from (same freshness check, OUTDOOR_MAX_AGE, the main
    loop already uses to decide whether to fall back to OpenWeather, so this
    always agrees with what's actually driving the outdoor reading); the
    Pi's own Wi-Fi SSID and signal strength, relayed from picframe3's own
    MQTT state topic (see STATE_TOPIC / on_message below), shown only once
    something has actually been heard from it and hidden again if that goes
    quiet for WIFI_MAX_AGE; and the Time Machine backup state relayed from
    the Mac, same "hide if stale/never heard from" treatment. A frame with
    neither Wi-Fi reporting nor a Mac script configured still shows just the
    one "Out sensor" line, unchanged."""
    settings = load_status_settings()
    if not settings["enabled"]:
        return

    size = int(settings["size"])
    text_color = tuple(int(v) for v in settings["text_color"])
    text_opacity = max(0.0, min(1.0, float(settings["text_opacity"])))
    bg_color = tuple(int(v) for v in settings["background_color"])
    bg_opacity = max(0.0, min(1.0, float(settings["background_opacity"])))
    font_path = _resolve_font(settings.get("font_family", ""))
    border_color = tuple(int(v) for v in settings.get("border_color", [255, 255, 255]))
    border_width = int(settings.get("border_width", 0))
    border_opacity = max(0.0, min(1.0, float(settings.get("border_opacity", 0.9))))
    align = settings.get("align", "L")
    min_width_pct = max(0.0, float(settings.get("min_width_pct", 0.0)))

    try:
        status_font = ImageFont.truetype(font_path, size)
    except OSError:
        status_font = ImageFont.truetype(
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", size)

    linked = (outdoor["temp"] is not None
             and time.monotonic() - outdoor["time"] <= OUTDOOR_MAX_AGE)

    show_wifi = (wifi["ssid"] is not None
                and time.monotonic() - wifi["time"] <= WIFI_MAX_AGE)
    wifi_percent = wifi["signal_percent"] if show_wifi else None

    show_tm = (tm_backup["status"] is not None
              and time.monotonic() - tm_backup["time"] <= TM_REPORT_MAX_AGE)

    # Each row as (icon_kind, text); icon_kind picks which helper draws that
    # row's glyph once the real icon size (line_h) is known below. Keeping
    # this a plain list, rather than the previous hardcoded line1/line2, is
    # what lets a third row (or a frame with no Mac script, or no Wi-Fi
    # report yet) fit without special-casing every combination.
    text_alpha = max(0, min(255, round(255 * text_opacity)))
    icon_rgba = (*text_color, text_alpha)
    rows = [("linked", f"Out sensor {'OK' if linked else 'down'}")]
    if show_wifi:
        wifi_text = wifi["ssid"]
        if wifi_percent is not None:
            wifi_text += f"  {round(wifi_percent)}%"
        rows.append(("signal", wifi_text))
    if show_tm:
        rows.append((None, _tm_status_text(tm_backup)))

    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    ascent, descent = status_font.getmetrics()
    line_h = ascent + descent
    # The glyphs are exactly as tall as a capital letter of this font and sit
    # on its baseline: getbbox("H") is measured from the same top-left origin
    # the text is drawn at, so its top and bottom are the cap line and baseline.
    _, cap_top, _, cap_bottom = status_font.getbbox("H")
    icon_size = max(4, cap_bottom - cap_top)
    icon_gap = max(4, round(size * 0.3))
    row_gap = max(2, round(size * 0.3))
    text_x = icon_size + icon_gap

    content_w = 0
    for _, text in rows:
        text_w = int(probe.textlength(text, font=status_font))
        content_w = max(content_w, text_x + text_w)
    content_h = line_h * len(rows) + row_gap * (len(rows) - 1)

    content = Image.new("RGBA", (content_w, content_h), (0, 0, 0, 0))
    cdraw = ImageDraw.Draw(content)
    for i, (icon_kind, text) in enumerate(rows):
        y = i * (line_h + row_gap)
        if icon_kind == "linked":
            content.alpha_composite(_wifi_icon(icon_size, linked, icon_rgba),
                                    (0, y + cap_top))
        elif icon_kind == "signal":
            content.alpha_composite(
                _signal_bars_icon(icon_size, wifi_percent, icon_rgba), (0, y + cap_top))
        cdraw.text((text_x, y), text, font=status_font, fill=(*text_color, text_alpha))

    # Same reasoning as write_clock's _trim_to_ink call: line_h above is
    # ascent+descent, not the rows' real visible height, so the strip was
    # sitting above centre in its panel until this crops it to what's
    # actually drawn (icons included).
    content = _trim_to_ink(content)

    pad = max(6, round(size * _PANEL_PAD_FRAC))
    min_width = round(SCREEN_W * min_width_pct / 100) if min_width_pct > 0 else 0
    widget = _wrap_in_panel(content, pad, bg_color, bg_opacity,
                            border_color=border_color, border_width=border_width,
                            border_opacity=border_opacity, min_width=min_width, justify=align,
                            radius=_corner_radius(settings, 0))

    x, y = _anchor_xy(settings["position"], settings["offset_pct"],
                      (widget.width, widget.height))
    canvas.alpha_composite(widget, (x, y))


DEFAULT_NOWPLAYING_SETTINGS = {
    "enabled": True,
    "position": "BL",
    "offset_pct": [3.0, 3.0],
    "size": 30,
    "art_size": 160,
    "show_art": True,
    "show_paused": True,
    "max_width_pct": 30.0,
    "text_color": [255, 255, 255],
    "text_opacity": 0.95,
    "background_color": [0, 0, 0],
    "background_opacity": 0.45,
    "font_family": "",
    "border_color": [255, 255, 255],
    "border_width": 0,
    "border_opacity": 0.9,
    "corner_radius": -1,
}

# What the publisher last told us (filled in by on_message, read by write_nowplaying).
nowplaying = {"state": None, "title": "", "artist": "", "album": "", "player": "",
              "time": 0.0, "cover": None}
np_dirty = threading.Event()   # set when the track/cover changes, so the main loop redraws at once


def load_nowplaying_settings():
    """nowplaying.* from config.yaml, read fresh every call so a change made on
    the web Settings page (section "Now playing") reaches this running process
    without a restart."""
    settings = dict(DEFAULT_NOWPLAYING_SETTINGS)
    try:
        with open(_cfg_path, encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
    except OSError:
        return settings
    settings.update(cfg.get("nowplaying") or {})
    return settings


DEFAULT_FACETILE_SETTINGS = {
    "enabled": False,
    "face": "dark",
    "position": "BR",
    "offset_pct": [3.0, 3.0],
    "size": 420,
    "format_24h": False,
    "custom_colors": False,
    "text_color": [232, 234, 237],
    "accent_color": [255, 149, 0],
    "background_color": [0, 0, 0],
    "background_opacity": 1.0,
    "brightness": 100,
    "update_seconds": 1,
    "corner_radius_pct": 6.0,
    "font_family": "",
    "border_color": [255, 255, 255],
    "border_width": 0,
    "border_opacity": 0.9,
    "analog_thickness": 100,
    "analog_markings": "full",
    "analog_numerals": True,
    "banner_text": "Welcome Home",
    "banner_font": "auto",
    "banner_size": 100,
    "banner_color": [214, 170, 72],
}


def load_facetile_settings():
    """facetile.* from config.yaml, read fresh each call (live from the web page)."""
    settings = dict(DEFAULT_FACETILE_SETTINGS)
    try:
        with open(_cfg_path, encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
    except OSError:
        return settings
    settings.update(cfg.get("facetile") or {})
    return settings


def facetile_image(settings, now):
    """The finished RGBA tile for `settings` at time `now`: the face drawn at the configured
    width, rounded corners, see-through as asked, with the optional outline. Pure (no globals
    but the renderer), so it can be previewed without the frame."""
    w = max(120, int(settings["size"]))
    h = int(round(w * faces.aspect(settings["face"])))
    opts = {
        "clock_24h": bool(settings["format_24h"]),
        "brightness": int(settings["brightness"]),
        "analog_thickness": int(settings["analog_thickness"]),
        "analog_markings": settings["analog_markings"],
        "analog_numerals": bool(settings["analog_numerals"]),
        "banner_text": settings["banner_text"], "banner_font": settings["banner_font"],
        "banner_size": int(settings["banner_size"]),
        "banner_color": [int(v) for v in settings["banner_color"]],
        "playing": nowplaying["state"] == "playing",
    }
    if settings["custom_colors"]:
        bg = [int(v) for v in settings["background_color"]]
        opts.update(style="flat", bg=bg, bg2=bg,
                    fg=[int(v) for v in settings["text_color"]],
                    accent=[int(v) for v in settings["accent_color"]])
    if settings["font_family"]:
        opts["font_path"] = _resolve_font(settings["font_family"])
    tile = faces.render_face(settings["face"], w, h, now, opts).convert("RGBA")

    radius = max(0, int(h * float(settings["corner_radius_pct"]) / 100))
    ss = 4   # supersample the corner mask so its edge is smooth
    mask = Image.new("L", (w * ss, h * ss), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w * ss - 1, h * ss - 1], radius=radius * ss, fill=255)
    mask = mask.resize((w, h), Image.LANCZOS)
    opacity = max(0.0, min(1.0, float(settings["background_opacity"])))
    tile.putalpha(mask.point(lambda a: int(a * opacity)))

    bw = int(settings["border_width"])
    if bw > 0:
        bc = tuple(int(v) for v in settings["border_color"])
        ba = max(0.0, min(1.0, float(settings["border_opacity"])))
        ring = Image.new("L", (w * ss, h * ss), 0)
        rd = ImageDraw.Draw(ring)
        rd.rounded_rectangle([0, 0, w * ss - 1, h * ss - 1], radius=radius * ss, fill=255)
        rd.rounded_rectangle([bw * ss, bw * ss, w * ss - 1 - bw * ss, h * ss - 1 - bw * ss],
                             radius=max(0, radius - bw) * ss, fill=0)
        ring = ring.resize((w, h), Image.LANCZOS).point(lambda a: int(a * ba))
        outline = Image.new("RGBA", (w, h), (*bc, 0))
        outline.putalpha(ring)
        tile.alpha_composite(outline)
    return tile


def facetile_period():
    """Seconds between redraws the face tile needs right now, or None when it is off. A face with
    nothing moving every second only needs the minute; one with a seconds hand follows
    facetile.update_seconds."""
    settings = load_facetile_settings()
    if not settings["enabled"] or faces is None:
        return None
    if not faces.has_seconds(settings["face"]):
        return 60
    return max(1, min(60, int(settings["update_seconds"])))


def write_facetile(canvas):
    """Composites the clock-face tile onto `canvas` when facetile.enabled."""
    settings = load_facetile_settings()
    if not settings["enabled"] or faces is None:
        return
    now = datetime.datetime.now()
    try:
        tile = facetile_image(settings, now)
    except Exception as error:   # a bad face/colour setting must not take the whole overlay down
        print(f"clock-face tile failed: {error}", flush=True)
        return
    x, y = _anchor_xy(settings["position"], settings["offset_pct"], tile.size)
    canvas.alpha_composite(tile, (x, y))


def _rounded_square(img, side, radius):
    """`img` cropped to a square, scaled to side x side, with rounded corners."""
    w, h = img.size
    m = min(w, h)
    img = img.crop(((w - m) // 2, (h - m) // 2, (w - m) // 2 + m, (h - m) // 2 + m))
    img = img.resize((side, side), Image.LANCZOS).convert("RGBA")
    mask = Image.new("L", (side * 4, side * 4), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, side * 4 - 1, side * 4 - 1], radius=radius * 4, fill=255)
    img.putalpha(mask.resize((side, side), Image.LANCZOS))
    return img


def write_nowplaying(canvas):
    """Composites the "Now playing" tile onto `canvas`, on its own translucent
    panel, if nowplaying.enabled AND the publisher says something is playing
    (or paused, with show_paused) and was heard from within NP_MAX_AGE. Cover
    art on the left (when one has arrived), then a small caption line, the
    title, the artist and the album."""
    settings = load_nowplaying_settings()
    if not settings["enabled"]:
        return
    np_ = nowplaying
    if np_["state"] not in ("playing", "paused") or time.monotonic() - np_["time"] > NP_MAX_AGE:
        return
    if np_["state"] == "paused" and not settings["show_paused"]:
        return
    if not (np_["title"] or np_["artist"]):
        return

    size = int(settings["size"])
    text_color = tuple(int(v) for v in settings["text_color"])
    text_opacity = max(0.0, min(1.0, float(settings["text_opacity"])))
    bg_color = tuple(int(v) for v in settings["background_color"])
    bg_opacity = max(0.0, min(1.0, float(settings["background_opacity"])))
    border_color = tuple(int(v) for v in settings.get("border_color", [255, 255, 255]))
    border_width = int(settings.get("border_width", 0))
    border_opacity = max(0.0, min(1.0, float(settings.get("border_opacity", 0.9))))
    font_path = _resolve_font(settings.get("font_family", ""))

    def _font(px):
        try:
            return ImageFont.truetype(font_path, max(8, int(px)))
        except OSError:
            return ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", max(8, int(px)))

    f_head, f_title = _font(size * 0.55), _font(size)
    f_artist, f_album = _font(size * 0.82), _font(size * 0.68)
    alpha = max(0, min(255, round(255 * text_opacity)))
    dim = max(0, min(255, round(alpha * 0.72)))
    max_w = max(120, int(SCREEN_W * float(settings["max_width_pct"]) / 100))

    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    head = ("PAUSED" if np_["state"] == "paused" else "NOW PLAYING")
    if np_["player"]:
        head += "  ·  " + np_["player"]
    rows = [(_fit_ellipsis(probe, head.upper() if len(head) < 40 else head, f_head, max_w), f_head, dim)]
    if np_["title"]:
        rows.append((_fit_ellipsis(probe, np_["title"], f_title, max_w), f_title, alpha))
    if np_["artist"]:
        rows.append((_fit_ellipsis(probe, np_["artist"], f_artist, max_w), f_artist, alpha))
    if np_["album"] and np_["album"] != np_["title"]:
        rows.append((_fit_ellipsis(probe, np_["album"], f_album, max_w), f_album, dim))

    gap = max(2, round(size * 0.25))
    heights = []
    for text, font, _ in rows:
        a, d = font.getmetrics()
        heights.append(a + d)
    text_h = sum(heights) + gap * (len(rows) - 1)
    text_w = max(int(probe.textlength(t, font=f)) for t, f, _ in rows)

    art = None
    if settings["show_art"] and np_["cover"] is not None:
        side = int(settings["art_size"])
        art = _rounded_square(np_["cover"], side, max(4, round(side * 0.07)))
    art_gap = round(size * 0.6) if art is not None else 0
    art_w = art.width if art is not None else 0
    content_h = max(text_h, art.height if art is not None else 0)
    content = Image.new("RGBA", (art_w + art_gap + text_w, content_h), (0, 0, 0, 0))
    if art is not None:
        content.alpha_composite(art, (0, (content_h - art.height) // 2))
    cdraw = ImageDraw.Draw(content)
    y = (content_h - text_h) // 2
    for (text, font, a_), h_ in zip(rows, heights):
        cdraw.text((art_w + art_gap, y), text, font=font, fill=(*text_color, a_))
        y += h_ + gap

    pad = max(6, round(size * _PANEL_PAD_FRAC))
    widget = _wrap_in_panel(content, pad, bg_color, bg_opacity,
                            border_color=border_color, border_width=border_width,
                            border_opacity=border_opacity,
                            radius=_corner_radius(settings))
    x, y = _anchor_xy(settings["position"], settings["offset_pct"], (widget.width, widget.height))
    canvas.alpha_composite(widget, (x, y))


def _wrap_text(draw, text, font, max_width):
    """Exact replica of picframe3's gfx/textstyle.py _wrap()."""
    lines = []
    for paragraph in text.split("\n"):
        if not paragraph:
            lines.append("")
            continue
        words = paragraph.split(" ")
        line = ""
        for word in words:
            probe = f"{line} {word}".strip()
            if draw.textlength(probe, font=font) <= max_width or not line:
                line = probe
            else:
                lines.append(line)
                line = word
        lines.append(line)
    return lines


def _caption_box(text, font, extra_h=0, extra_w=0):
    """Where PicFrame3's native caption line would be drawn (BR position,
    which is what this config uses), replicating gfx/overlays.py:clock()."""
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    max_width = int(SCREEN_W * MAX_WIDTH_FRAC)
    lines = _wrap_text(probe, text, font, max_width)
    ascent, descent = font.getmetrics()
    line_h = int((ascent + descent) * LINE_SPACING)
    width = max(1, int(max(probe.textlength(ln, font=font) for ln in lines))) + PAD * 2 + extra_w
    height = line_h * len(lines) + PAD * 2 + extra_h
    dx = int(SCREEN_W * CLOCK_OFFSET_PCT[0] / 100)
    dy = int(SCREEN_H * CLOCK_OFFSET_PCT[1] / 100)
    right_edge = SCREEN_W - dx
    bottom_edge = SCREEN_H - dy   # derived identity -- see module docstring above
    left = right_edge - width
    top = bottom_edge - height
    return left, top, width, height, lines, line_h


def _dot_grid_image(filled, dot_d, gap, rows=4, cols=4, filled_alpha=235, unfilled_alpha=60):
    w = cols * dot_d + (cols - 1) * gap
    h = rows * dot_d + (rows - 1) * gap
    ss = 4   # supersample for anti-aliased circles
    hi = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
    draw = ImageDraw.Draw(hi)
    d, g = dot_d * ss, gap * ss
    for i in range(rows * cols):
        row, col = divmod(i, cols)
        x0, y0 = col * (d + g), row * (d + g)
        color = (255, 255, 255, filled_alpha) if i < filled else (255, 255, 255, unfilled_alpha)
        draw.ellipse([x0, y0, x0 + d, y0 + d], fill=color)
    return hi.resize((w, h), Image.LANCZOS)


#: The last canvas actually written, as raw pixel bytes -- compared before
#: every save so a cycle where nothing visibly changed (the common case:
#: the DHT reading is flat, the dot grid hasn't ticked down, no new minute)
#: does not touch OVERLAY_IMAGE's mtime at all. PicFrame3's own
#: _tick_user_overlay() watches that mtime and reloads + full-screen
#: LANCZOS-resizes the PNG the instant it changes, on its main render
#: thread -- a real stall if it fires every INTERVAL seconds forever,
#: video or no video, for a file that is usually pixel-identical to the
#: one before it anyway.
_last_canvas_bytes = None


def _fraction_image(font_path, max_px, height, hi_text, lo_text, rgba, align="C"):
    """"Max 28°C" over a thin rule over "Min 14°C", like a fraction, exactly
    ``height`` pixels tall: the biggest type that fits two lines and the rule
    into that height, with whatever is left over shared between the gaps."""
    chosen = None
    for px in range(max(8, int(max_px)), 6, -1):
        font = ImageFont.truetype(font_path, px)
        b1, b2 = font.getbbox(hi_text), font.getbbox(lo_text)
        h1, h2 = b1[3] - b1[1], b2[3] - b2[1]
        rule = max(1, round(px / 14))
        chosen = (font, b1, b2, h1, h2, rule)
        if h1 + h2 + rule + 2 * max(2, round(px * 0.2)) <= height:
            break
    font, b1, b2, h1, h2, rule = chosen
    width = max(b1[2] - b1[0], b2[2] - b2[0])
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    gap = max(0, (height - h1 - h2 - rule) // 2)

    def x_for(b):
        room = width - (b[2] - b[0])
        return {"L": 0, "R": room}.get(align, room // 2) - b[0]
    draw.text((x_for(b1), -b1[1]), hi_text, font=font, fill=rgba)
    draw.rectangle([0, gap + h1, width - 1, gap + h1 + rule - 1], fill=rgba)
    draw.text((x_for(b2), gap + h1 + rule + gap - b2[1]), lo_text, font=font, fill=rgba)
    return img


def _minmax_offsets(lines, line_h, main_font, sub_font, sub_text, gap):
    """Where the high/low line goes under the weather text, measured on the
    *ink*: (y to draw it at, y of its bottom), both from the top of the
    weather text block. ``gap`` is the real distance in pixels from the
    lowest mark of the weather line to the highest mark of the high/low
    line -- 0 means they touch -- not from the lines' reserved boxes, which
    include blank room for descenders and line spacing."""
    main_bottom = (len(lines) - 1) * line_h + max(main_font.getbbox(ln)[3] for ln in lines)
    sub_top, sub_bottom = sub_font.getbbox(sub_text)[1], sub_font.getbbox(sub_text)[3]
    y = max(0, main_bottom + gap - sub_top)
    return y, y + sub_bottom


class _LayoutCanvas:
    """Stands in for the canvas while the widgets render: it only *records*
    each widget's picture and where it wants to go, so the positions can be
    sorted out together before anything is drawn (see ``_resolve_overlaps``).
    Every write_* function only ever calls ``alpha_composite``."""

    def __init__(self):
        self.items = []          # [image, [x, y]] in drawing (z) order

    def alpha_composite(self, image, dest=(0, 0)):
        self.items.append([image, [int(dest[0]), int(dest[1])]])

    def flatten(self):
        """All recorded pieces as one picture and its top-left position."""
        x0 = min(p[0] for _, p in self.items)
        y0 = min(p[1] for _, p in self.items)
        x1 = max(p[0] + im.width for im, p in self.items)
        y1 = max(p[1] + im.height for im, p in self.items)
        merged = Image.new("RGBA", (x1 - x0, y1 - y0), (0, 0, 0, 0))
        for im, (x, y) in self.items:
            merged.alpha_composite(im, (x - x0, y - y0))
        return merged, (x0, y0)


def _resolve_overlaps(items, gap):
    """Slide widgets that would cover one another apart, vertically.

    A widget in the top half of the screen is anchored to the top and is
    pushed *down* to clear another; one in the bottom half is anchored to the
    bottom and is pushed *up* -- so when the weather panel at the bottom grows,
    the clock above it simply rides higher. The widget nearest its own edge
    stays exactly where its settings put it. Only widgets that share some
    horizontal span are compared, and nothing is pushed off the screen."""
    def rect(it):
        im, (x, y) = it
        return x, y, x + im.width, y + im.height

    def clash(a, b):
        ax0, ay0, ax1, ay1 = a
        bx0, by0, bx1, by1 = b
        return ax0 < bx1 + gap and bx0 < ax1 + gap and ay0 < by1 + gap and by0 < ay1 + gap

    order_top = {id(it): n for n, it in enumerate(items)}
    top = [it for it in items if it[1][1] + it[0].height / 2 < SCREEN_H / 2]
    bottom = [it for it in items if it not in top]
    placed = []
    for it in sorted(top, key=lambda i: (i[1][1], order_top[id(i)])):  # nearest the top first
        moved = True
        while moved:
            moved = False
            for other in placed:
                if clash(rect(it), rect(other)):
                    it[1][1] = rect(other)[3] + gap
                    moved = True
        it[1][1] = max(0, min(it[1][1], SCREEN_H - it[0].height))
        placed.append(it)
    order = {id(it): n for n, it in enumerate(items)}
    # Nearest the bottom edge first; on a tie the widget drawn last (the
    # weather line) keeps its place and the ones recorded before it move.
    for it in sorted(bottom, key=lambda i: (-(i[1][1] + i[0].height), -order[id(i)])):
        moved = True
        guard = 0
        while moved and guard < 50:
            moved, guard = False, guard + 1
            for other in placed:
                if clash(rect(it), rect(other)):
                    it[1][1] = rect(other)[1] - gap - it[0].height
                    moved = True
        it[1][1] = max(0, min(it[1][1], SCREEN_H - it[0].height))
        placed.append(it)


def write_overlay(line_text, filled_dots):
    """Draws the weather line + idle-countdown dot grid as one PNG and
    writes it (atomically) to OVERLAY_IMAGE for PicFrame3 to pick up --
    but only when the rendered canvas actually differs from the last one
    written (see _last_canvas_bytes above)."""
    global _last_canvas_bytes
    overlay_settings = load_overlay_settings()
    caption_font_path = _resolve_font(overlay_settings.get("font_family", ""))
    # overlay.font_size > 0 sets the weather line's size directly; 0 keeps the
    # original behaviour of scaling off viewer.clock_size.
    own_size = int(overlay_settings.get("font_size", 0) or 0)
    caption_px = max(8, own_size) if own_size > 0 else max(11, int(CLOCK_SIZE * EXTRA_SCALE))
    try:
        caption_font = ImageFont.truetype(caption_font_path, caption_px)
    except OSError:
        caption_font = ImageFont.truetype(
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", caption_px)

    canvas = _LayoutCanvas()      # records each widget; drawn for real at the end
    alpha = int(255 * max(0.0, min(1.0, CLOCK_OPACITY)))

    # The smaller high/low line that goes under the weather line.
    sub_text = minmax_line() if overlay_settings.get("show_minmax", True) else None
    # "fraction": Max over a rule over Min, as tall as the weather text itself
    # and placed after AQI, instead of the line underneath.
    fraction_vals = None
    if sub_text and str(overlay_settings.get("minmax_style", "below")).lower() == "fraction":
        fraction_vals = minmax_values()
        if fraction_vals:
            sub_text = None
    sub_font = None
    if sub_text:
        sub_px = max(9, round(caption_font.size * max(40, min(120, int(
            overlay_settings.get("minmax_size_pct", 72)))) / 100))
        sub_path = _resolve_font(overlay_settings.get("minmax_font_family", "")) \
            if overlay_settings.get("minmax_font_family") else caption_font_path
        try:
            sub_font = ImageFont.truetype(sub_path, sub_px)
        except OSError:
            sub_font = caption_font.font_variant(size=sub_px)
    sub_align = str(overlay_settings.get("minmax_align", "C")).upper()
    frac_path = _resolve_font(overlay_settings.get("minmax_font_family", "")) \
        if overlay_settings.get("minmax_font_family") else caption_font_path
    frac_gap = max(4, round(caption_font.size * 0.2))
    sub_gap = max(-20, int(overlay_settings.get("minmax_gap", 8)))

    write_calendar(canvas)
    write_clock(canvas)
    write_status(canvas)
    write_nowplaying(canvas)
    write_facetile(canvas)

    if line_text:
        if fraction_vals:
            line_text = line_text + "|"        # same divider the other items use
        bg_opacity = max(0.0, min(1.0, float(overlay_settings.get("background_opacity", 0.0))))

        if bg_opacity <= 0:
            # Original look -- drop-shadowed text, no panel, dot grid
            # positioned to its left. Unchanged, so an install that never
            # touches overlay.background_opacity sees no visual change.
            sub_h = 0
            if sub_text:
                _pre = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
                _pl = _wrap_text(_pre, line_text, caption_font, int(SCREEN_W * MAX_WIDTH_FRAC))
                _lh = int(sum(caption_font.getmetrics()) * LINE_SPACING)
                sub_y_rel, sub_bottom_rel = _minmax_offsets(_pl, _lh, caption_font, sub_font, sub_text, sub_gap)
                sub_h = max(0, sub_bottom_rel - _lh * len(_pl))
            frac_img = None
            if fraction_vals:
                _pre = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
                _pl = _wrap_text(_pre, line_text, caption_font, int(SCREEN_W * MAX_WIDTH_FRAC))
                _lh = int(sum(caption_font.getmetrics()) * LINE_SPACING)
                _top = min(caption_font.getbbox(ln)[1] for ln in _pl)
                _bottom = (len(_pl) - 1) * _lh + max(caption_font.getbbox(ln)[3] for ln in _pl)
                frac_img = _fraction_image(frac_path, caption_font.size, _bottom - _top,
                                           f"Max {fraction_vals[0]:.0f}°C", f"Min {fraction_vals[1]:.0f}°C",
                                           (255, 255, 255, int(alpha * 0.85)), sub_align)
                frac_top = _top
            left, top, width, height, lines, line_h = _caption_box(
                line_text, caption_font, extra_h=sub_h,
                extra_w=(frac_gap + frac_img.width) if frac_img is not None else 0)
            if sub_text:
                probe_w = ImageDraw.Draw(Image.new("RGBA", (1, 1))).textlength(sub_text, font=sub_font)
                if int(probe_w) + PAD * 2 > width:       # keep the line inside the box
                    left -= int(probe_w) + PAD * 2 - width
                    width = int(probe_w) + PAD * 2

            cap_img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
            cdraw = ImageDraw.Draw(cap_img)
            for i, ln in enumerate(lines):
                cdraw.text((PAD, PAD + i * line_h), ln, font=caption_font, fill=(255, 255, 255, alpha))
            main_ink = cap_img.getbbox()     # the weather line alone, for centring the dots on it
            if frac_img is not None:
                text_w_px = int(max(cdraw.textlength(ln, font=caption_font) for ln in lines))
                cap_img.alpha_composite(frac_img, (PAD + text_w_px + frac_gap, PAD + frac_top))
            if sub_text:
                inner_w = width - PAD * 2
                sw = int(cdraw.textlength(sub_text, font=sub_font))
                sx = PAD + {"L": 0, "R": inner_w - sw}.get(sub_align, (inner_w - sw) // 2)
                cdraw.text((sx, PAD + sub_y_rel), sub_text,
                           font=sub_font, fill=(255, 255, 255, int(alpha * 0.85)))
            real_canvas, canvas = canvas, _LayoutCanvas()    # group text + dots into one widget
            shadow_mask = cap_img.split()[-1].filter(ImageFilter.GaussianBlur(SHADOW_RADIUS))
            shadow = Image.new("RGBA", cap_img.size, (0, 0, 0, 0))
            shadow.putalpha(shadow_mask.point(lambda v: int(v * SHADOW_OPACITY)))
            composed = Image.alpha_composite(shadow, cap_img)
            canvas.alpha_composite(composed, (left, top))

            if filled_dots is not None:
                side = max(1, round(overlay_settings["dot_count"] ** 0.5))
                # Size the grid to the actual pixel height of a capital "O"
                # in this font/size -- NOT line_h, which also reserves room
                # for ascenders/descenders/line-spacing and made the grid
                # come out roughly 2x taller than any single letter.
                cap_bbox = caption_font.getbbox("O")
                cap_h = cap_bbox[3] - cap_bbox[1]
                gap = max(2, round(cap_h * 0.12))
                dot_d = max(4, round((cap_h - (side - 1) * gap) / side))
                grid = _dot_grid_image(filled_dots, dot_d, gap, rows=side, cols=side,
                                       filled_alpha=overlay_settings["filled_alpha"],
                                       unfilled_alpha=overlay_settings["unfilled_alpha"])
                grid_x = left - overlay_settings["gap_to_text"] - grid.width
                # Centered on the actual INK of the drawn text (cap_img's own
                # bbox of non-transparent pixels), not the nominal line_h/PAD
                # box -- that box reserves more room above and below the
                # glyphs than the glyphs themselves use (for line-spacing and
                # descenders), so centering on the box put the grid visibly
                # low relative to what a reader actually sees. Using the ink
                # bbox instead is correct for one line and for several.
                ink_bbox = main_ink
                if ink_bbox is not None:
                    ink_center = (ink_bbox[1] + ink_bbox[3]) // 2
                else:
                    ink_center = height // 2
                grid_y = top + ink_center - grid.height // 2
                canvas.alpha_composite(grid, (grid_x, grid_y))
            group_img, group_xy = canvas.flatten()
            canvas = real_canvas
            canvas.alpha_composite(group_img, group_xy)

        else:
            # Panelled look -- the caption text and the dot grid are
            # combined side by side into one content image, then the whole
            # thing gets the same rounded translucent panel as the
            # calendar/clock/status widgets, anchored to the same
            # bottom-right spot the old drop-shadowed text used.
            probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
            max_width = int(SCREEN_W * MAX_WIDTH_FRAC)
            lines = _wrap_text(probe, line_text, caption_font, max_width)
            ascent, descent = caption_font.getmetrics()
            line_h = int((ascent + descent) * LINE_SPACING)
            text_w = max(1, int(max(probe.textlength(ln, font=caption_font) for ln in lines)))
            text_h = line_h * len(lines)

            text_img = Image.new("RGBA", (text_w, text_h), (0, 0, 0, 0))
            tdraw = ImageDraw.Draw(text_img)
            for i, ln in enumerate(lines):
                tdraw.text((0, i * line_h), ln, font=caption_font, fill=(255, 255, 255, alpha))

            main_ink = text_img.getbbox()    # the weather line alone, for centring the dots on it
            if fraction_vals and main_ink is not None:
                frac_img = _fraction_image(frac_path, caption_font.size, main_ink[3] - main_ink[1],
                                           f"Max {fraction_vals[0]:.0f}°C", f"Min {fraction_vals[1]:.0f}°C",
                                           (255, 255, 255, int(alpha * 0.85)), sub_align)
                wide = Image.new("RGBA", (text_w + frac_gap + frac_img.width, text_h), (0, 0, 0, 0))
                wide.alpha_composite(text_img, (0, 0))
                wide.alpha_composite(frac_img, (text_w + frac_gap, main_ink[1]))
                text_img, text_w = wide, wide.width
            if sub_text:
                sub_w = max(1, int(probe.textlength(sub_text, font=sub_font)))
                sa, sd = sub_font.getmetrics()
                sub_y_rel, sub_bottom_rel = _minmax_offsets(lines, line_h, caption_font, sub_font, sub_text, sub_gap)
                stacked_w = max(text_w, sub_w)
                stacked = Image.new("RGBA", (stacked_w, max(text_h, sub_bottom_rel) + 2), (0, 0, 0, 0))
                stacked.alpha_composite(text_img, (0, 0))
                sx = {"L": 0, "R": stacked_w - sub_w}.get(sub_align, (stacked_w - sub_w) // 2)
                ImageDraw.Draw(stacked).text((sx, sub_y_rel), sub_text, font=sub_font,
                                             fill=(255, 255, 255, int(alpha * 0.85)))
                text_img, text_w, text_h = stacked, stacked.width, stacked.height

            grid_img = None
            if filled_dots is not None:
                side = max(1, round(overlay_settings["dot_count"] ** 0.5))
                cap_bbox = caption_font.getbbox("O")
                cap_top, cap_h = cap_bbox[1], cap_bbox[3] - cap_bbox[1]
                gap = max(2, round(cap_h * 0.12))
                dot_d = max(4, round((cap_h - (side - 1) * gap) / side))
                grid_img = _dot_grid_image(filled_dots, dot_d, gap, rows=side, cols=side,
                                           filled_alpha=overlay_settings["filled_alpha"],
                                           unfilled_alpha=overlay_settings["unfilled_alpha"])

            gap_to_text = overlay_settings["gap_to_text"]
            combined_w = (grid_img.width + gap_to_text + text_w) if grid_img is not None else text_w
            combined_h = max(text_h, grid_img.height if grid_img is not None else 0)

            content = Image.new("RGBA", (combined_w, combined_h), (0, 0, 0, 0))
            text_x = (grid_img.width + gap_to_text) if grid_img is not None else 0
            text_y = (combined_h - text_h) // 2
            content.alpha_composite(text_img, (text_x, text_y))
            if grid_img is not None:
                # Centered on the weather line's own ink (same reasoning as
                # the panel-off branch above), not on text_h's nominal box
                # and not on the high/low line beneath it.
                ink_bbox = main_ink
                if ink_bbox is not None:
                    ink_center = text_y + (ink_bbox[1] + ink_bbox[3]) // 2
                else:
                    ink_center = combined_h // 2
                grid_y = max(0, min(combined_h - grid_img.height, ink_center - grid_img.height // 2))
                content.alpha_composite(grid_img, (0, grid_y))

            # text/grid are already correctly aligned to each other above,
            # but combined_h itself is still text_h's nominal ascent+descent
            # box when that's the taller of the two -- trimming to the
            # whole block's real ink (same reasoning as write_clock/
            # write_status) is what makes the *panel's* padding end up
            # symmetric around what's actually visible, not that box.
            content = _trim_to_ink(content)

            pad = max(0, int(overlay_settings.get("background_padding", 20)))
            bg_color = tuple(int(v) for v in overlay_settings.get("background_color", [0, 0, 0]))
            border_color = tuple(int(v) for v in overlay_settings.get("border_color", [255, 255, 255]))
            border_width = int(overlay_settings.get("border_width", 0))
            border_opacity = max(0.0, min(1.0, float(overlay_settings.get("border_opacity", 0.9))))
            align = overlay_settings.get("align", "L")
            min_width_pct = max(0.0, float(overlay_settings.get("min_width_pct", 0.0)))
            min_width = round(SCREEN_W * min_width_pct / 100) if min_width_pct > 0 else 0
            widget = _wrap_in_panel(content, pad, bg_color, bg_opacity,
                                    border_color=border_color, border_width=border_width,
                                    border_opacity=border_opacity, min_width=min_width, justify=align,
                                    radius=_corner_radius(overlay_settings))

            x, y = _anchor_xy("BR", list(CLOCK_OFFSET_PCT), (widget.width, widget.height))
            canvas.alpha_composite(widget, (x, y))

    items = canvas.items
    if overlay_settings.get("avoid_overlap", True):
        _resolve_overlaps(items, max(0, int(overlay_settings.get("avoid_gap", 12))))
    final = Image.new("RGBA", (SCREEN_W, SCREEN_H), (0, 0, 0, 0))
    for image, (x, y) in items:
        final.alpha_composite(image, (x, y))
    canvas = final

    data = canvas.tobytes()
    if data == _last_canvas_bytes:
        return
    _last_canvas_bytes = data

    tmp = OVERLAY_IMAGE + ".tmp.png"
    canvas.save(tmp)
    os.replace(tmp, OVERLAY_IMAGE)


def fetch_outside():
    try:
        with urllib.request.urlopen(WEATHER_URL, timeout=10) as r:
            data = json.load(r)
        return data["main"]["temp"]
    except Exception as e:
        print(f"Weather fetch failed: {e}", flush=True)
        return None

sensor = adafruit_dht.DHT11(board.D4)   # GPIO 4 = physical pin 7

outdoor = {"temp": None, "hum": None, "time": 0.0}   # last reading from the Pico W
pm25 = {"value": None, "time": 0.0}                  # last reading from the PMS5003
pm10 = {"value": None, "time": 0.0}                  # last reading from the PMS5003
# Last Time Machine report relayed from the Mac (mac_timemachine_status.sh via MQTT).
# "time" here is when WE last heard from it (time.monotonic()), not the backup's own
# timestamp -- that's what lets write_status() notice the Mac itself has gone quiet
# (asleep, off, launchd job stopped) even if "status" is stuck on a stale "ok".
tm_backup = {"status": None, "age_h": None, "percent": None,
            "gb_done": None, "gb_total": None, "time": 0.0}
# The Pi's own Wi-Fi, relayed from picframe3's own MQTT state topic (see
# STATE_TOPIC below) rather than read from /proc or `iw` directly here --
# picframe3's network.py (NetworkWatch) already does that polling and
# publishes the result, so this just listens for it.
wifi = {"ssid": None, "signal_percent": None, "online": None, "time": 0.0}
PM25_MAX_AGE = 5 * 60   # seconds; older than this -> treat as "no reading"

# CPCB (Indian) AQI breakpoints: (conc_lo, conc_hi, aqi_lo, aqi_hi).
# From CPCB's official AQI calculator (app.cpcbccr.com). This gives a live
# PM-only approximation -- the official AQI uses a 24-hour average and at
# least 3 pollutants; here it is instantaneous PM2.5/PM10 only.
PM25_BREAKPOINTS = [
    (0, 30, 0, 50), (31, 60, 51, 100), (61, 90, 101, 200),
    (91, 120, 201, 300), (121, 250, 301, 400), (251, 380, 401, 500),
]
PM10_BREAKPOINTS = [
    (0, 50, 0, 50), (51, 100, 51, 100), (101, 250, 101, 200),
    (251, 350, 201, 300), (351, 430, 301, 400), (431, 510, 401, 500),
]

def cpcb_sub_index(conc, breakpoints):
    if conc is None:
        return None
    conc = max(0, conc)
    for lo, hi, aqi_lo, aqi_hi in breakpoints:
        if lo <= conc <= hi:
            return round((aqi_hi - aqi_lo) / (hi - lo) * (conc - lo) + aqi_lo)
    return 500   # above the top breakpoint -- cap rather than extrapolate

def cpcb_aqi(pm25_val, pm10_val):
    candidates = [v for v in (
        cpcb_sub_index(pm25_val, PM25_BREAKPOINTS),
        cpcb_sub_index(pm10_val, PM10_BREAKPOINTS),
    ) if v is not None]
    return max(candidates) if candidates else None

def on_connect(client, userdata, flags, reason_code, properties):
    client.subscribe(TOPIC_OUTDOOR)      # re-subscribes after any reconnect
    client.subscribe(TOPIC_OUTDOOR_HUM)
    client.subscribe(TOPIC_INDOOR_PM25)
    client.subscribe(TOPIC_INDOOR_PM10)
    client.subscribe(TOPIC_TM_STATUS)
    client.subscribe(TOPIC_NP_STATE)
    client.subscribe(TOPIC_NP_COVER)
    client.subscribe(TOPIC_TM_AGE_H)
    client.subscribe(TOPIC_TM_PERCENT)
    client.subscribe(TOPIC_TM_GB_DONE)
    client.subscribe(TOPIC_TM_GB_TOTAL)
    client.subscribe(STATE_TOPIC)

def on_message(client, userdata, msg):
    if msg.topic == TOPIC_NP_STATE:
        # Now-playing track from the JBLPie display (a JSON object).
        try:
            data = json.loads(msg.payload.decode())
        except (ValueError, UnicodeDecodeError):
            return
        state = data.get("state")
        nowplaying.update(
            state=state if state in ("playing", "paused", "idle") else None,
            title=str(data.get("title") or ""), artist=str(data.get("artist") or ""),
            album=str(data.get("album") or ""), player=str(data.get("player") or ""),
            time=time.monotonic())
        if state not in ("playing", "paused"):
            nowplaying["cover"] = None
        np_dirty.set()
        return
    if msg.topic == TOPIC_NP_COVER:
        # JPEG bytes (retained); empty = no cover. A bad image just means no art.
        cover = None
        if msg.payload:
            try:
                cover = Image.open(io.BytesIO(msg.payload)).convert("RGB")
            except Exception:
                cover = None
        nowplaying["cover"] = cover
        np_dirty.set()
        return
    if msg.topic == STATE_TOPIC:
        # PicFrame3's own retained state payload -- a JSON object, not a
        # bare number, so this has to be handled before the float parse
        # below (which would otherwise just reject it and return).
        try:
            state = json.loads(msg.payload.decode())
        except (ValueError, UnicodeDecodeError):
            return
        network = state.get("network") or {}
        if "ssid" in network:
            wifi["ssid"] = network.get("ssid")
            wifi["signal_percent"] = network.get("signal_percent")
            wifi["online"] = network.get("online")
            wifi["time"] = time.monotonic()
        return
    if msg.topic == TOPIC_TM_STATUS:
        # A word, not a number -- handled before the float parse below, which
        # would otherwise reject it and silently drop every message.
        status = msg.payload.decode().strip()
        if status in ("ok", "running", "stale", "error"):
            tm_backup["status"] = status
            tm_backup["time"] = time.monotonic()
        return
    try:
        value = float(msg.payload.decode())
    except ValueError:
        return
    if msg.topic == TOPIC_OUTDOOR and -20 <= value <= 60:   # ignore bad readings
        outdoor["temp"] = value
        outdoor["time"] = time.monotonic()
    elif msg.topic == TOPIC_OUTDOOR_HUM and 0 <= value <= 100:
        outdoor["hum"] = value
    elif msg.topic == TOPIC_INDOOR_PM25 and 0 <= value <= 1000:
        pm25["value"] = value
        pm25["time"] = time.monotonic()
    elif msg.topic == TOPIC_INDOOR_PM10 and 0 <= value <= 2000:
        pm10["value"] = value
        pm10["time"] = time.monotonic()
    elif msg.topic == TOPIC_TM_AGE_H and value >= 0:
        tm_backup["age_h"] = value
        tm_backup["time"] = time.monotonic()
    elif msg.topic == TOPIC_TM_PERCENT and 0 <= value <= 100:
        tm_backup["percent"] = value
        tm_backup["time"] = time.monotonic()
    elif msg.topic == TOPIC_TM_GB_DONE and value >= 0:
        tm_backup["gb_done"] = value
        tm_backup["time"] = time.monotonic()
    elif msg.topic == TOPIC_TM_GB_TOTAL and value >= 0:
        tm_backup["gb_total"] = value
        tm_backup["time"] = time.monotonic()


# ---- Pi health logger -------------------------------------------------
# One line a minute to a file that survives reboots, so a surprise reboot
# can be explained afterwards (power dip, overheating, drive drop-out).
HEALTH_FILE = os.path.expanduser("~/pi_health.log")
HEALTH_MAX_BYTES = 512 * 1024
HEALTH_INTERVAL = 60
TOPIC_PI_TEMP = "home/frame/cpu_temp"
TOPIC_PI_THROTTLED = "home/frame/throttled"
TOPIC_PI_UPTIME = "home/frame/uptime_s"
THROTTLE_FLAGS = (
    (0, "undervoltage now"), (1, "freq capped now"), (2, "throttled now"),
    (3, "soft temp limit now"), (16, "undervoltage since boot"),
    (17, "freq capped since boot"), (18, "throttled since boot"),
    (19, "soft temp limit since boot"),
)


def decode_throttled(value):
    """Names of the flags set in a `vcgencmd get_throttled` value."""
    return [name for bit, name in THROTTLE_FLAGS if value & (1 << bit)]


def _vcgencmd(*args):
    try:
        return subprocess.run(("vcgencmd",) + args, capture_output=True,
                              text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def read_pi_health():
    """dict(temp, throttled, uptime, load, mem_mb); None where unavailable."""
    h = {"temp": None, "throttled": None, "uptime": None, "load": None, "mem_mb": None}
    out = _vcgencmd("measure_temp")            # temp=48.3'C
    try:
        h["temp"] = float(out.split("=")[1].split("'")[0])
    except (IndexError, ValueError):
        pass
    out = _vcgencmd("get_throttled")           # throttled=0x0
    try:
        h["throttled"] = int(out.split("=")[1], 16)
    except (IndexError, ValueError):
        pass
    try:
        with open("/proc/uptime") as f:
            h["uptime"] = int(float(f.read().split()[0]))
        h["load"] = os.getloadavg()[0]
        with open("/proc/meminfo") as f:
            for row in f:
                if row.startswith("MemAvailable:"):
                    h["mem_mb"] = int(row.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return h


def format_health_line(h, when=None):
    when = when or datetime.datetime.now().isoformat(timespec="seconds")
    t = "--" if h["temp"] is None else f"{h['temp']:.1f}"
    th = "--" if h["throttled"] is None else f"0x{h['throttled']:x}"
    flags = decode_throttled(h["throttled"] or 0)
    return (f"{when} temp={t}C throttled={th} uptime={h['uptime']}s "
            f"load={h['load'] if h['load'] is None else round(h['load'], 2)} "
            f"mem_free={h['mem_mb']}MB" + (f" FLAGS: {', '.join(flags)}" if flags else ""))


NETDATA_STATSD = ("127.0.0.1", 8125)   # Netdata's built-in StatsD listener


def statsd_lines(h):
    """StatsD gauges for Netdata: picframe.cpu_temp, .throttled_now, etc."""
    out = []
    if h["temp"] is not None:
        out.append(f"picframe.cpu_temp:{h['temp']:.1f}|g")
    if h["throttled"] is not None:
        now_bits = h["throttled"] & 0xF
        since = (h["throttled"] >> 16) & 0xF
        out.append(f"picframe.throttled_now:{1 if now_bits else 0}|g")
        out.append(f"picframe.undervoltage_now:{h['throttled'] & 1}|g")
        out.append(f"picframe.throttled_since_boot:{1 if since else 0}|g")
        out.append(f"picframe.undervoltage_since_boot:{(h['throttled'] >> 16) & 1}|g")
    if h["uptime"] is not None:
        out.append(f"picframe.uptime_s:{h['uptime']}|g")
    if h["mem_mb"] is not None:
        out.append(f"picframe.mem_available_mb:{h['mem_mb']}|g")
    return out


def send_statsd(h, addr=None):
    lines = statsd_lines(h)
    if not lines:
        return
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.sendto("\n".join(lines).encode(), addr or NETDATA_STATSD)
    except OSError:
        pass   # Netdata not installed or not listening


def append_health_line(line, path=None, max_bytes=None):
    path = path or HEALTH_FILE
    max_bytes = max_bytes or HEALTH_MAX_BYTES
    try:
        if os.path.getsize(path) > max_bytes:
            os.replace(path, path + ".1")
    except OSError:
        pass
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError as exc:
        print(f"Health log write failed: {exc}", flush=True)

STATE_TOPIC = _picframe_state_topic()

client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
client.on_connect = on_connect
client.on_message = on_message
client.connect(BROKER, PORT, keepalive=60)
client.loop_start()

outside = None
source = None
last_weather = -WEATHER_INTERVAL   # forces a fetch when the sensor is not available
minmax_published = None            # (min, max) last sent to MQTT
last_health = -HEALTH_INTERVAL
append_health_line(f"{datetime.datetime.now().isoformat(timespec='seconds')} companion started")

try:
    while True:
        now = time.monotonic()
        if outdoor["temp"] is not None and now - outdoor["time"] <= OUTDOOR_MAX_AGE:
            if source != "outdoor sensor":
                print("Outside temperature: using the outdoor sensor", flush=True)
            outside, source = outdoor["temp"], "outdoor sensor"
            client.publish(TOPIC_OUT, f"{outside}", retain=True)
            if outdoor["hum"] is not None:
                client.publish(TOPIC_JSON, json.dumps(
                    {"outdoor_humidity": outdoor["hum"]}), retain=True)
        else:
            if source == "outdoor sensor":
                print("Outdoor sensor silent, falling back to OpenWeather", flush=True)
                outside, source = None, None
                last_weather = -WEATHER_INTERVAL   # fetch right away
            if now - last_weather >= WEATHER_INTERVAL:
                new = fetch_outside()
                if new is not None:
                    outside, source = new, "OpenWeather"
                    client.publish(TOPIC_OUT, f"{outside}", retain=True)
                last_weather = time.monotonic()

        if now - last_health >= HEALTH_INTERVAL:
            last_health = now
            health = read_pi_health()
            append_health_line(format_health_line(health))
            send_statsd(health)
            if health["temp"] is not None:
                client.publish(TOPIC_PI_TEMP, f"{health['temp']:.1f}", retain=True)
            if health["throttled"] is not None:
                client.publish(TOPIC_PI_THROTTLED, f"0x{health['throttled']:x}", retain=True)
            if health["uptime"] is not None:
                client.publish(TOPIC_PI_UPTIME, f"{health['uptime']}", retain=True)

        if note_outside_temperature(outside) or minmax_published != (daily_minmax["min"], daily_minmax["max"]):
            if daily_minmax["min"] is not None and daily_minmax["date"] == datetime.date.today().isoformat():
                client.publish(TOPIC_OUT_MAX, f"{daily_minmax['max']:.1f}", retain=True)
                client.publish(TOPIC_OUT_MIN, f"{daily_minmax['min']:.1f}", retain=True)
                minmax_published = (daily_minmax["min"], daily_minmax["max"])

        try:
            temperature = sensor.temperature
            humidity = sensor.humidity
            if temperature is None or humidity is None:
                raise RuntimeError("Empty reading")

            client.publish(TOPIC_TEMP, f"{temperature}", retain=True)
            client.publish(TOPIC_HUM, f"{humidity}", retain=True)
            client.publish(TOPIC_JSON, json.dumps(
                {"temperature": temperature, "humidity": humidity}), retain=True)

            out_temp_txt = f"{outside:.0f}°C" if outside is not None else "--"
            out_hum_txt = "--"
            if source == "outdoor sensor" and outdoor["hum"] is not None:
                out_hum_txt = f"{outdoor['hum']:.0f}%"
            now_m = time.monotonic()
            pm25_fresh = pm25["value"] if (pm25["value"] is not None and now_m - pm25["time"] <= PM25_MAX_AGE) else None
            pm10_fresh = pm10["value"] if (pm10["value"] is not None and now_m - pm10["time"] <= PM25_MAX_AGE) else None
            aqi = cpcb_aqi(pm25_fresh, pm10_fresh)
            pm25_txt = f"{aqi}" if aqi is not None else "--"
            filled_dots = None
            try:
                with open(COUNTDOWN_FILE, "r", encoding="utf-8") as f:
                    filled_dots = int(f.read().strip())
            except (FileNotFoundError, ValueError):
                pass   # motion-display not running yet / countdown not written

            line = (f"Out {out_temp_txt}|Hum {out_hum_txt}|"
                    f"In {temperature}°C|Hum {humidity}%|AQI {pm25_txt}")

            # clock_extra_file is left empty: the weather line + dot grid
            # are drawn ourselves as one image (see write_overlay above),
            # not through PicFrame3's own sparse-glyph text renderer.
            write_extra("")
            write_overlay(line, filled_dots)
            print(f"Published: {line}  (dots={filled_dots})", flush=True)

        except RuntimeError as error:
            print(error.args[0], flush=True)
            time.sleep(2.0)
            continue

        # Sleep until the next sensor read, but redraw at once when the playing track
        # (or its cover) changes -- without touching the sensor, which must not be
        # polled faster than its own interval.
        deadline = time.monotonic() + INTERVAL
        face_key = None
        while time.monotonic() < deadline:
            redraw = False
            if np_dirty.wait(0.2):
                time.sleep(0.4)          # let the cover that follows the state arrive first
                np_dirty.clear()
                redraw = True
            period = facetile_period()   # the clock-face tile keeps its own, faster beat
            if period is not None:
                key = int(time.time() // period)
                if face_key is None:
                    face_key = key
                elif key != face_key:
                    face_key, redraw = key, True
            if redraw:
                try:
                    write_overlay(line, filled_dots)
                except Exception as error:
                    print(f"overlay redraw failed: {error}", flush=True)

except KeyboardInterrupt:
    pass
finally:
    sensor.exit()
    client.loop_stop()
    client.disconnect()
