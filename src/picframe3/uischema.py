"""One description of every setting, for the settings page and the docs.

The web UI used to carry a hand-written list of the twenty settings someone had
got round to exposing.  That is the wrong shape for an appliance: the settings
that are missing are exactly the ones nobody thought about, and they drift out
of step with the code the moment a field is renamed.

So the page is generated from the dataclasses instead.  Everything in
``Config`` appears, with a sensible control chosen from its type, and this
module carries only what the type cannot say: what to call it, what it means,
which values are legal, whether it takes effect immediately, and whether it is
a secret.  ``tools/gen_config_docs.py`` reads the same two tables, so the
reference and the settings page can never disagree.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import MISSING, fields, is_dataclass
from typing import Any, get_args, get_origin

from .gfx.facelist import FACE_IDS, FACE_LABELS
from .media import fontlib

# --------------------------------------------------------------------------
# What each section is for
# --------------------------------------------------------------------------

SECTION_PROSE = {
    "display": "Which screen to use and how hard to drive it.",
    "slideshow": "Pacing and sequencing: how long each picture stays, how it "
                 "changes, what comes next.",
    "viewer": "How a picture is composed on screen, and what is written over it.",
    "library": "Where the photographs are and how they are indexed.",
    "sync": "Syncthing \u2014 photographs that arrive by themselves from your phone, "
            "your Mac or a NAS, without anybody copying anything.",
    "geo": "Turning GPS coordinates into place names for captions.",
    "mqtt": "The broker, and the Home Assistant device it announces.",
    "http": "The web interface and REST API.",
    "input": "Keyboard, touchscreen, mouse and GPIO buttons.",
    "power": "When the screen is on, off, or dimmed.",
    "health": "What the frame reports about the Pi it runs on \u2014 temperature, load, memory, free space and the power supply.",
    "network": "Watching the frame\u2019s own link to the house, and mending it when it breaks.",
    "logging": "Where log output goes.",
    "motion": "The motion sensor that puts the screen to sleep and wakes it "
              "again.",
    "video_proxy": "Keeping videos inside what a Raspberry Pi 4 can play "
                   "smoothly.",
    "overlay": "The weather caption and its idle-countdown dot grid.",
    "calendar": "The upper-left calendar widget: today's date and a small "
                "month grid.",
    "hindi_calendar": "The Hindi wall-calendar page (tithi, Vikram Samvat, "
                      "festivals in Hindi), shown instead of the English "
                      "calendar when the Calendar style is Hindi.",
    "clock": "A custom-drawn clock with its own translucent panel.",
    "status": "A small status strip -- outdoor sensor link, and more to come.",
    "facetile": "A clock-face tile -- the same faces as the Acton screen, "
                "each adjustable on its own.",
    "nowplaying": "A tile with the cover art and track of whatever Music "
                  "Assistant is playing; shown only while music plays.",
    "brand": "The small animated maker's mark in a corner of the screen.",
    "appearance": "How this web page itself looks -- font and accent colour.",
}

SECTION_LABELS = {
    "display": "Screen",
    "slideshow": "Slideshow",
    "viewer": "Picture and captions",
    "library": "Library",
    "sync": "Syncthing",
    "geo": "Place names",
    "mqtt": "MQTT and Home Assistant",
    "http": "Web interface",
    "input": "Buttons, keyboard and touch",
    "power": "Screen on and off",
    "health": "Health and temperature",
    "network": "Network watchdog",
    "logging": "Logging",
    "motion": "Motion and screen sleep",
    "video_proxy": "Video proxy",
    "overlay": "Weather caption and dots",
    "calendar": "Calendar widget",
    "hindi_calendar": "Hindi calendar",
    "clock": "Clock widget",
    "status": "Status strip",
    "nowplaying": "Now playing tile",
    "facetile": "Clock face tile",
    "brand": "Brand mark",
    "appearance": "Appearance",
}

# --------------------------------------------------------------------------
# What the type cannot say
# --------------------------------------------------------------------------

NOTES = {
    "display.backend": "`auto` uses the screen if there is one, otherwise renders offscreen.",
    "display.rotate": "0 or 180. For a quarter turn rotate in the kernel (`video=HDMI-A-1:1080x1920M@60,rotate=90`) so the Pi reports a portrait mode.",
    "display.device": "`/dev/dri/card1`. Empty takes the first card with a connected output.",
    "display.connector": "`HDMI-A-1`, `HDMI-A-2`, `DSI-1`… Empty takes the first connected output.",
    "display.mode": "`3840x2160@30`, `1920x1080`. Empty takes the mode the screen says it prefers, which is almost always right — name one when it is not: a 4K television asks for 2160p60, which a Pi 4 cannot drive without `hdmi_enable_4kp60` in `config.txt`. `picframe3 doctor` lists what this screen offers.",
    "display.vsync": "Page-flip on the vertical blank. Turning it off tears; it exists for debugging.",
    "display.fps_limit": "Only applies while something is animating; a still picture draws no frames.",
    "display.background": "Red, green, blue, alpha, each 0–1. Shown around a picture that does not fill the screen.",
    "display.brightness": "0–1, applied in the shader and to the backlight if there is one.",
    "slideshow.interval": "Seconds each picture stays on screen.",
    "slideshow.transition": "Any name from `picframe3 transitions`, or `random`.",
    "slideshow.transition_time": "Seconds the change from one picture to the next takes.",
    "slideshow.transition_choices": "Which transitions `transition: random` may draw from. None ticked means the standard pool.",
    "slideshow.order": "`shuffle` gives every picture exactly one turn per round, in a fresh random order each round, and keeps the round in the index — so reboots, rescans and newly copied photographs cannot rob the pictures still waiting. `random` has no memory and may repeat. The order last picked on the web page or in Home Assistant is kept through a restart, even if it was never saved; this value is where a new frame starts, and editing it by hand overrides the remembered choice.",
    "slideshow.recent_days": "Pictures newer than this are shown first in each shuffle round.",
    "slideshow.reshuffle_after": "Complete passes over the library before the order is shuffled again.",
    "slideshow.portrait_pairs": "Two upright photographs side by side on a landscape screen, each with its own caption.",
    "slideshow.shuffle": "Kept only so a migrated picframe configuration still loads. It is ignored: `order` alone decides.",
    "slideshow.paused": "Whether the frame starts paused.",
    "slideshow.video_loop": "Repeat a short video until the picture interval is up, instead of moving on when it ends.",
    "slideshow.video_mute": "Videos are silent by default; a frame on a shelf that suddenly talks is startling.",
    "slideshow.video_max_seconds": "Cut every video off after this many seconds. 0 plays each one to the end, however long it is \u2014 a video is never cut short by the picture interval.",
    "slideshow.video_engine": "`gstreamer` decodes into the frame's own renderer, so crossfades, Ken Burns and overlays keep working over video \u2014 but every frame costs a Python-side copy and a GL upload, which on some boards is slow enough to be visibly choppy regardless of resolution. `vlc` hands the whole screen to VLC's own direct-to-display output for the clip, which is smooth at any resolution but blanks out every overlay and transition for as long as the clip plays: no crossfade in or out, no clock or weather line, no Ken Burns. Needs `cvlc` or `vlc` installed, and falls back to `gstreamer` on its own if that is missing or the display backend cannot hand off control.",
    "slideshow.kenburns": "Slow pan and zoom across each picture.",
    "slideshow.kenburns_zoom": "How far in the pan starts, e.g. 1.12 = 12% larger than the screen.",
    "viewer.fit": "How a picture is placed on the screen. `auto` decides by shape and is what most frames want.",
    "viewer.fit_choices": "What `fit: auto` may do with a picture whose shape does not match the panel. Several means \"pick one of these\", chosen from the file path so a given photograph always looks the same. A picture that already matches the panel is shown edge to edge regardless, because that crops nothing.",
    "viewer.blur_amount": "Radius of the blurred backdrop behind a letterboxed picture.",
    "viewer.blur_zoom": "How far the blurred backdrop is enlarged, so its edges are off screen.",
    "viewer.blur_dim": "0 = black edges, 1 = the blurred copy at full strength.",
    "viewer.upscale_limit": "Beyond this the frame blur-fills rather than enlarging a small picture.",
    "viewer.shrink_oversized": "What happens to a picture past that size. On, the frame opens it once in a separate process and keeps a screen-sized copy in its cache, so the photograph is shown from then on; the original is never moved, changed or deleted. Off leaves such a picture out of the slideshow.",
    "viewer.max_decode_megapixels": "The largest picture the frame will open. A photograph from a camera or a phone is scaled down while it is decoded and never reaches this; a huge PNG or TIFF scan cannot be, and would take the frame down with it, so past this size it is skipped and the log says so. 0 turns the limit off.",
    "viewer.mat_style": "Tick several and each picture gets one of them. `polaroid` deliberately sits the print high with a deep lower margin; if pictures look badly centred, this style is usually why.",
    "viewer.mat_tolerance": "How different the picture and screen shapes must be before `auto` mats. `-1` always mats.",
    "viewer.mat_outer_color": "Red, green, blue, 0–255. Empty derives the colour from the photograph.",
    "viewer.mat_inner_color": "Red, green, blue, 0–255. Empty is a darker shade of the outer mat.",
    "viewer.mat_outer_border": "Width of the board, in pixels at 1080p, scaled to your panel.",
    "viewer.mat_inner_border": "Width of the inner mat, for the double styles.",
    "viewer.mat_texture": "Paper grain on the outer board — picframe's own board scan.",
    "viewer.mat_inner_texture": "Usually off: smooth card against the textured board.",
    "viewer.mat_auto_inner_color": "Off makes the inner mat a darker shade of the outer instead of its own colour from the photograph.",
    "viewer.mat_bevel_width": "The chamfered cut of the opening, in pixels at 1080p, for the `*_bevel` styles.",
    "viewer.font": "Path to a .ttf. Empty finds DejaVu, Noto or Liberation.",
    "viewer.show_text": "What is written over the picture, in the order it is written.",
    "viewer.text_separator": "Written between the caption elements.",
    "viewer.text_size": "Caption type size, in pixels at 1080p.",
    "viewer.text_seconds": "How long the caption stays up after each change. 0 writes nothing by itself — the caption then appears only when you ask for it.",
    "viewer.peek_seconds": "How long the caption stays up when you *ask* for it — the Home Assistant button, the `i` key — rather than the seconds it gets by itself. A deliberate look wants longer than a glance.",
    "viewer.text_justify": "Left, centred or right. A pair of portraits always centres each caption under its own picture.",
    "viewer.text_opacity": "0–1.",
    "viewer.text_margin_x": "Gap from the side of the screen to the caption.",
    "viewer.text_margin_y": "Gap above and below the caption inside its band.",
    "viewer.pair_text_bottom_margin": "Lift a portrait pair's caption band this many pixels clear of the very bottom of the screen. A pair's captions always span the full width at the bottom (text_position does not apply to them), which can land on top of anything else anchored to the bottom edge — a weather or status overlay from a companion script, say. The default clears the weather panel at 1080p; 0 leaves it flush with the edge.",
    "viewer.text_scrim": "Darkening behind the caption so it stays legible over a bright picture. 0–1.",
    "viewer.text_panel_opacity": "A rounded panel behind the caption text, sized to the text itself rather than the full width (unlike the darkening above) — the same look the calendar/clock/status overlay widgets have. 0 (default) draws no panel; the two can be used together.",
    "viewer.text_panel_color": "Red, green, blue, 0–255.",
    "viewer.text_panel_padding_x": "Gap, in pixels, between the caption text and the panel's left/right edge. Only matters when text_panel_opacity > 0.",
    "viewer.text_panel_padding_y": "Gap, in pixels, between the caption text and the panel's top/bottom edge. Set separately from the horizontal gap since a caption is usually wide and short. Only matters when text_panel_opacity > 0.",
    "viewer.text_panel_min_width_pct": "Stretches the panel to at least this percent of the screen's width when the text is narrower — the text stays aligned inside per text_justify, only the panel widens. 0 leaves it hugging the text. Only matters when text_panel_opacity > 0.",
    "viewer.text_panel_border_color": "Red, green, blue, 0–255. A stroked outline around the caption panel. Only matters when text_panel_opacity > 0.",
    "viewer.text_panel_border_width": "Outline thickness in pixels. 0 (default) draws no outline.",
    "viewer.text_panel_border_opacity": "0–1. Only matters when text_panel_border_width > 0.",
    "viewer.text_panel_corner_radius": "How rounded the panel's corners are, in pixels. -1 is the automatic rounding (about a quarter of the panel's shorter side, up to 60); 0 is a sharp rectangle.",
    "viewer.text_color": "Red, green, blue, 0–255. The caption text itself.",
    "viewer.text_font_family": "A font from the library for the caption alone, instead of the frame-wide font above. Empty inherits it.",
    "viewer.text_position": "\"\" keeps the caption where it has always been: a full-width band at the bottom. One of TL/TC/TR/BL/BC/BR (same scheme as the clock) puts it in a corner instead — only for a single caption, not a portrait pair's two side-by-side ones, which always keep the full-width bottom band.",
    "viewer.text_offset_pct": "Inset from the corner, percent of screen width/height — [x, y]. Only matters when text_position is set.",
    "viewer.date_format": "strftime: `%-d %B %Y` is \"7 September 2026\", `%d.%m.%Y` is \"07.09.2026\".",
    "viewer.locale": "Which language month and day names come out in: `de_DE.UTF-8`, `fr_FR.UTF-8`. Empty uses the system's own, which under systemd is usually English whatever the Pi is set to. A language has to be built on the Pi before it works, and only the one chosen here is built: the installer does it, or `picframe3 setup --yes` after choosing a new one here. `doctor` says whether it is. Only the dates change — the system, the installer and this page stay in English.",
    "viewer.show_clock": "A large clock over the picture.",
    "viewer.clock_format": "strftime: `%H:%M` or `%-I:%M %p`.",
    "viewer.clock_size": "Type size, in pixels at 1080p. Also sets the size of the weather/sensor line drawn over the picture (temperature, humidity, AQI, etc.), which scales off this same value even when viewer.show_clock itself is off.",
    "viewer.clock_position": "Top or bottom, left, centre or right.",
    "viewer.clock_opacity": "0–1.",
    "viewer.clock_offset_pct": "How far in from the corner, as a percentage of the screen: across, then down.",
    "viewer.clock_extra_file": "If this file exists its contents are written under the time, much smaller — a weather line, a countdown, anything that writes to it.",
    "viewer.overlay_image": "If this PNG exists it is drawn over the picture, under the caption. A hook for anything.",
    "viewer.no_files_img": "Shown when there is nothing to show. Empty is the picture that ships with the frame; a path is your own; `none` draws a plain screen naming the folders it looked in.",
    "library.picture_folders": "One per line. `~` is your home directory.",
    "library.database": "The index. Moving it starts an empty library.",
    "library.follow_links": "Follow symbolic links while scanning.",
    "library.include_videos": "Index video files as well as photographs.",
    "library.min_video_seconds": "Leave out videos shorter than this many seconds. An iPhone Live Photo is a 1–3 second clip kept beside its still picture, and a frame full of them plays one flicker after another. 5 skips those and keeps real videos. Nothing is deleted: the short clips stay on the disk and in the library, they just are not shown. 0 plays every video; a video whose length could not be read is kept.",
    "library.ignore_hidden": "Skip dot-files and dot-folders.",
    "library.exclude": "Folder names to skip anywhere in the tree.",
    "library.watch": "inotify: new photographs appear within seconds.",
    "library.rescan_interval": "Full walk as a backstop behind inotify, in seconds. 0 disables it.",
    "library.scan_on_start": "Index at startup. Off is faster to start but new files wait for the watch.",
    "library.deleted_folder": "Where “Remove” moves a picture. Every removal is written to removals.jsonl in this folder — when it went, where it came from, and what it was. A removed picture also stays out of the slideshow if the file turns up again, under any name, from a sync or a backup; the Removed tab says when that has happened and is where you let it back in. That tab reads the journal, can put a picture back, and can empty the trash: that deletes the files and keeps the lines about them.",
    "library.edit_backup_folder": "Where the library grid's rotate/crop editor keeps a picture's original the moment before its first edit, so “Undo edit” has something to put back. Edited again without undoing in between, no second backup is made -- there is nowhere further back than the original.",
    "library.subfolder": "Show only pictures whose path contains this. Pick one of your folders, or type any part of a path. Empty shows everything.",
    "library.prune_max_fraction": "How much of the index one scan may drop, as a fraction. A picture folder on a stick or a share is briefly absent now and then, and every file under it then looks deleted — this is what stops that from throwing away the play history and the place names. 0 removes the safeguard.",
    "sync.enabled": "Run Syncthing on this frame. Switching it on installs it if it is missing and starts it with the Pi; switching it off stops it and leaves the folder, the pairings and the photographs exactly where they are.",
    "sync.folder_path": "The folder Syncthing keeps in step. Empty means your first picture folder, which is almost always the right answer.",
    "sync.folder_label": "What this folder is called on your phone and your Mac.",
    "sync.folder_id": "The id the two sides agree on. Changing it afterwards means pairing the folder again, so leave it alone unless you have a reason.",
    "sync.folder_type": "**Send & receive** is two-way: photographs arrive, and what the frame does to them travels back \u2014 including a removal. **Receive only** takes photographs and never sends a change of its own, so Remove on the frame stays on the frame. **Send only** is the frame handing pictures out and taking none.",
    "sync.versioning_days": "Days Syncthing keeps its own copy of anything deleted or overwritten in that folder \u2014 the safety net under a two-way folder. 0 switches the trash can off.",
    "sync.gui_lan": "Syncthing listens on the frame itself out of the box, which on a Pi with no browser means nobody can open its page. On makes it reachable from your own network, the way the frame\u2019s own page is \u2014 and, like it, with no password in front of it.",
    "sync.gui_port": "The port Syncthing\u2019s own page is served on. 8384 unless something else on the frame already wants it.",
    "geo.enabled": "Reverse-geocode GPS coordinates into place names.",
    "geo.contact": "**Required when enabled.** Nominatim's usage policy needs a way to reach you.",
    "geo.language": "Two-letter code: the language place names come back in.",
    "geo.cache": "Nominatim's replies, kept forever. Re-wording place names never costs a request.",
    "geo.detail": "How much of an address a caption shows. Changing it rewrites the names already in the index, from the cache.",
    "geo.suppress": "Place names never to show — your own country, say.",
    "geo.key_order": "Used when **How much of the address** is set to Custom. **One tier per line**, and within a line the keys you would accept for that tier, best first — the first one this particular address actually has is the one written, and the rest of the line is skipped. That is what makes a single setting behave the same in France and in Germany: a French hamlet comes back as `village`, a German one as `isolated_dwelling`, and a line reading `village, isolated_dwelling, town` catches both.",
    "mqtt.enabled": "Announce the frame to Home Assistant and accept commands.",
    "mqtt.host": "Your broker. Home Assistant's built-in Mosquitto is usually the Home Assistant host itself.",
    "mqtt.port": "1883 plain, 8883 with TLS.",
    "mqtt.username": "Leave empty for an open broker.",
    "mqtt.password": "Stored in the config file in plain text, so keep that file to yourself.",
    "mqtt.tls_ca": "Path to a CA certificate; use port 8883 with it.",
    "mqtt.tls_insecure": "Skip certificate verification. For a self-signed broker on your own LAN.",
    "mqtt.device_id": "Identifies this frame. Change it if you have two.",
    "mqtt.device_name": "What Home Assistant calls the device.",
    "mqtt.discovery_prefix": "`homeassistant` unless you changed it there.",
    "mqtt.topic_prefix": "The frame publishes under `<prefix>/<device_id>/…`.",
    "mqtt.publish_interval": "Heartbeat, in seconds. State is also published the moment anything changes.",
    "mqtt.publish_image": "Send the picture itself to Home Assistant, so a dashboard can show what is on the frame. The photograph, not the screen \u2014 it is there even while the display is off.",
    "mqtt.image_width": "Longest edge of that picture, in pixels. 1280 looks right on a dashboard and on a phone; larger costs more on every change.",
    "mqtt.image_quality": "JPEG quality for it, 1\u2013100.",
    "http.enabled": "This web interface and the REST API.",
    "http.host": "`0.0.0.0` listens on every network; `127.0.0.1` only on the frame itself.",
    "http.port": "The port this page is served on.",
    "http.auth_user": "Set this and the password to require a login.",
    "http.auth_password": "Only used when a user name is set.",
    "http.allow_delete": "Let the Remove button — and Home Assistant's *Remove current picture* — move pictures out of the library. Off refuses both, and a picture can then only be removed at the frame itself, with a button or a key. Nothing is ever unlinked either way: “remove” means moved to the deleted folder, and the Removed tab can put it back.",
    "http.allowed_hosts": "Extra names this frame answers to. It already answers to `localhost`, to its own hostname and to any address on your own network; add a name here only if you reach it through a reverse proxy or an unusual local domain. A request arriving under some other name is refused, which is what stops a web page from using your browser as a way in.",
    "http.cors_origins": "Named sites that may call this API from a browser, e.g. `https://ha.example.com`. Anything listed here can do everything this page can do — skip pictures, change settings, remove photographs — on behalf of anyone who visits it while on your network. Leave it empty unless you are embedding the API somewhere. `*` is refused: it would grant that to every site on the web.",
    "http.tls_cert": "Path to a PEM certificate. Both this and tls_key must be set to turn https:// on — `picframe3 enable-https` writes a self-signed pair here for you. Either blank falls back to plain http://.",
    "http.tls_key": "Path to the matching PEM private key. Both this and tls_cert must be set to turn https:// on.",
    "appearance.font": "A CSS font-family value, e.g. `Arial, sans-serif` or `Georgia, serif`. Blank keeps the page's own built-in typeface.",
    "appearance.accent_color": "Red, green, blue, 0–255 — replaces the colour used for links, buttons and highlights across the page. Empty keeps the built-in accent.",
    "input.keyboard": "A keyboard plugged into the Pi, read straight from evdev.",
    "input.touch": "A touchscreen: tap right half for next, left for previous.",
    "input.mouse": "Off by default; a stray mouse should not skip pictures.",
    "input.gpio_buttons": "BCM pin numbers, e.g. `{\"next\": 17, \"pause\": 27}`.",
    "input.gpio_pull_up": "Buttons wired to ground, which is the usual way.",
    "input.wake_on_input": "Any button press turns the screen back on.",
    "input.keymap": "evdev key names per action, e.g. `KEY_RIGHT`.",
    "power.enabled": "Named `enabled`, not `on`: YAML reads a bare `on:` key as a boolean.",
    "power.schedule": "`{\"all\": [\"22:30-07:00\"]}` — ranges may cross midnight, and weekday names work in place of `all`.",
    "power.dim_schedule": "`{\"19:00-22:30\": 0.45}` — brightness, not on/off.",
    "network.enabled": "Check every so often that the frame can still reach the house, and say so in Home Assistant.",
    "network.target": "Empty means your router, found automatically. Never put an address on the internet here — the frame would mend a link that is not broken.",
    "network.interface": "Empty means whichever interface the frame actually uses.",
    "network.failures": "Three checks a minute apart is several minutes of real silence, not one lost packet.",
    "network.repair": "Off watches and reports but never touches the connection.",
    "network.interval": "Seconds between checks. A minute is plenty \u2014 the frame is looking for an outage, not measuring latency.",
    "network.attempts": "Ping runs per check. One lost packet is not an outage; needing all of them to fail is what makes a failed check mean something.",
    "network.timeout": "How long to wait for a reply before that run counts as lost.",
    "network.settle": "After mending, wait this long before checking again \u2014 a link that has just come back needs a moment to finish coming back.",
    "network.cooldown": "The safety catch: however bad it looks, never mend more than once in this window.",
    "health.enabled": "Measure the Pi’s temperature, load, memory and free space, and report them to Home Assistant and this page.",
    "health.interval": "Seconds between readings. Taken on a background thread, so it never interrupts a transition.",
    "health.disk_path": "Which disk the free-space reading is about. Empty means your first picture folder — the one that actually fills up.",
    "logging.level": "DEBUG · INFO · WARNING · ERROR",
    "logging.file": "Empty logs to the journal only.",
    "logging.journald": "Log through systemd, so `journalctl -u picframe3@pi` works.",
    "motion.idle_timeout": "Seconds with no detected motion before the screen is put to sleep. The weather caption's dot grid counts down this same span, so the two always agree.",
    "video_proxy.enabled": "Off leaves every video exactly as it is. Any proxy already made by this watcher is left alone either way.",
    "video_proxy.long_side_max": "The longer edge of the box a video must fit inside, in pixels. A clip already smaller than the box is left untouched.",
    "video_proxy.short_side_max": "The shorter edge of that same box — together with the longer edge above, this is one box, whichever way a clip is oriented (e.g. 1920×1080 for a landscape clip, 1080×1920 for a portrait one).",
    "video_proxy.video_bitrate": "Target video bitrate passed straight to ffmpeg, e.g. `8M`.",
    "video_proxy.audio_bitrate": "Target audio bitrate passed straight to ffmpeg, e.g. `160k`.",
    "video_proxy.scan_interval": "Seconds between sweeps of the picture library looking for a new or oversized video.",
    "overlay.dot_count": "Dots in the idle-countdown grid, arranged as a square — use a perfect square (4, 9, 16, 25…). 16 draws a 4×4 grid.",
    "overlay.gap_to_text": "Gap, in pixels, between the dot grid and the weather caption text it sits beside.",
    "overlay.font_size": "Type size of the weather line in pixels at 1080p. 0 keeps the automatic size (34% of the frame's clock size). The high/low line under it scales off this size too.",
    "overlay.show_minmax": "Show today's highest and lowest outdoor temperature so far in a smaller line under the weather line. Measured by the outdoor sensor (OpenWeather when the sensor is silent) and reset at midnight.",
    "overlay.minmax_size_pct": "Size of the high/low line as a percentage of the weather line's text size.",
    "overlay.minmax_font_family": "A font from the library for the high/low line alone. Empty uses the same font as the weather line.",
    "overlay.minmax_style": "Where today's high and low go: a smaller line below the weather line, or as a fraction (Max over a thin rule over Min) as tall as the weather text, after AQI. In fraction style the size is chosen automatically to fit, and the font and alignment settings still apply; the size percentage and the gap do not.",
    "overlay.minmax_gap": "Space in pixels from the bottom of the weather text to the top of the high/low text under it. 0 makes them touch; measured on the letters themselves.",
    "overlay.minmax_align": "Where the high/low line sits under the weather line: left, centre or right of the text.",
    "overlay.avoid_overlap": "Keep the overlay widgets (calendar, clock, status strip, now playing, clock-face tile, weather line) from covering each other. A widget in the top half of the screen is pushed down, one in the bottom half is pushed up, so when the weather panel grows the clock above it rides higher. The weather line stays put. Off draws each widget exactly where its own position says.",
    "overlay.avoid_gap": "Space in pixels kept clear between widgets that have been moved apart.",
    "overlay.filled_alpha": "Opacity (0–255) of a dot that still represents time left before the screen sleeps.",
    "overlay.unfilled_alpha": "Opacity (0–255) of a dot already counted down.",
    "overlay.background_color": "Red, green, blue, 0–255. The panel drawn behind the weather caption and its dot grid together — the same look the calendar/clock/status widgets have.",
    "overlay.background_opacity": "0 (no panel at all — the original drop-shadowed text, no box) – 1 (solid panel).",
    "overlay.background_padding": "Gap, in pixels, between the caption text/dot grid and the panel's own edge. Only matters when background_opacity > 0.",
    "overlay.font_family": "A font from the library for this widget alone, instead of the frame-wide font. Empty inherits it.",
    "overlay.border_color": "Red, green, blue, 0–255. A stroked outline around the panel.",
    "overlay.border_width": "Outline thickness in pixels. 0 (default) draws no outline.",
    "overlay.border_opacity": "0–1. Only matters when border_width > 0.",
    "overlay.corner_radius": "How rounded the panel's corners are, in pixels. -1 is the automatic rounding (about a quarter of the panel's shorter side, up to 60); 0 is a sharp rectangle.",
    "overlay.align": "Left, centre or right justification of the caption+dot-grid block within its own panel. Only visible once min_width_pct stretches the panel beyond the content's own width, and only when background_opacity > 0.",
    "overlay.min_width_pct": "Stretches the panel to at least this percent of the screen's width when the content is narrower. 0 leaves it hugging the content. Only matters when background_opacity > 0.",
    "calendar.enabled": "Off removes the widget entirely.",
    "calendar.style": "Which calendar to show: the English one, or the Hindi panchang page (set up in the Hindi calendar section). Only one is drawn at a time; Enabled switches either off.",
    "calendar.offset_pct": "Inset from the top-left corner, percent of screen width/height — [x, y].",
    "calendar.size": "Size of the “today” line (e.g. “Saturday, 17 October”), in real screen pixels (drawn directly at your screen's own resolution, not through PicFrame3's scaled renderer).",
    "calendar.grid_size": "Size of the month grid's day numbers and weekday-header row (M T W T F S S), in real screen pixels — independent of the “today” line size above.",
    "calendar.grid_row_gap": "Extra vertical space (px) between every row of the grid — between the weekday-header row and the first week, and between each week after that. 0 packs the rows at their natural height.",
    "calendar.square_padding": "How many pixels smaller the “today” highlight square is than its grid cell, per side. 0 fills the cell edge to edge; a larger number leaves a visible gap around the mark.",
    "calendar.text_color": "Red, green, blue, 0–255. The date text, weekday headers and day numbers.",
    "calendar.text_opacity": "0–1.",
    "calendar.background_color": "Red, green, blue, 0–255. The panel drawn behind the whole widget, so the text stays legible over a busy photograph.",
    "calendar.background_opacity": "0 (no panel at all — text floats directly over the picture) – 1 (solid panel).",
    "calendar.holiday_color": "Colour of Sundays, holiday dates and the holiday list below the grid — picked from a fixed palette rather than mixed by hand.",
    "calendar.show_restricted": "Also show the optional (restricted) holidays: their dates in the grid and a line for each below it. Off shows only the closed holidays.",
    "calendar.restricted_color": "Colour of the optional (restricted) holidays, from the same palette as the holiday colour. Keep it different so the two kinds read apart.",
    "calendar.font_family": "A font from the library for this widget alone, instead of the frame-wide font. Empty inherits it.",
    "calendar.border_color": "Red, green, blue, 0–255. A stroked outline around the whole widget's panel.",
    "calendar.border_width": "Outline thickness in pixels. 0 (default) draws no outline.",
    "calendar.border_opacity": "0–1. Only matters when border_width > 0.",
    "calendar.corner_radius": "How rounded the panel's corners are, in pixels. -1 is the automatic rounding (about a quarter of the panel's shorter side, up to 60); 0 is a sharp rectangle.",
    "calendar.divider_width": "Thickness, in pixels, of a line separating the “today” line from the month grid below it. 0 (default) draws none.",
    "calendar.divider_color": "Red, green, blue, 0–255.",
    "calendar.divider_opacity": "0–1. Only matters when divider_width > 0.",
    "calendar.grid_align_h": "Where a day number sits across its own cell: left, centre or right.",
    "calendar.grid_align_v": "Where a day number sits within its own cell: top, centre or bottom.",
    "calendar.today_fill_color": "Red, green, blue, 0–255. The “today” highlight square's own fill, independent of the text colour above.",
    "calendar.today_fill_opacity": "0–1.",
    "calendar.today_border_color": "Red, green, blue, 0–255. A stroked outline around the “today” square alone, separate from the whole widget's own border above.",
    "calendar.today_border_width": "Outline thickness in pixels. 0 (default) draws no outline.",
    "calendar.today_border_opacity": "0–1. Only matters when today_border_width > 0.",
    "calendar.holiday_align": "Left, centre or right justification of the “D: Festival Name” lines below the grid, within the widget's own full width.",
    "hindi_calendar.offset_pct": "Inset from the top-left corner, percent of screen width/height — [x, y].",
    "hindi_calendar.cell_width": "Width of one day cell in real screen pixels. The numerals, tithi text and title all scale with it, so this alone makes the whole page bigger or smaller (a month is 7 cells wide).",
    "hindi_calendar.text_color": "Red, green, blue, 0–255. Day numbers, tithis and the title.",
    "hindi_calendar.text_opacity": "0–1.",
    "hindi_calendar.background_color": "Red, green, blue, 0–255. The panel behind the page.",
    "hindi_calendar.background_opacity": "0 (no panel) – 1 (solid panel).",
    "hindi_calendar.holiday_color": "Colour of Sundays, closed (gazetted) holidays and their lines in the list.",
    "hindi_calendar.show_restricted": "Also show the optional (restricted) holidays.",
    "hindi_calendar.restricted_color": "Colour of the optional holidays. Keep it different from the holiday colour.",
    "hindi_calendar.show_tithi": "Print the tithi (lunar day, with शुक्ल/कृष्ण paksha) under every date. Off leaves just the numerals and festivals.",
    "hindi_calendar.show_list": "Show the festival list under the grid.",
    "hindi_calendar.font_family": "Path of a Devanagari font file (.ttf/.otf) to use instead of the one found on the system. Empty picks Noto Sans Devanagari, Mukta or Lohit automatically.",
    "hindi_calendar.border_color": "Red, green, blue, 0–255. Outline around the panel.",
    "hindi_calendar.border_width": "Outline thickness in pixels. 0 (default) draws none.",
    "hindi_calendar.border_opacity": "0–1. Only matters when the outline width is above 0.",
    "hindi_calendar.corner_radius": "How rounded the panel's corners are, in pixels. -1 is the automatic rounding (about a quarter of the panel's shorter side, up to 60); 0 is a sharp rectangle.",
    "hindi_calendar.today_fill_color": "Red, green, blue, 0–255. Fill of the “today” highlight.",
    "hindi_calendar.today_fill_opacity": "0–1.",
    "clock.enabled": "Off removes the widget entirely. Turn off viewer.show_clock too if it's on, so you don't get two clocks.",
    "clock.position": "Which corner it's inset from.",
    "clock.offset_pct": "Inset from that corner, percent of screen width/height — [x, y].",
    "clock.size": "Size of the time text, in real screen pixels.",
    "clock.format_24h": "On: 24-hour (“14:07”). Off: 12-hour (“2:07 PM”).",
    "clock.text_color": "Red, green, blue, 0–255.",
    "clock.text_opacity": "0–1.",
    "clock.background_color": "Red, green, blue, 0–255. The panel drawn behind the time text.",
    "clock.background_opacity": "0 (no panel at all) – 1 (solid panel).",
    "clock.panel_padding_x": "Gap, in pixels, between the time text and the panel's left/right edge. Only matters when background_opacity > 0.",
    "clock.panel_padding_y": "Gap, in pixels, between the time text and the panel's top/bottom edge. Set separately from the horizontal gap, since the clock's text is wide but only one line tall. Only matters when background_opacity > 0.",
    "clock.font_family": "A font from the library for this widget alone, instead of the frame-wide font. Empty inherits it.",
    "clock.border_color": "Red, green, blue, 0–255. A stroked outline around the panel.",
    "clock.border_width": "Outline thickness in pixels. 0 (default) draws no outline.",
    "clock.border_opacity": "0–1. Only matters when border_width > 0.",
    "clock.corner_radius": "How rounded the panel's corners are, in pixels. -1 is the automatic rounding (about a quarter of the panel's shorter side, up to 60); 0 is a sharp rectangle.",
    "clock.align": "Left, centre or right justification of the time text within its own panel. Only visible once min_width_pct stretches the panel beyond the text's own width.",
    "clock.min_width_pct": "Stretches the panel to at least this percent of the screen's width when the time text is narrower. 0 leaves it hugging the text.",
    "facetile.enabled": 'Off removes the tile entirely.',
    "facetile.face": 'Which clock face. The settings page shows them as thumbnails; the faces are the same ones the Acton screen has.',
    "facetile.position": "Which corner it's inset from.",
    "facetile.offset_pct": 'Inset from that corner, percent of screen width/height — [x, y].',
    "facetile.size": 'Width of the tile in real screen pixels; the height follows (square, or 3:2 for Banner).',
    "facetile.format_24h": 'On shows 24-hour time on the dial text; off shows 12-hour.',
    "facetile.custom_colors": "On uses the colours below instead of the face's own palette; off leaves each face looking as designed.",
    "facetile.text_color": 'Red, green, blue, 0–255. Text, numerals and hands. Only used with Use my colours.',
    "facetile.accent_color": 'Red, green, blue, 0–255. Seconds hand and highlights. Only used with Use my colours.',
    "facetile.background_color": "Red, green, blue, 0–255. The tile's own background. Only used with Use my colours.",
    "facetile.background_opacity": '0–1. How see-through the whole tile is; 1 is solid.',
    "facetile.update_seconds": 'How often the tile is redrawn, in seconds. 1 keeps a seconds hand moving smoothly; a larger number saves the Pi some work. Faces with no seconds hand redraw once a minute whatever this says.',
    "facetile.brightness": 'Dims the face, in percent. 100 is as designed.',
    "facetile.corner_radius_pct": "Rounded corners, as a percent of the tile's height. 0 is square.",
    "facetile.font_family": "A font from the library for this tile's text, instead of the face's own. Empty keeps the face's font.",
    "facetile.border_color": 'Red, green, blue, 0–255. A stroked outline around the tile.',
    "facetile.border_width": 'Outline thickness in pixels. 0 (default) draws no outline.',
    "facetile.border_opacity": '0–1. Only matters when border_width > 0.',
    "facetile.analog_thickness": 'Hand weight on the analogue dials, in percent.',
    "facetile.analog_markings": 'Tick marks on the analogue dials.',
    "facetile.analog_numerals": 'Show 12, 3, 6 and 9 on the analogue dials.',
    "facetile.banner_text": "The Banner face's lettering. A new line makes a new line of text.",
    "facetile.banner_font": 'Banner lettering font: auto picks Amplify if installed, otherwise a cursive; or type any installed font family.',
    "facetile.banner_size": 'Banner lettering size, in percent of the largest that fits.',
    "facetile.banner_color": "Red, green, blue, 0–255. The Banner lettering's gold.",
    "nowplaying.enabled": 'Off removes the tile entirely.',
    "nowplaying.position": "Which corner it's inset from.",
    "nowplaying.offset_pct": 'Inset from that corner, percent of screen width/height — [x, y].',
    "nowplaying.size": 'Size of the title text, in real screen pixels; artist and album are drawn smaller.',
    "nowplaying.art_size": 'Side of the square cover art, in real screen pixels.',
    "nowplaying.show_art": 'On draws the cover art beside the text; off shows the text alone.',
    "nowplaying.show_paused": 'On keeps the tile up while the music is paused (it then says Paused); off hides it as soon as playback pauses.',
    "nowplaying.max_width_pct": "Widest the text block may grow, percent of the screen's width. Longer titles are cut with an ellipsis.",
    "nowplaying.text_color": 'Red, green, blue, 0–255.',
    "nowplaying.text_opacity": '0–1.',
    "nowplaying.background_color": 'Red, green, blue, 0–255. The panel drawn behind the tile.',
    "nowplaying.background_opacity": '0 (no panel at all) – 1 (solid panel).',
    "nowplaying.font_family": 'A font from the library for this widget alone, instead of the frame-wide font. Empty inherits it.',
    "nowplaying.border_color": 'Red, green, blue, 0–255. A stroked outline around the panel.',
    "nowplaying.border_width": 'Outline thickness in pixels. 0 (default) draws no outline.',
    "nowplaying.border_opacity": '0–1. Only matters when border_width > 0.',
    "nowplaying.corner_radius": "How rounded the panel's corners are, in pixels. -1 is the automatic rounding (about a quarter of the panel's shorter side, up to 60); 0 is a sharp rectangle.",
    "status.enabled": "Off removes the strip entirely.",
    "status.position": "Which corner it's inset from.",
    "status.offset_pct": "Inset from that corner, percent of screen width/height — [x, y].",
    "status.size": "Size of the status text, in real screen pixels.",
    "status.text_color": "Red, green, blue, 0–255.",
    "status.text_opacity": "0–1.",
    "status.background_color": "Red, green, blue, 0–255. The panel drawn behind the strip.",
    "status.background_opacity": "0 (no panel at all) – 1 (solid panel).",
    "status.font_family": "A font from the library for this widget alone, instead of the frame-wide font. Empty inherits it.",
    "status.border_color": "Red, green, blue, 0–255. A stroked outline around the panel.",
    "status.border_width": "Outline thickness in pixels. 0 (default) draws no outline.",
    "status.border_opacity": "0–1. Only matters when border_width > 0.",
    "status.align": "Left, centre or right justification of the strip's rows within its own panel. Only visible once min_width_pct stretches the panel beyond the rows' own width.",
    "status.min_width_pct": "Stretches the panel to at least this percent of the screen's width when the strip is narrower. 0 leaves it hugging the content.",
    "status.corner_radius": "How rounded the panel's corners are, in pixels. 0 (default) is a sharp rectangle; 20 or so is softly rounded; -1 is the automatic rounding the other panels use.",
    "brand.enabled": "Off removes the mark entirely.",
    "brand.position": "Which corner it's inset from.",
    "brand.offset_pct": "Inset from that corner, percent of screen width/height — [x, y].",
    "brand.size": "Size of the mark, in real screen pixels (its longer side).",
    "brand.opacity": "0 (invisible) – 1 (fully opaque), applied to the whole mark.",
    "brand.animated": "On: it runs its forming/dissolving animation. Off: a plain static mark, no motion.",
    "brand.styles": "Which animations are in rotation -- one is picked at random each time the previous one finishes. There are over a hundred: five hand-made ones, one for each entrance effect (it leaves the way it arrived), and a set that arrive one way and leave another. Use Select all to turn the lot on. Empty also means every style.",
}

#: Labels where turning the field name into words is not good enough.
LABELS = {
    "fps_limit": "Frame rate limit",
    "kenburns": "Ken Burns pan and zoom",
    "kenburns_zoom": "Ken Burns starting zoom",
    "video_max_seconds": "Stop a video after (s)",
    "video_engine": "Video playback engine",
    "transition_time": "Transition length (s)",
    "interval": "Seconds per picture",
    "recent_days": "Treat photographs as new for (days)",
    "reshuffle_after": "Reshuffle after (rounds)",
    "text_seconds": "Caption stays up for (s)",
    "peek_seconds": "When asked for, stays up for (s)",
    "viewer.locale": "Language for dates",
    "max_decode_megapixels": "Largest picture to open (MP)",
    "shrink_oversized": "Shrink a too-large picture instead of skipping it",
    "display.mode": "Screen mode",
    "transition_choices": "Transitions “random” may use",
    "fit_choices": "What “auto” may do with a mismatched picture",
    "mat_style": "Mat styles",
    "show_text": "Caption elements",
    "text_separator": "Between caption elements",
    "clock_offset_pct": "Clock offset from the corner (%)",
    "clock_extra_file": "Second clock line, read from",
    "key_order": "Custom address tiers",
    "tls_ca": "TLS certificate authority",
    "tls_insecure": "Skip TLS verification",
    "mqtt.device_id": "Device ID",
    "http.auth_user": "User name",
    "http.auth_password": "Password",
    "http.allow_delete": "Remove pictures from the network",
    "http.cors_origins": "Sites allowed to call this API",
    "http.allowed_hosts": "Extra names the frame answers to",
    "http.tls_cert": "TLS certificate path",
    "http.tls_key": "TLS private key path",
    "appearance.font": "Font",
    "appearance.accent_color": "Accent colour",
    "library.prune_max_fraction": "Most of the index one scan may drop",
    "library.min_video_seconds": "Skip videos shorter than (seconds)",
    "gpio_pull_up": "GPIO pull-up",
    "gpio_buttons": "GPIO buttons",
    "journald": "Log to the journal",
    "subfolder": "Show only this subfolder",
    "sync.enabled": "Run Syncthing on the frame",
    "sync.folder_path": "Folder kept in step",
    "sync.folder_label": "Name on your other machines",
    "sync.folder_id": "Folder id",
    "sync.folder_type": "Which way photographs travel",
    "sync.versioning_days": "Keep deleted files for (days)",
    "sync.gui_lan": "Syncthing\u2019s own page on the network",
    "sync.gui_port": "Syncthing\u2019s port",
    "detail": "How much of the address",
    "suppress": "Never show these names",
    "dim_schedule": "Dimming schedule",
    "network.enabled": "Watch the connection",
    "network.target": "Ping this address",
    "network.interface": "Interface to reconnect",
    "network.interval": "Seconds between checks",
    "network.attempts": "Ping runs per check",
    "network.timeout": "Seconds to wait for a reply",
    "network.failures": "Failed checks before repairing",
    "network.repair": "Repair the connection",
    "network.cooldown": "Seconds between repairs",
    "network.settle": "Seconds to settle after a repair",
    "health.interval": "Seconds between readings",
    "health.disk_path": "Free space reported for",
    "health.enabled": "Report the Pi\u2019s health",
    "mqtt.publish_image": "Send the current picture",
    "mqtt.image_width": "Picture width sent (px)",
    "mqtt.image_quality": "Picture quality sent",
    "motion.idle_timeout": "Sleep after no motion for (s)",
    "video_proxy.long_side_max": "Longer edge limit (px)",
    "video_proxy.short_side_max": "Shorter edge limit (px)",
    "video_proxy.scan_interval": "Scan the library every (s)",
    "overlay.dot_count": "Dots in the countdown grid",
    "overlay.gap_to_text": "Gap before the caption (px)",
    "overlay.font_size": "Weather text size (px, 0 = auto)",
    "overlay.show_minmax": "Show today's high / low",
    "overlay.minmax_size_pct": "High / low text size (%)",
    "overlay.minmax_font_family": "High / low font",
    "overlay.minmax_align": "High / low alignment",
    "overlay.minmax_style": "High / low layout",
    "overlay.minmax_gap": "Gap above high / low (px)",
    "overlay.avoid_overlap": "Keep widgets from overlapping",
    "overlay.avoid_gap": "Gap between moved widgets (px)",
    "overlay.filled_alpha": "Filled-dot opacity",
    "overlay.unfilled_alpha": "Emptied-dot opacity",
    "overlay.background_color": "Background colour",
    "overlay.background_opacity": "Background opacity",
    "overlay.background_padding": "Panel padding (px)",
    "overlay.font_family": "Font",
    "overlay.border_color": "Outline colour",
    "overlay.border_width": "Outline width (px)",
    "overlay.border_opacity": "Outline opacity",
    "overlay.corner_radius": "Corner radius (px)",
    "overlay.align": "Alignment",
    "overlay.min_width_pct": "Minimum panel width (%)",
    "calendar.offset_pct": "Inset from top-left (% x, y)",
    "calendar.size": "“Today” text size (px)",
    "calendar.grid_size": "Date grid text size (px)",
    "calendar.grid_row_gap": "Date grid row spacing (px)",
    "calendar.square_padding": "Today-square padding (px)",
    "calendar.style": "Calendar style",
    "calendar.text_color": "Font colour",
    "calendar.text_opacity": "Font opacity",
    "calendar.background_color": "Background colour",
    "calendar.background_opacity": "Background opacity",
    "calendar.holiday_color": "Holiday colour",
    "calendar.show_restricted": "Show optional holidays",
    "calendar.restricted_color": "Optional holiday colour",
    "calendar.font_family": "Font",
    "calendar.border_color": "Outline colour",
    "calendar.border_width": "Outline width (px)",
    "calendar.border_opacity": "Outline opacity",
    "calendar.corner_radius": "Corner radius (px)",
    "calendar.divider_width": "Divider line width (px)",
    "calendar.divider_color": "Divider line colour",
    "calendar.divider_opacity": "Divider line opacity",
    "calendar.grid_align_h": "Day-number alignment, across",
    "calendar.grid_align_v": "Day-number alignment, down",
    "calendar.today_fill_color": "“Today” square fill",
    "calendar.today_fill_opacity": "“Today” square fill opacity",
    "calendar.today_border_color": "“Today” square outline colour",
    "calendar.today_border_width": "“Today” square outline width (px)",
    "calendar.today_border_opacity": "“Today” square outline opacity",
    "calendar.holiday_align": "Holiday list alignment",
    "hindi_calendar.offset_pct": "Inset from corner (% x, y)",
    "hindi_calendar.cell_width": "Day cell width (px)",
    "hindi_calendar.text_color": "Font colour",
    "hindi_calendar.text_opacity": "Font opacity",
    "hindi_calendar.background_color": "Background colour",
    "hindi_calendar.background_opacity": "Background opacity",
    "hindi_calendar.holiday_color": "Holiday colour",
    "hindi_calendar.show_restricted": "Show optional holidays",
    "hindi_calendar.restricted_color": "Optional holiday colour",
    "hindi_calendar.show_tithi": "Show tithi under each date",
    "hindi_calendar.show_list": "Show festival list",
    "hindi_calendar.font_family": "Devanagari font file",
    "hindi_calendar.border_color": "Outline colour",
    "hindi_calendar.border_width": "Outline width (px)",
    "hindi_calendar.border_opacity": "Outline opacity",
    "hindi_calendar.corner_radius": "Corner radius (px)",
    "hindi_calendar.today_fill_color": "“Today” fill",
    "hindi_calendar.today_fill_opacity": "“Today” fill opacity",
    "clock.position": "Corner",
    "clock.offset_pct": "Inset from corner (% x, y)",
    "clock.size": "Time text size (px)",
    "clock.format_24h": "24-hour format",
    "clock.text_color": "Font colour",
    "clock.text_opacity": "Font opacity",
    "clock.background_color": "Background colour",
    "clock.background_opacity": "Background opacity",
    "clock.panel_padding_x": "Panel padding, left/right (px)",
    "clock.panel_padding_y": "Panel padding, top/bottom (px)",
    "clock.font_family": "Font",
    "clock.border_color": "Outline colour",
    "clock.border_width": "Outline width (px)",
    "clock.border_opacity": "Outline opacity",
    "clock.corner_radius": "Corner radius (px)",
    "clock.align": "Alignment",
    "clock.min_width_pct": "Minimum panel width (%)",
    "facetile.enabled": 'Enabled',
    "facetile.face": 'Face',
    "facetile.position": 'Corner',
    "facetile.offset_pct": 'Inset from corner (% x, y)',
    "facetile.size": 'Tile width (px)',
    "facetile.format_24h": '24-hour time',
    "facetile.custom_colors": 'Use my colours',
    "facetile.text_color": 'Text colour',
    "facetile.accent_color": 'Accent colour',
    "facetile.background_color": 'Background colour',
    "facetile.background_opacity": 'Tile opacity',
    "facetile.update_seconds": 'Redraw every (seconds)',
    "facetile.brightness": 'Brightness (%)',
    "facetile.corner_radius_pct": 'Corner rounding (%)',
    "facetile.font_family": 'Font',
    "facetile.border_color": 'Outline colour',
    "facetile.border_width": 'Outline width (px)',
    "facetile.border_opacity": 'Outline opacity',
    "facetile.analog_thickness": 'Hand thickness (%)',
    "facetile.analog_markings": 'Tick marks',
    "facetile.analog_numerals": 'Show numerals',
    "facetile.banner_text": 'Banner text',
    "facetile.banner_font": 'Banner font',
    "facetile.banner_size": 'Banner size (%)',
    "facetile.banner_color": 'Banner colour',
    "nowplaying.enabled": 'Enabled',
    "nowplaying.position": 'Corner',
    "nowplaying.offset_pct": 'Inset from corner (% x, y)',
    "nowplaying.size": 'Title text size (px)',
    "nowplaying.art_size": 'Cover art size (px)',
    "nowplaying.show_art": 'Show cover art',
    "nowplaying.show_paused": 'Keep while paused',
    "nowplaying.max_width_pct": 'Maximum text width (%)',
    "nowplaying.text_color": 'Font colour',
    "nowplaying.text_opacity": 'Font opacity',
    "nowplaying.background_color": 'Background colour',
    "nowplaying.background_opacity": 'Background opacity',
    "nowplaying.font_family": 'Font',
    "nowplaying.border_color": 'Outline colour',
    "nowplaying.border_width": 'Outline width (px)',
    "nowplaying.border_opacity": 'Outline opacity',
    "nowplaying.corner_radius": "Corner radius (px)",
    "status.position": "Corner",
    "status.offset_pct": "Inset from corner (% x, y)",
    "status.size": "Status text size (px)",
    "status.text_color": "Font colour",
    "status.text_opacity": "Font opacity",
    "status.background_color": "Background colour",
    "status.background_opacity": "Background opacity",
    "status.font_family": "Font",
    "status.border_color": "Outline colour",
    "status.border_width": "Outline width (px)",
    "status.border_opacity": "Outline opacity",
    "status.align": "Alignment",
    "status.min_width_pct": "Minimum panel width (%)",
    "status.corner_radius": "Corner radius (px)",
    "brand.position": "Corner",
    "brand.offset_pct": "Inset from corner (% x, y)",
    "brand.size": "Mark size (px)",
    "brand.opacity": "Opacity",
    "brand.animated": "Animated",
    "brand.styles": "Animation styles",
}

# --------------------------------------------------------------------------
# Settings that name a file, and where a file is allowed to be
# --------------------------------------------------------------------------
# The web interface is deliberately open on the LAN, and several settings take
# a free path.  Without a check, anyone who can reach the frame can point
# ``logging.file`` at ``~/.bashrc`` or ``~/.config/systemd/user/*.service`` and
# have the frame itself write to it -- turning "can change a setting" into "can
# run code at the next login".  So the paths are confined to the places a
# picture frame legitimately keeps things.

#: Settings whose value is a filesystem path (or a list of them).
PATH_KEYS = {
    "logging.file",
    "library.database",
    "library.deleted_folder",
    "library.edit_backup_folder",
    "library.picture_folders",
    "sync.folder_path",
    "viewer.overlay_image",
    "viewer.font",
    "viewer.clock_extra_file",
    "viewer.no_files_img",
    "geo.cache",
    "mqtt.tls_ca",
    "health.disk_path",
}

#: Where those paths may point.  The home directory covers the photographs, the
#: index and the logs as the frame ships them; the mount points cover a USB
#: stick or a NAS; ``/var/lib/picframe3`` is the system-wide install's own
#: state; ``/tmp`` is scratch.  ``/dev/shm`` is here because two settings (the
#: overlay image and the second clock line) default into it -- it is a tmpfs
#: that evaporates on reboot, so nothing durable can be planted there.  The two
#: font directories are read-only to the frame's own user and are where a
#: system font actually lives, which ``viewer.font`` has always been able to
#: name.
ALLOWED_PATH_ROOTS = ("/media", "/mnt", "/srv", "/var/lib/picframe3",
                      "/tmp", "/dev/shm",
                      "/usr/share/fonts", "/usr/local/share/fonts")

#: The frame's own dot-directories under the home directory.  Hidden paths are
#: otherwise refused (see below) and these three are where the index, the
#: geocache and the config actually live, so they are named rather than
#: excepted by a rule.
STATE_DIRS = (".local/share/picframe3", ".config/picframe3", ".cache/picframe3")


def allowed_path_roots() -> tuple[str, ...]:
    """The roots, with the current user's home resolved in."""
    home = os.path.realpath(os.path.expanduser("~"))
    return (home, *(os.path.join(home, d) for d in STATE_DIRS), *ALLOWED_PATH_ROOTS)


def _within(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + os.sep)


def path_is_allowed(value: str, extra_roots: Sequence[str] = ()) -> bool:
    """Whether a single path may be written into a setting.

    ``realpath`` first, so neither ``..`` nor a symlink the caller planted
    earlier can walk out of an allowed root.  An empty value is allowed: that
    is how these settings are switched off.

    Being inside the home directory is not on its own enough, because the
    interesting targets are all *in* it: ``~/.bashrc``, ``~/.profile``,
    ``~/.config/systemd/user/anything.service``.  Every one of them is hidden,
    and nothing a picture frame legitimately reads or writes is -- except its
    own three state directories, which are listed above.  So a hidden
    component anywhere below a general root is refused.
    """
    text = str(value or "").strip()
    if not text:
        return True
    resolved = os.path.realpath(os.path.expanduser(text))
    home = os.path.realpath(os.path.expanduser("~"))
    for state in STATE_DIRS:
        if _within(resolved, os.path.join(home, state)):
            return True
    # Wherever the frame's own pictures already live counts as one of its
    # places.  A library at /photos or /data/bilder loads from the config file
    # perfectly well, and without this the owner could not re-save that same
    # value from the settings page: the page would refuse a path the frame is
    # already using, which reads as the page being broken.
    for root in extra_roots:
        if root and _within(resolved, os.path.realpath(os.path.expanduser(root))):
            return True
    for root in (home, *ALLOWED_PATH_ROOTS):
        if not _within(resolved, root):
            continue
        below = os.path.relpath(resolved, root)
        return not any(part.startswith(".") and part not in (".", "..")
                       for part in below.split(os.sep))
    return False


def config_roots(config: Any) -> tuple[str, ...]:
    """The places a particular configuration already points at.

    Passed to :func:`check_path_setting` so that a frame whose pictures live
    somewhere unusual can still have its own settings written back.
    """
    if config is None:
        return ()
    out: list[str] = []
    try:
        out.extend(config.library.picture_folders)
        out.append(os.path.dirname(os.path.expanduser(config.library.database)))
        out.append(config.library.deleted_folder)
    except AttributeError:                     # pragma: no cover - defensive
        return ()
    return tuple(p for p in out if p)


def check_path_setting(key: str, value: Any, config: Any = None) -> str | None:
    """``None`` when the setting may be written, else why it may not.

    One helper for every surface -- the HTTP API, and MQTT through the app --
    so a path the web interface refuses cannot be smuggled in over the broker.
    """
    if key not in PATH_KEYS:
        return None
    extra = config_roots(config)
    values = value if isinstance(value, (list, tuple)) else [value]
    for item in values:
        if isinstance(item, (dict, list, tuple)):
            return f"{key} takes a path, not {type(item).__name__}"
        if not path_is_allowed(item, extra):
            roots = ", ".join((*allowed_path_roots(), *extra))
            return (f"{key} may not point at {item!r}: the frame only reads "
                    f"and writes visible files under {roots}")
    return None


#: Free-text fields whose value is a secret and must never be echoed back.
#: The web interface is usually open on a home network, so ``GET /api/config``
#: returning the MQTT password in clear would be a real leak.
SECRETS = {"mqtt.password", "http.auth_password"}

#: What a secret reads as over the API.  Writing it back changes nothing, so a
#: read-modify-write of the whole configuration cannot blank a password.
REDACTED = "\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022"


def redact(data: dict) -> dict:
    """A copy of ``config.as_dict()`` with the secrets masked."""
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in data.items()}
    for dotted in SECRETS:
        section, _, name = dotted.partition(".")
        values = out.get(section)
        if isinstance(values, dict) and name in values:
            values[name] = REDACTED if values[name] else ""
    return out

#: Settings the running frame picks up at once.  Everything else is written to
#: the config file and takes effect when the frame restarts, and the page says
#: so rather than leaving the owner to wonder why nothing happened.
LIVE_SECTIONS = {"viewer", "slideshow", "geo", "power", "health", "network",
                 "sync", "motion", "video_proxy", "overlay", "calendar", "hindi_calendar",
                 "clock", "status", "nowplaying", "facetile", "appearance"}
LIVE_KEYS = {
    "display.brightness", "display.rotate", "display.background",
    "library.subfolder", "logging.level",
    # Read when the picture is published rather than when the bridge starts,
    # so changing any of them takes effect on the next picture.
    "mqtt.publish_image", "mqtt.image_width", "mqtt.image_quality",
}

def needs_restart(key: str) -> bool:
    """True when only a fresh process will pick this setting up.

    One answer, used by the running frame to decide what to put in
    ``restart_required``, by the settings page to badge the control, and by the
    reference to mark the row -- so the three can never disagree about which
    settings a restart is for.
    """
    section = key.split(".", 1)[0]
    return not (section in LIVE_SECTIONS or key in LIVE_KEYS)


#: What a number may be, where the type alone cannot say: (minimum, maximum),
#: either end None for "no bound".  These are not taste, they are the range in
#: which the frame still works -- an interval of zero is a busy loop, a Ken
#: Burns zoom below 1 is a division by zero, a negative transition time runs
#: the fade backwards.  ``Config.set`` clamps to them, so a value out of range
#: arrives as a log line rather than as a crash in the render loop.
LIMITS: dict[str, tuple[float | None, float | None]] = {
    "slideshow.interval": (1.0, 86400.0),
    "slideshow.transition_time": (0.0, 30.0),
    "slideshow.kenburns_zoom": (1.0, 3.0),
    "slideshow.recent_days": (1, None),
    "slideshow.reshuffle_after": (1, None),
    "slideshow.video_max_seconds": (0.0, None),
    "display.fps_limit": (1.0, 240.0),
    "display.brightness": (0.0, 1.0),
    "display.rotate": (0, 359),
    "viewer.text_size": (6, 512),
    "viewer.text_opacity": (0.0, 1.0),
    "viewer.text_scrim": (0.0, 1.0),
    "viewer.text_panel_opacity": (0.0, 1.0),
    "viewer.text_panel_padding_x": (0, 300),
    "viewer.text_panel_padding_y": (0, 300),
    "viewer.text_panel_min_width_pct": (0.0, 100.0),
    "viewer.text_panel_border_width": (0, 60),
    "viewer.text_panel_border_opacity": (0.0, 1.0),
    "viewer.text_panel_corner_radius": (-1, 60),
    "viewer.text_seconds": (0.0, None),
    "viewer.peek_seconds": (0.0, 3600.0),
    "viewer.clock_size": (6, 512),
    "viewer.clock_opacity": (0.0, 1.0),
    "viewer.blur_amount": (0.0, None),
    "viewer.blur_zoom": (1.0, 3.0),
    "viewer.blur_dim": (0.0, 1.0),
    "viewer.upscale_limit": (1.0, 10.0),
    "viewer.max_decode_megapixels": (0.0, 1000.0),
    "library.rescan_interval": (0.0, None),
    "library.prune_max_fraction": (0.0, 1.0),
    "library.min_video_seconds": (0.0, 60.0),
    "http.port": (1, 65535),
    "sync.gui_port": (1, 65535),
    "sync.versioning_days": (0, 3650),
    "mqtt.port": (1, 65535),
    "mqtt.publish_interval": (1.0, None),
    "mqtt.image_width": (64, 4096),
    "mqtt.image_quality": (1, 100),
    "health.interval": (5.0, None),
    "network.interval": (10.0, None),
    "network.failures": (1, None),
    "network.attempts": (1, None),
    "network.timeout": (1.0, None),
    "network.cooldown": (0.0, None),
    "network.settle": (0.0, None),
    "motion.idle_timeout": (10.0, 86400.0),
    "video_proxy.long_side_max": (320, 7680),
    "video_proxy.short_side_max": (240, 4320),
    "video_proxy.scan_interval": (30.0, None),
    "overlay.dot_count": (1, 100),
    "overlay.gap_to_text": (0, None),
    "overlay.filled_alpha": (0, 255),
    "overlay.unfilled_alpha": (0, 255),
    "overlay.background_opacity": (0.0, 1.0),
    "overlay.background_padding": (0, 200),
    "overlay.border_width": (0, 60),
    "overlay.border_opacity": (0.0, 1.0),
    "overlay.corner_radius": (-1, 60),
    "overlay.min_width_pct": (0.0, 100.0),
    "overlay.minmax_size_pct": (40, 120),
    "overlay.avoid_gap": (0, 200),
    "overlay.font_size": (0, 200),
    "overlay.minmax_gap": (-20, 100),
    "calendar.size": (6, 512),
    "calendar.grid_size": (6, 256),
    "calendar.grid_row_gap": (0, 200),
    "calendar.square_padding": (0, 40),
    "calendar.text_opacity": (0.0, 1.0),
    "calendar.background_opacity": (0.0, 1.0),
    "calendar.border_width": (0, 60),
    "calendar.border_opacity": (0.0, 1.0),
    "calendar.corner_radius": (-1, 60),
    "calendar.divider_width": (0, 40),
    "calendar.divider_opacity": (0.0, 1.0),
    "calendar.today_fill_opacity": (0.0, 1.0),
    "calendar.today_border_width": (0, 40),
    "calendar.today_border_opacity": (0.0, 1.0),
    "clock.size": (6, 512),
    "clock.text_opacity": (0.0, 1.0),
    "clock.background_opacity": (0.0, 1.0),
    "clock.panel_padding_x": (0, 300),
    "clock.panel_padding_y": (0, 300),
    "clock.border_width": (0, 60),
    "clock.border_opacity": (0.0, 1.0),
    "clock.corner_radius": (-1, 60),
    "clock.min_width_pct": (0.0, 100.0),
    "status.size": (6, 256),
    "nowplaying.size": (8, 256),
    "facetile.size": (120, 1920),
    "facetile.update_seconds": (1, 60),
    "facetile.background_opacity": (0.0, 1.0),
    "facetile.brightness": (20, 100),
    "facetile.corner_radius_pct": (0.0, 50.0),
    "facetile.border_width": (0, 60),
    "facetile.border_opacity": (0.0, 1.0),
    "facetile.analog_thickness": (50, 200),
    "facetile.banner_size": (40, 100),
    "nowplaying.art_size": (32, 1024),
    "nowplaying.max_width_pct": (10.0, 80.0),
    "nowplaying.text_opacity": (0.0, 1.0),
    "nowplaying.background_opacity": (0.0, 1.0),
    "nowplaying.border_width": (0, 60),
    "nowplaying.border_opacity": (0.0, 1.0),
    "nowplaying.corner_radius": (-1, 60),
    "status.text_opacity": (0.0, 1.0),
    "status.background_opacity": (0.0, 1.0),
    "status.border_width": (0, 60),
    "status.border_opacity": (0.0, 1.0),
    "status.min_width_pct": (0.0, 100.0),
    "status.corner_radius": (-1, 60),
    "hindi_calendar.corner_radius": (-1, 60),
    "brand.size": (16, 1024),
    "brand.opacity": (0.0, 1.0),
}

#: Explicit control choices, where the type alone cannot say.
CHOICES: dict[str, list[str]] = {
    "display.backend": ["auto", "kms", "headless"],
    "viewer.fit": ["auto", "cover", "contain", "blur", "mat"],
    "viewer.text_justify": ["L", "C", "R"],
    "viewer.clock_position": ["TL", "TC", "TR", "BL", "BC", "BR"],
    "logging.level": ["DEBUG", "INFO", "WARNING", "ERROR"],
    "sync.folder_type": ["sendreceive", "receiveonly", "sendonly"],
    # Keep in lock-step with HOLIDAY_PALETTE in packaging/companions/dht_mqtt.py
    # -- that's the only place the actual RGB values live.
    "calendar.holiday_color": [
        "dull_red", "crimson", "orange", "amber", "olive", "forest_green",
        "teal", "sky_blue", "indigo", "violet", "magenta", "slate_grey", "white",
    ],
    "calendar.restricted_color": [
        "dull_red", "crimson", "orange", "amber", "olive", "forest_green",
        "teal", "sky_blue", "indigo", "violet", "magenta", "slate_grey", "white",
    ],
    "calendar.style": ["english", "hindi"],
    "hindi_calendar.holiday_color": [
        "dull_red", "crimson", "orange", "amber", "olive", "forest_green",
        "teal", "sky_blue", "indigo", "violet", "magenta", "slate_grey", "white",
    ],
    "hindi_calendar.restricted_color": [
        "dull_red", "crimson", "orange", "amber", "olive", "forest_green",
        "teal", "sky_blue", "indigo", "violet", "magenta", "slate_grey", "white",
    ],
    "clock.position": ["TL", "TC", "TR", "BL", "BC", "BR"],
    "viewer.text_position": ["", "TL", "TC", "TR", "BL", "BC", "BR"],
    "status.position": ["TL", "TC", "TR", "BL", "BC", "BR"],
    "nowplaying.position": ["TL", "TC", "TR", "BL", "BC", "BR"],
    "facetile.position": ["TL", "TC", "TR", "BL", "BC", "BR"],
    "facetile.face": list(FACE_IDS),
    "facetile.analog_markings": ["full", "hours", "minimal", "none"],
    "brand.position": ["TL", "TC", "TR", "BL", "BC", "BR"],
    "slideshow.video_engine": ["gstreamer", "vlc"],
    "calendar.grid_align_h": ["left", "center", "right"],
    "calendar.grid_align_v": ["top", "center", "bottom"],
    "calendar.holiday_align": ["L", "C", "R"],
    "clock.align": ["L", "C", "R"],
    "status.align": ["L", "C", "R"],
    "overlay.align": ["L", "C", "R"],
    # A library font name for this widget alone, "" (first) meaning "inherit
    # the frame-wide viewer.font" -- see media/fontlib.py's own CHOICES,
    # which this list is copied from so every widget's dropdown always
    # matches the actual catalog.
    "viewer.text_font_family": list(fontlib.CHOICES),
    "overlay.font_family": list(fontlib.CHOICES),
    "overlay.minmax_font_family": list(fontlib.CHOICES),
    "overlay.minmax_align": ["L", "C", "R"],
    "overlay.minmax_style": ["below", "fraction"],
    "calendar.font_family": list(fontlib.CHOICES),
    "clock.font_family": list(fontlib.CHOICES),
    "status.font_family": list(fontlib.CHOICES),
    "nowplaying.font_family": list(fontlib.CHOICES),
    "facetile.font_family": list(fontlib.CHOICES),
}

#: Controls that need a list of options built at runtime.
DYNAMIC: dict[str, str] = {
    "slideshow.transition": "transition",
    "slideshow.transition_choices": "transitions",
    "slideshow.order": "order",
    "viewer.fit_choices": "fits",
    "viewer.mat_style": "mat-styles",
    "viewer.show_text": "caption-fields",
    "brand.styles": "brand-styles",
    "viewer.text_separator": "separator",
    "geo.detail": "geo-detail",
    "geo.key_order": "address-keys",
    "library.subfolder": "folders",
    "display.rotate": "rotate",
    "sync.folder_type": "sync-directions",
    "viewer.locale": "locales",
}

#: Fields nobody should meet before the ones that matter.
ADVANCED = {
    "display.device", "display.connector", "display.vsync", "display.background",
    "slideshow.shuffle", "slideshow.paused",
    "viewer.text_margin_x", "viewer.text_margin_y", "viewer.text_opacity",
    "viewer.overlay_image", "viewer.clock_extra_file", "viewer.blur_zoom",
    "viewer.max_decode_megapixels", "viewer.shrink_oversized",
    "library.database", "library.deleted_folder", "library.edit_backup_folder",
    "library.follow_links",
    "sync.folder_id", "sync.folder_label", "sync.gui_port",
    "library.prune_max_fraction",
    "geo.cache",
    "mqtt.discovery_prefix", "mqtt.topic_prefix", "mqtt.tls_ca",
    "mqtt.tls_insecure", "mqtt.publish_interval",
    "mqtt.image_width", "mqtt.image_quality",
    "http.host", "http.cors_origins", "http.allowed_hosts",
    "http.tls_cert", "http.tls_key",
    "input.gpio_pull_up", "input.keymap",
    "logging.file", "logging.journald",
    "health.interval", "health.disk_path",
    "network.interface", "network.attempts", "network.timeout",
    "network.settle", "network.cooldown",
    "video_proxy.video_bitrate", "video_proxy.audio_bitrate",
    "video_proxy.scan_interval",
    "overlay.gap_to_text", "overlay.filled_alpha", "overlay.unfilled_alpha",
    "overlay.background_padding",
}


# --------------------------------------------------------------------------
# Building the schema
# --------------------------------------------------------------------------

def _label(section: str, name: str) -> str:
    for key in (f"{section}.{name}", name):
        if key in LABELS:
            return LABELS[key]
    words = name.replace("_", " ").strip()
    return words[:1].upper() + words[1:]


def _type_of(annotation: Any) -> tuple[str, bool]:
    """(kind, nullable) from a resolved type hint."""
    nullable = False
    args = get_args(annotation)
    if get_origin(annotation) is not None and type(None) in args:
        nullable = True
        rest = [a for a in args if a is not type(None)]
        if len(rest) == 1:
            annotation = rest[0]
            args = get_args(annotation)

    origin = get_origin(annotation)
    if origin is dict or annotation is dict:
        return "json", nullable
    if origin in (list, tuple) or annotation is list:
        inner = args[0] if args else str
        if get_origin(inner) in (list, tuple):
            return "json", nullable          # list of lists: geo.key_order
        if inner in (int, float):
            return "numbers", nullable
        return "csv", nullable
    if annotation is bool:
        return "bool", nullable
    if annotation is int:
        return "int", nullable
    if annotation is float:
        return "number", nullable
    return "text", nullable


def _options() -> dict[str, list[dict[str, str]]]:
    """The option lists the dynamic controls need, built once."""
    from .gfx import transitions
    from .gfx.brand import BRAND_STYLES
    from .gfx.overlays import CAPTION_FIELDS
    from .library.playlist import ORDER_MODES
    from .media.geocode import DETAIL_LABELS, NOMINATIM_KEYS
    from .media.mat import STYLE_LABELS, STYLES
    from .media.prepare import AUTO_FITS

    def pairs(items):
        return [{"name": n, "label": label} for n, label in items]

    order_labels = {
        "shuffle": "Shuffle — every picture once per round",
        "random": "Random — no memory, may repeat",
        "date_desc": "Newest first",
        "date_asc": "Oldest first",
        "name": "By file name",
        "folder": "By folder",
        "recent": "Most recently taken first",
        "least_played": "Least shown first",
    }
    fit_labels = {
        "mat": "In a mat (passepartout)",
        "blur": "Whole, on a blurred copy of itself",
        "contain": "Whole, on the background colour",
        "cover": "Cropped to fill the screen",
    }
    return {
        "transition": pairs([("random", "random"), *((n, n) for n in transitions.names())]),
        "transitions": pairs((n, n) for n in transitions.names()),
        "order": pairs((n, order_labels.get(n, n)) for n in ORDER_MODES),
        "fits": pairs((n, fit_labels[n]) for n in AUTO_FITS),
        "mat-styles": pairs((n, STYLE_LABELS.get(n, n)) for n in STYLES),
        "caption-fields": pairs(CAPTION_FIELDS),
        "brand-styles": pairs(BRAND_STYLES),
        "geo-detail": pairs(DETAIL_LABELS.items()),
        "face-tiles": pairs(FACE_LABELS.items()),
        "separator": pairs([("  ·  ", "Dot  ·"), (" – ", "Dash  –"),
                            (", ", "Comma  ,"), ("\n", "One per line")]),
        "rotate": pairs([("0", "Upright"), ("180", "Upside down")]),
        "sync-directions": pairs([
            ("sendreceive", "Send & receive \u2014 two-way"),
            ("receiveonly", "Receive only \u2014 the frame never sends a change"),
            ("sendonly", "Send only \u2014 the frame hands pictures out"),
        ]),
        # Every address key Nominatim is known to return, grouped the way the
        # tiers editor offers them.
        "address-keys": [{"name": key, "label": f"{key} — {group.lower()}"}
                         for group, keys in NOMINATIM_KEYS for key in keys],
        "folders": [],
        # Filled in by the web server, which asks the system what is built;
        # empty here so a schema built without it still draws a menu.
        "locales": [],
    }


# --------------------------------------------------------------------------
# The front door: jobs, not fields
# --------------------------------------------------------------------------
# Seventy-odd settings in twelve sections is the right thing to *have* and the
# wrong thing to be *shown*.  Nobody arrives at a picture frame wanting to edit
# `viewer.mat_outer_border`; they arrive wanting a wider board.  So the page
# opens on a dozen jobs, each holding the three to five settings that job
# actually needs, with a sentence saying what the frame is doing now.
#
# This is a hand-written list, and hand-written lists go stale — which is why
# nothing is hidden behind it.  Every setting stays reachable through the full
# list, the tests below hold every key here against the real dataclasses, and
# a section no job claims turns into a link of its own automatically.


def _n(value, digits: int = 1) -> str:
    """A number as a person writes it: 35, 2.5, 10.75 — never 35.0."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    text = f"{number:.{digits}f}".rstrip("0").rstrip(".")
    return text or "0"


def _ratio(value) -> str:
    """0.85, 1.0 — a fraction always reads as one, never as a bare integer."""
    try:
        text = f"{float(value):.2f}".rstrip("0")
    except (TypeError, ValueError):
        return str(value)
    return text + "0" if text.endswith(".") else text


def _cap(text: str) -> str:
    """First letter up, the rest left alone — `str.capitalize` eats GPIO."""
    return text[:1].upper() + text[1:]


def _list(values, limit: int = 3) -> str:
    values = [str(v) for v in (values or []) if str(v).strip()]
    if not values:
        return ""
    if len(values) <= limit:
        return ", ".join(values)
    return f"{', '.join(values[:limit])} and {len(values) - limit} more"


ORDER_SHORT = {
    "shuffle": "shuffle, every picture once",
    "random": "random, may repeat",
    "date_desc": "newest first",
    "date_asc": "oldest first",
    "name": "by file name",
    "folder": "by folder",
    "recent": "most recently taken first",
    "least_played": "least shown first",
}

FIT_SHORT = {
    "auto": "Automatic",
    "mat": "Always in a mat",
    "blur": "Always on a blurred copy",
    "contain": "Always whole, on the background",
    "cover": "Always cropped to fill",
}

JUSTIFY_SHORT = {"L": "left", "C": "centred", "R": "right"}


def _state_pacing(c) -> str:
    s = c.slideshow
    bits = [f"{_n(s.interval)} seconds each",
            f"{s.transition} over {_n(s.transition_time)} s",
            ORDER_SHORT.get(s.order, s.order)]
    return ("paused · " if s.paused else "") + " · ".join(bits)


def _state_framing(c) -> str:
    v = c.viewer
    bits = [FIT_SHORT.get(v.fit, v.fit)]
    if v.fit == "auto":
        does = [{"mat": "mats", "blur": "blurs behind", "contain": "letterboxes",
                 "cover": "crops"}.get(f, f) for f in (v.fit_choices or ["mat"])]
        bits.append(f"{' or '.join(does)} a mismatched shape")
    if v.fit in ("auto", "mat"):
        board = f"{v.mat_outer_border} px board"
        if v.mat_texture:
            board += " with paper grain"
        bits.append(board)
    return " · ".join(bits)


def _state_captions(c) -> str:
    v = c.viewer
    written = [CAPTION_SHORT.get(name, name) for name in (v.show_text or [])]
    if not written:
        return "Nothing written over the picture"
    # `text_seconds: 0` is a frame that writes nothing until it is asked to,
    # which is a different frame from one whose caption lasts 16 seconds --
    # and the card has to say which of the two this is.
    when = (f"up for {_n(v.text_seconds)} s" if v.text_seconds > 0
            else "only when asked for")
    return (f"{_list(written, 4)} — {JUSTIFY_SHORT.get(v.text_justify, v.text_justify)}, "
            f"{v.text_size} px, {when}")


def _state_library(c) -> str:
    lib = c.library
    bits = [_list(lib.picture_folders) or "no folder set"]
    if lib.subfolder:
        bits.append(f"only {lib.subfolder}")
    bits.append("videos included" if lib.include_videos else "photographs only")
    bits.append("watching for new files" if lib.watch
                else f"rescan every {_n(lib.rescan_interval / 60)} min")
    return " · ".join(bits)


#: How a folder direction reads in a sentence.
SYNC_DIRECTION_SHORT = {
    "sendreceive": "two-way",
    "receiveonly": "incoming only",
    "sendonly": "outgoing only",
}


def _state_sync(c) -> str:
    """What Syncthing is set to do — from the configuration alone.

    Deliberately says nothing about whether Syncthing is installed, running or
    paired: this sentence is built every time the settings page is drawn, and
    asking another program over the network on every draw is how a settings
    page becomes slow. The card's own panel asks, once it is open.
    """
    sync = c.sync
    if not sync.enabled:
        return "Off \u2014 photographs arrive some other way"
    import os as _os

    folders = c.library.picture_folders or []
    where = sync.folder_path or (folders[0] if folders else "~/Pictures")
    bits = [_os.path.basename(str(where).rstrip("/")) or str(where),
            SYNC_DIRECTION_SHORT.get(sync.folder_type, sync.folder_type)]
    bits.append(f"deleted files kept {sync.versioning_days} days"
                if sync.versioning_days else "no trash can")
    return "On \u00b7 " + " \u00b7 ".join(bits)


def _state_video(c) -> str:
    s = c.slideshow
    if not c.library.include_videos:
        return "No videos in the library"
    bits = [f"{s.video_engine} engine"]
    bits.append("plays to the end" if not s.video_max_seconds
                else f"cut off after {_n(s.video_max_seconds)} s")
    bits.append("repeats until the interval is up" if s.video_loop else "never repeats")
    bits.append("silent" if s.video_mute else "with sound")
    return _cap(" · ".join(bits))


def _state_sleep(c) -> str:
    p = c.power
    if not p.enabled or (not p.schedule and not p.dim_schedule):
        return "On all day — no schedule set, no dimming"
    off = sum(len(v if isinstance(v, list) else [v]) for v in (p.schedule or {}).values())
    bits = []
    bits.append(f"{off} off period{'' if off == 1 else 's'}" if off else "never turns off")
    bits.append(f"{len(p.dim_schedule)} dimming step"
                f"{'' if len(p.dim_schedule) == 1 else 's'}"
                if p.dim_schedule else "no dimming")
    return _cap(" · ".join(bits))


def _state_screen(c) -> str:
    d = c.display
    turn = {0: "Upright", 180: "Upside down"}.get(int(d.rotate or 0), f"{d.rotate}°")
    backend = {"auto": "automatic backend", "kms": "kms backend",
               "headless": "no screen — headless"}.get(d.backend, d.backend)
    mode = d.mode.strip() if d.mode else ""
    return " · ".join(filter(None, [
        mode or None, turn, f"brightness {_ratio(d.brightness)}", backend,
    ]))


def _state_places(c) -> str:
    g = c.geo
    if not g.enabled:
        return "Off — captions name no places"
    from .media.geocode import DETAIL_LABELS
    detail = DETAIL_LABELS.get(g.detail, g.detail)
    detail = detail.split("—")[-1].strip().lower()
    language = LANGUAGE_NAMES.get((g.language or "").lower(), g.language)
    bits = ["On", language, detail]
    if g.suppress:
        bits.append(f"{_list(g.suppress, 2)} hidden")
    if not g.contact:
        bits.append("no contact address — lookups will fail")
    return " · ".join(bits)


def _state_wifi(c) -> str:
    """What the network watchdog is set to do — from the configuration
    alone, the same restraint ``_state_sync`` explains above: the card's own
    panel is what actually asks the frame which network it is on right now
    and what else is in range, once it is open."""
    n = c.network
    if not n.enabled:
        return "Not watched — open this to see or change the network"
    bits = ["Watching the link"]
    bits.append("mends itself" if n.repair else "reports only, never mends")
    return " · ".join(bits)


def _state_ha(c) -> str:
    m = c.mqtt
    if not m.enabled:
        return "Off — the frame announces nothing"
    where = f"{m.host or 'no broker set'}:{m.port}"
    return f"Announced as “{m.device_name}” · {where}"


def _state_buttons(c) -> str:
    i = c.input
    pins = len(i.gpio_buttons or {})
    on = [name for name, live in (("touchscreen", i.touch), ("keyboard", i.keyboard),
                                  ("mouse", i.mouse),
                                  (f"{pins} GPIO button{'' if pins == 1 else 's'}",
                                   bool(pins))) if live]
    tail = ("any press wakes the screen" if i.wake_on_input
            else "a press does not wake the screen")
    if not on:
        return f"Nothing connected · {tail}"
    return _cap(f"{_list(on, 4)} · {tail}")


def _state_motion(c) -> str:
    m = c.motion
    minutes = m.idle_timeout / 60
    return f"Sleeps after {_n(minutes)} min with no motion"


def _state_video_proxy(c) -> str:
    vp = c.video_proxy
    if not vp.enabled:
        return "Off — videos are left at their original size"
    return (f"On · fits every video to {int(vp.long_side_max)}×{int(vp.short_side_max)} "
            f"· checks every {_n(vp.scan_interval / 60)} min")


def _state_overlay(c) -> str:
    o = c.overlay
    side = round(o.dot_count ** 0.5)
    panel = (f"panel {_ratio(o.background_opacity)}" if o.background_opacity > 0
             else "no panel")
    return f"{side}×{side} dot grid, {o.gap_to_text} px before the caption · {panel}"


def _state_calendar(c) -> str:
    cal = c.calendar
    if not cal.enabled:
        return "Off — nothing drawn"
    x, y = cal.offset_pct
    panel = (f"panel {_ratio(cal.background_opacity)}" if cal.background_opacity > 0
            else "no panel")
    return (f"Top-left, {_n(x)}%/{_n(y)}% inset · text {_ratio(cal.text_opacity)} "
            f"· {panel}")


def _state_hindi_calendar(c) -> str:
    cal, h = c.calendar, c.hindi_calendar
    if not cal.enabled:
        return "Calendar off — nothing drawn"
    if cal.style != "hindi":
        return "Not shown — Calendar style is English"
    x, y = h.offset_pct
    return (f"Top-left, {_n(x)}%/{_n(y)}% inset · cells {h.cell_width} px wide "
            f"· panel {_ratio(h.background_opacity)}")


def _state_clock(c) -> str:
    clk = c.clock
    if not clk.enabled:
        return "Off — nothing drawn"
    x, y = clk.offset_pct
    fmt = "24-hour" if clk.format_24h else "12-hour"
    panel = (f"panel {_ratio(clk.background_opacity)}" if clk.background_opacity > 0
            else "no panel")
    return f"{clk.position}, {_n(x)}%/{_n(y)}% inset · {fmt} · {panel}"


def _state_status(c) -> str:
    st = c.status
    if not st.enabled:
        return "Off — nothing drawn"
    x, y = st.offset_pct
    panel = (f"panel {_ratio(st.background_opacity)}" if st.background_opacity > 0
            else "no panel")
    return f"{st.position}, {_n(x)}%/{_n(y)}% inset · {panel}"


def _state_nowplaying(c) -> str:
    n = c.nowplaying
    if not n.enabled:
        return "Off — nothing drawn"
    x, y = n.offset_pct
    panel = (f"panel {_ratio(n.background_opacity)}" if n.background_opacity > 0
             else "no panel")
    return f"{n.position}, {_n(x)}%/{_n(y)}% inset · {panel}"


def _state_facetile(c) -> str:
    t = c.facetile
    if not t.enabled:
        return "Off — nothing drawn"
    from .gfx.facelist import FACE_LABELS
    x, y = t.offset_pct
    return f"{FACE_LABELS.get(t.face, t.face)}, {t.position}, {_n(x)}%/{_n(y)}% inset"


def _state_uniform_style(c) -> str:
    # Not a setting of its own -- a one-shot tool the sheet's own panel
    # drives (see app.js's drawSheetExtra), so there is nothing to report
    # back here the way every other card reports its current configuration.
    return "Copies a look into every widget's own fields -- nothing to show here"


def _state_brand(c) -> str:
    b = c.brand
    if not b.enabled:
        return "Off — nothing drawn"
    x, y = b.offset_pct
    if not b.animated:
        motion = "static"
    elif b.styles:
        motion = f"animated, {len(b.styles)} style" + ("" if len(b.styles) == 1 else "s") + " in rotation"
    else:
        motion = "animated, every style in rotation"
    return f"{b.position}, {_n(x)}%/{_n(y)}% inset · {b.size}px · {motion} · {_ratio(b.opacity)} opacity"


def _state_http(c) -> str:
    h = c.http
    if not h.enabled:
        return "Off — nothing served"
    scheme = "https" if h.tls_cert and h.tls_key else "http"
    bits = [f"{scheme}://…:{h.port}"]
    if scheme == "http":
        bits.append("no certificate set")
    if h.auth_user:
        bits.append("password protected")
    return " · ".join(bits)


def _state_appearance(c) -> str:
    a = c.appearance
    bits = []
    bits.append(f"font {a.font!r}" if a.font else "built-in font")
    if a.accent_color:
        r, g, b_ = (list(a.accent_color) + [0, 0, 0])[:3]
        bits.append(f"accent rgb({r},{g},{b_})")
    else:
        bits.append("built-in accent")
    return " · ".join(bits)


#: The caption elements, said in as few words as a summary line can spare.
CAPTION_SHORT = {
    "title": "Title", "caption": "Caption", "name": "File name",
    "date": "Date taken", "location": "Place", "folder": "Folder",
    "camera": "Camera", "exposure": "Exposure",
}

#: Enough of the languages Nominatim answers in to keep a summary readable.
LANGUAGE_NAMES = {
    "en": "English", "de": "German", "fr": "French", "it": "Italian",
    "es": "Spanish", "pt": "Portuguese", "nl": "Dutch", "pl": "Polish",
    "sv": "Swedish", "da": "Danish", "nb": "Norwegian", "fi": "Finnish",
    "cs": "Czech", "tr": "Turkish", "ru": "Russian", "ja": "Japanese",
    "zh": "Chinese",
}


#: One entry per card on the settings page, in the order they are shown.
#: ``section`` is only where the "everything else in this area" link goes.
JOBS = [
    {"name": "pacing", "kicker": "Pacing", "title": "How fast pictures change",
     "section": "slideshow", "state": _state_pacing,
     "fields": ["slideshow.interval", "slideshow.transition",
                "slideshow.transition_time", "slideshow.order"]},
    {"name": "framing", "kicker": "Framing", "title": "How a picture sits on screen",
     "section": "viewer", "state": _state_framing,
     "fields": ["viewer.fit", "viewer.fit_choices", "viewer.mat_style",
                "viewer.mat_outer_border", "viewer.mat_outer_color",
                "viewer.mat_texture"]},
    {"name": "captions", "kicker": "Captions", "title": "What is written over the picture",
     "section": "viewer", "state": _state_captions,
     "fields": ["viewer.show_text", "viewer.text_size", "viewer.clock_size",
                "viewer.text_seconds", "viewer.peek_seconds", "viewer.text_justify",
                "viewer.date_format", "viewer.locale",
                "viewer.text_color", "viewer.text_font_family",
                "viewer.text_panel_opacity", "viewer.text_panel_color",
                "viewer.text_panel_border_color", "viewer.text_panel_border_width",
                "viewer.text_panel_border_opacity",
                "viewer.text_panel_corner_radius"]},
    {"name": "library", "kicker": "Library", "title": "Where the photographs come from",
     "section": "library", "state": _state_library,
     "fields": ["library.picture_folders", "library.subfolder",
                "library.include_videos", "library.min_video_seconds",
                "library.watch"]},
    {"name": "sync", "kicker": "Syncthing",
     "title": "Getting photographs onto the frame",
     "section": "sync", "state": _state_sync,
     # Deliberately no sync.enabled here: the card carries a panel that
     # switches Syncthing on and off with the state in front of you, and a
     # bare checkbox beside it would be a second, quieter way to do the same
     # thing. It is still in the full list, like every other setting.
     "fields": ["sync.folder_path", "sync.folder_type",
                "sync.versioning_days", "sync.gui_lan"]},
    {"name": "video", "kicker": "Video", "title": "How a video clip plays",
     "section": "slideshow", "state": _state_video,
     "fields": ["slideshow.video_engine", "slideshow.video_max_seconds",
                "slideshow.video_loop", "slideshow.video_mute"]},
    {"name": "sleep", "kicker": "Sleep", "title": "When the screen turns off",
     "section": "power", "state": _state_sleep,
     "fields": ["power.enabled", "power.schedule", "power.dim_schedule"]},
    {"name": "screen", "kicker": "Screen", "title": "The panel itself",
     "section": "display", "state": _state_screen,
     "fields": ["display.mode", "display.backend", "display.rotate",
                "display.brightness"]},
    {"name": "places", "kicker": "Places", "title": "Naming where a photo was taken",
     "section": "geo", "state": _state_places,
     "fields": ["geo.enabled", "geo.contact", "geo.language", "geo.detail",
                "geo.suppress"]},
    {"name": "ha", "kicker": "Home Assistant", "title": "Control from elsewhere",
     "section": "mqtt", "state": _state_ha,
     "fields": ["mqtt.enabled", "mqtt.host", "mqtt.username", "mqtt.password",
                "mqtt.device_name"]},
    {"name": "wifi", "kicker": "Wi-Fi", "title": "Which network the frame is on",
     "section": "network", "state": _state_wifi,
     # Deliberately no network.target/interface here, same reasoning as
     # sync.enabled above: the card's own panel shows the current SSID and
     # signal, and a list of what else is in range, and is the one place
     # meant for actually switching networks — a plain checkbox next to
     # it for the same thing would just be a second, quieter way in.
     "fields": ["network.enabled", "network.repair"]},
    {"name": "buttons", "kicker": "Buttons", "title": "Touch, keys and GPIO",
     "section": "input", "state": _state_buttons,
     "fields": ["input.touch", "input.keyboard", "input.mouse",
                "input.gpio_buttons", "input.wake_on_input"]},
    {"name": "motion", "kicker": "Motion", "title": "When the screen sleeps",
     "section": "motion", "state": _state_motion,
     "fields": ["motion.idle_timeout"]},
    {"name": "video_proxy", "kicker": "Video proxy",
     "title": "Keeping video smooth on a Pi 4",
     "section": "video_proxy", "state": _state_video_proxy,
     "fields": ["video_proxy.enabled", "video_proxy.long_side_max",
                "video_proxy.short_side_max"]},
    {"name": "overlay", "kicker": "Weather overlay",
     "title": "The caption and its countdown dots",
     "section": "overlay", "state": _state_overlay,
     "fields": ["overlay.font_size", "overlay.avoid_overlap", "overlay.avoid_gap",
                "overlay.show_minmax", "overlay.minmax_style", "overlay.minmax_size_pct",
                "overlay.minmax_font_family", "overlay.minmax_align", "overlay.minmax_gap",
                "overlay.dot_count", "overlay.gap_to_text",
                "overlay.filled_alpha", "overlay.unfilled_alpha",
                "overlay.background_color", "overlay.background_opacity",
                "overlay.background_padding", "overlay.font_family",
                "overlay.border_color", "overlay.border_width", "overlay.border_opacity",
                "overlay.corner_radius",
                "overlay.align", "overlay.min_width_pct"]},
    {"name": "calendar", "kicker": "Calendar",
     "title": "Today's date and the month grid",
     "section": "calendar", "state": _state_calendar,
     "fields": ["calendar.enabled", "calendar.style", "calendar.offset_pct", "calendar.size",
                "calendar.grid_size", "calendar.grid_row_gap",
                "calendar.square_padding",
                "calendar.text_color", "calendar.text_opacity",
                "calendar.background_color", "calendar.background_opacity",
                "calendar.holiday_color", "calendar.show_restricted", "calendar.restricted_color",
                "calendar.holiday_align", "calendar.font_family",
                "calendar.border_color", "calendar.border_width", "calendar.border_opacity",
                "calendar.corner_radius",
                "calendar.divider_width", "calendar.divider_color", "calendar.divider_opacity",
                "calendar.grid_align_h", "calendar.grid_align_v",
                "calendar.today_fill_color", "calendar.today_fill_opacity",
                "calendar.today_border_color", "calendar.today_border_width",
                "calendar.today_border_opacity"]},
    {"name": "hindi_calendar", "kicker": "Hindi calendar",
     "title": "Whole-month Hindi panchang page",
     "section": "hindi_calendar", "state": _state_hindi_calendar,
     "fields": ["hindi_calendar.offset_pct", "hindi_calendar.cell_width",
                "hindi_calendar.text_color", "hindi_calendar.text_opacity",
                "hindi_calendar.background_color", "hindi_calendar.background_opacity",
                "hindi_calendar.holiday_color", "hindi_calendar.show_restricted",
                "hindi_calendar.restricted_color", "hindi_calendar.show_tithi",
                "hindi_calendar.show_list", "hindi_calendar.font_family",
                "hindi_calendar.border_color", "hindi_calendar.border_width",
                "hindi_calendar.border_opacity", "hindi_calendar.corner_radius",
                "hindi_calendar.today_fill_color", "hindi_calendar.today_fill_opacity"]},
    {"name": "clock", "kicker": "Clock",
     "title": "A custom clock with its own panel",
     "section": "clock", "state": _state_clock,
     "fields": ["clock.enabled", "clock.position", "clock.offset_pct",
                "clock.size", "clock.format_24h",
                "clock.text_color", "clock.text_opacity",
                "clock.background_color", "clock.background_opacity",
                "clock.panel_padding_x", "clock.panel_padding_y",
                "clock.font_family", "clock.border_color", "clock.border_width",
                "clock.border_opacity", "clock.corner_radius", "clock.align",
                "clock.min_width_pct"]},
    {"name": "status", "kicker": "Status strip",
     "title": "Outdoor sensor link, and more to come",
     "section": "status", "state": _state_status,
     "fields": ["status.enabled", "status.position", "status.offset_pct",
                "status.size", "status.text_color", "status.text_opacity",
                "status.background_color", "status.background_opacity",
                "status.font_family", "status.border_color", "status.border_width",
                "status.border_opacity", "status.align", "status.min_width_pct",
                "status.corner_radius"]},
    {"name": "nowplaying", "kicker": "Now playing",
     "title": "Cover art and track while Music Assistant plays",
     "section": "nowplaying", "state": _state_nowplaying,
     "fields": ["nowplaying.enabled", "nowplaying.position", "nowplaying.offset_pct",
                "nowplaying.size", "nowplaying.art_size", "nowplaying.show_art",
                "nowplaying.show_paused", "nowplaying.max_width_pct",
                "nowplaying.text_color", "nowplaying.text_opacity",
                "nowplaying.background_color", "nowplaying.background_opacity",
                "nowplaying.font_family", "nowplaying.border_color",
                "nowplaying.border_width", "nowplaying.border_opacity",
                "nowplaying.corner_radius"]},
    {"name": "facetile", "kicker": "Clock face",
     "title": "A clock face, like the one on the Acton screen",
     "section": "facetile", "state": _state_facetile,
     "fields": [f"facetile.{n}" for n in (
         "enabled", "face", "position", "offset_pct", "size", "format_24h",
         "custom_colors", "text_color", "accent_color",
         "background_color", "background_opacity", "brightness",
         "update_seconds", "corner_radius_pct", "font_family", "border_color", "border_width",
         "border_opacity", "analog_thickness", "analog_markings",
         "analog_numerals", "banner_text", "banner_font", "banner_size",
         "banner_color")]},
    {"name": "uniform_style", "kicker": "Uniform style",
     "title": "Apply one look to every overlay widget",
     # Anchored on "overlay" (already claimed by the Weather overlay card)
     # purely so every job points at a real section -- this card's own
     # fields list is empty on purpose; its whole UI is the custom panel
     # app.js's drawSheetExtra draws for job.name === "uniform_style".
     "section": "overlay", "state": _state_uniform_style, "fields": []},
    {"name": "brand", "kicker": "Brand mark",
     "title": "The small animated mark in a corner of the screen",
     "section": "brand", "state": _state_brand,
     "fields": ["brand.enabled", "brand.position", "brand.offset_pct",
                "brand.size", "brand.opacity", "brand.animated",
                "brand.styles"]},
    {"name": "appearance", "kicker": "Appearance",
     "title": "Font and accent colour of this web page",
     "section": "appearance", "state": _state_appearance,
     "fields": ["appearance.font", "appearance.accent_color"]},
    {"name": "http", "kicker": "Web interface",
     "title": "How this page itself is served",
     "section": "http", "state": _state_http,
     # Deliberately no http.tls_cert/tls_key here: those are file paths, not
     # something to type into a text box. The card's own panel is the
     # "Enable HTTPS" button that writes them for you, the same way the
     # Syncthing and Wi-Fi cards above carry a panel instead of a field.
     "fields": ["http.enabled", "http.port", "http.auth_user", "http.auth_password"]},
]


def jobs(config) -> list[dict[str, Any]]:
    """The cards on the front of the settings page, each with its own summary.

    The summary is built here rather than in the browser so that one sentence
    about, say, what ``fit: auto`` currently does cannot say one thing on the
    page and another in the docs.
    """
    out = []
    for job in JOBS:
        try:
            state = job["state"](config)
        except Exception:                      # a summary must never break the page
            state = ""
        out.append({"name": job["name"], "kicker": job["kicker"],
                    "title": job["title"], "section": job["section"],
                    "fields": list(job["fields"]), "state": state})
    return out



def schema(config, extra_options: dict[str, Any] | None = None) -> dict[str, Any]:
    """Every setting, with enough about each to draw a control for it."""
    import typing

    sections = []
    for section in fields(type(config)):
        obj = getattr(config, section.name)
        if not is_dataclass(obj):
            continue
        hints = typing.get_type_hints(type(obj))
        entries = []
        for f in fields(obj):
            dotted = f"{section.name}.{f.name}"
            kind, nullable = _type_of(hints.get(f.name, f.type))
            if dotted in CHOICES:
                kind = "select"
            if dotted == "facetile.face":
                kind = "faces"
            widget = DYNAMIC.get(dotted)
            if widget in ("transition", "separator", "geo-detail", "rotate",
                          "sync-directions", "locales"):
                kind = "select"
            elif widget in ("transitions", "fits", "caption-fields", "brand-styles"):
                kind = "pick"
            elif widget == "mat-styles":
                kind = "pick-string"
            elif widget == "order":
                kind = "select"
            elif widget == "address-keys":
                kind = "tiers"
            elif widget == "folders":
                kind = "datalist"
            if dotted in SECRETS:
                kind = "secret"

            default = f.default
            if default is MISSING and f.default_factory is not MISSING:  # type: ignore[misc]
                default = f.default_factory()                            # type: ignore[misc]
            live = not needs_restart(dotted)
            entries.append({
                "key": dotted,
                "name": f.name,
                "label": _label(section.name, f.name),
                "kind": kind,
                "nullable": nullable,
                "value": None if dotted in SECRETS else getattr(obj, f.name),
                "is_set": bool(getattr(obj, f.name)) if dotted in SECRETS else None,
                "default": None if dotted in SECRETS else default,
                "note": NOTES.get(dotted, ""),
                # A setting can have both: CHOICES is what the frame will
                # *accept* (so a value typed into the config file or sent over
                # MQTT is checked), a dynamic option list is how it should be
                # *offered*. The browser draws the option list when there is
                # one, or it would show the bare internal name.
                "choices": None if widget else CHOICES.get(dotted),
                "options": DYNAMIC.get(dotted),
                "ordered": dotted == "viewer.show_text",
                "live": live,
                "advanced": dotted in ADVANCED,
            })
        sections.append({
            "name": section.name,
            "label": SECTION_LABELS.get(section.name, section.name.title()),
            "prose": SECTION_PROSE.get(section.name, ""),
            "fields": entries,
        })
    options = _options()
    options.update(extra_options or {})
    if not options.get("locales"):
        # The web server builds this off the event loop and passes it in; any
        # other caller gets the same menu built here.
        from . import locales

        options["locales"] = locales.options(config.viewer.locale,
                                             config.viewer.date_format)
    return {"sections": sections, "options": options, "jobs": jobs(config)}
