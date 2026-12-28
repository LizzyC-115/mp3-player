#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""
MP3 player for the Waveshare 1.3inch LCD HAT.

Controls:
    LEFT / RIGHT   short: rewind / fast-forward
                   long:  previous / next track
    PRESS          play / pause
    UP / DOWN      volume (hold to repeat)
    KEY1           shuffle on / off
    KEY2           repeat on / off
    KEY3 short     backlight on / off
    KEY3 long      song list: UP/DOWN scroll, LEFT/RIGHT page,
                   PRESS plays, KEY3 closes

Setup:
    sudo apt install mpg123
    mkdir -p ~/Music        # put your .mp3 files here
"""
import os
import re
import time
import random
import logging
import threading
import subprocess

from PIL import Image, ImageDraw, ImageFont
import ST7789

# ----------------------------------------------------------------------------
# Settings
# ----------------------------------------------------------------------------
MUSIC_DIR     = os.path.expanduser("~/Music")
AUDIO_DEVICE  = "plughw:CARD=Headphones,DEV=0"
START_VOLUME  = 30          # percent
VOLUME_STEP   = 5
BACKLIGHT     = 70          # percent
LONG_PRESS    = 0.8         # seconds that count as a long press
SEEK_STEP     = 10          # seconds to rewind / fast-forward
LIST_ROWS     = 8           # songs shown per page
SCROLL_SPEED  = 40          # title scroll speed, pixels per second
MIXER_CONTROL = None        # ALSA control name; None = auto-detect
MIXER_CARD    = None        # ALSA card number; None = default card
HERE          = os.path.dirname(os.path.abspath(__file__))

logging.basicConfig(level=logging.INFO)


# ----------------------------------------------------------------------------
# mpg123 wrapper (remote-control mode: we send commands, it prints status)
# ----------------------------------------------------------------------------
class Player:
    def __init__(self, device=None, volume=70):
        cmd = ["mpg123", "-o", "alsa", "-R"]
        if device:
            cmd += ["-a", device]
        self.log = open("/tmp/mpg123.log", "w")
        self.proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=self.log, text=True, bufsize=1)
        self.state = "stopped"      # stopped | playing | paused
        self.elapsed = 0.0
        self.total = 0.0
        self.ended = False          # set when a track finishes by itself
        self.loaded_at = 0.0
        self.volume = volume
        threading.Thread(target=self._reader, daemon=True).start()

        # Prefer hardware volume (instant), else mpg123's software volume
        self._amixer = ["amixer"] + (["-c", str(MIXER_CARD)] if MIXER_CARD is not None else [])
        self.mixer = self._find_mixer()
        self._vol_event = threading.Event()
        if self.mixer:
            logging.info("Using ALSA mixer control '%s'", self.mixer)
            self._send("VOLUME 100")        # no double attenuation
            threading.Thread(target=self._volume_worker, daemon=True).start()
        else:
            logging.warning("No ALSA volume control found; using mpg123 software volume")
        self.set_volume(volume)

    def _find_mixer(self):
        try:
            out = subprocess.run(self._amixer + ["scontrols"], capture_output=True,
                                 text=True, timeout=5).stdout
        except (OSError, subprocess.TimeoutExpired):
            return None
        names = re.findall(r"'([^']+)'", out)
        if MIXER_CONTROL:
            return MIXER_CONTROL if MIXER_CONTROL in names else None
        for wanted in ("Digital", "PCM", "Master"):
            if wanted in names:
                return wanted
        return None

    def _volume_worker(self):
        # Applies only the latest requested volume
        while True:
            self._vol_event.wait()
            self._vol_event.clear()
            subprocess.run(self._amixer + ["-q", "sset", self.mixer, "%d%%" % self.volume],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _send(self, line):
        try:
            self.proc.stdin.write(line + "\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, ValueError):
            logging.error("mpg123 is not running")

    def _reader(self):
        for line in self.proc.stdout:
            if line.startswith("@F"):
                # @F <frame> <frames_left> <seconds> <seconds_left>
                p = line.split()
                try:
                    self.elapsed = float(p[3])
                    self.total = self.elapsed + float(p[4])
                except (IndexError, ValueError):
                    pass
                continue
            self.log.write(line)
            self.log.flush()
            if line.startswith("@P"):
                code = line.split()[1] if len(line.split()) > 1 else ""
                if code == "2":
                    self.state = "playing"
                elif code == "1":
                    self.state = "paused"
                elif code == "0":
                    # Ignore the stop that can arrive right after a LOAD
                    if self.state == "playing" and time.time() - self.loaded_at > 1.0:
                        self.ended = True
                        self.state = "stopped"

    def play(self, path):
        self.elapsed = 0.0
        self.total = 0.0
        self.ended = False
        self.loaded_at = time.time()
        self.state = "playing"
        self._send("LOAD " + path)

    def toggle(self):
        if self.state in ("playing", "paused"):
            self._send("PAUSE")
            self.state = "paused" if self.state == "playing" else "playing"

    def seek(self, seconds):
        if self.state in ("playing", "paused"):
            self._send("JUMP %+ds" % seconds)
            self.elapsed = max(0.0, self.elapsed + seconds)
            if self.total:
                self.elapsed = min(self.elapsed, self.total)

    def set_volume(self, vol):
        self.volume = max(0, min(100, vol))
        if self.mixer:
            self._vol_event.set()
        else:
            self._send("VOLUME %d" % self.volume)

    def quit(self):
        self._send("QUIT")
        try:
            self.proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.proc.kill()


# ----------------------------------------------------------------------------
# Drawing
# ----------------------------------------------------------------------------
# First font found wins: Comic Sans, then Comic Neue, then DejaVu
FONT_NAMES = ("Comic_Sans_MS.ttf", "ComicNeue-Bold.otf", "ComicNeue-Bold.ttf",
              "DejaVuSans-Bold.ttf")


def find_font():
    paths = {}
    for folder in ("/usr/share/fonts", os.path.join(HERE, "Font")):
        for root, _, files in os.walk(folder):
            for f in files:
                paths[f] = os.path.join(root, f)
    for name in FONT_NAMES + ("Font01.ttf",):
        if name in paths:
            return paths[name]
    return None


FONT_PATH = find_font()
logging.info("Using font: %s", FONT_PATH)


def load_font(size):
    if FONT_PATH:
        return ImageFont.truetype(FONT_PATH, size)
    return ImageFont.load_default()


FONT_BIG   = load_font(24)
FONT_MED   = load_font(18)
FONT_SMALL = load_font(14)


def fit(draw, text, font, max_w):
    """Truncate text with '...' so it fits in max_w pixels."""
    if draw.textlength(text, font=font) <= max_w:
        return text
    while text and draw.textlength(text + "...", font=font) > max_w:
        text = text[:-1]
    return text + "..."


def wrap2(draw, text, font, max_w):
    """Wrap text into at most two lines (second line truncated)."""
    words, line1 = text.split(), ""
    for i, w in enumerate(words):
        trial = (line1 + " " + w).strip()
        if draw.textlength(trial, font=font) <= max_w:
            line1 = trial
        else:
            rest = " ".join(words[i:])
            if not line1:                       # single very long word
                return [fit(draw, text, font, max_w), ""]
            return [line1, fit(draw, rest, font, max_w)]
    return [line1, ""]


def fmt(sec):
    sec = int(sec)
    return "%d:%02d" % (sec // 60, sec % 60)


def title_of(path):
    return os.path.splitext(os.path.basename(path))[0]


def scroll_offset(title, elapsed):
    """How far a long title has scrolled; 0 if it fits on screen."""
    width = FONT_BIG.getlength(title)
    if width <= 220:
        return 0
    # Wait 1.5 s at the start, then loop with a 50 px gap
    return int(max(0, elapsed - 1.5) * SCROLL_SPEED) % int(width + 50)


def render(tracks, idx, player):
    img = Image.new("RGB", (240, 240), "BLACK")
    d = ImageDraw.Draw(img)

    if not tracks:
        d.text((10, 90), "No MP3 files found", font=FONT_MED, fill="WHITE")
        d.text((10, 120), MUSIC_DIR, font=FONT_SMALL, fill="GRAY")
        return img

    # Header
    d.text((10, 8), "Track %d / %d" % (idx + 1, len(tracks)), font=FONT_SMALL, fill="GRAY")
    d.line([(10, 30), (230, 30)], fill=(60, 60, 60), width=1)

    # Title (scrolls if too long)
    title = title_of(tracks[idx])
    width = FONT_BIG.getlength(title)
    x = 10 - scroll_offset(title, player.elapsed)
    d.text((x, 55), title, font=FONT_BIG, fill="WHITE")
    if width > 220:
        d.text((x + int(width + 50), 55), title, font=FONT_BIG, fill="WHITE")

    # State icon
    cx, cy = 120, 135
    if player.state == "playing":
        d.polygon([(cx - 12, cy - 16), (cx - 12, cy + 16), (cx + 16, cy)], fill=(0, 255, 0))
    elif player.state == "paused":
        d.rectangle((cx - 14, cy - 16, cx - 4, cy + 16), fill=(255, 200, 0))
        d.rectangle((cx + 4, cy - 16, cx + 14, cy + 16), fill=(255, 200, 0))
    else:
        d.rectangle((cx - 14, cy - 14, cx + 14, cy + 14), fill=(150, 150, 150))

    # Progress bar
    bx0, bx1, by = 10, 230, 175
    d.rectangle((bx0, by, bx1, by + 8), outline=(120, 120, 120))
    if player.total > 0:
        frac = min(1.0, player.elapsed / player.total)
        d.rectangle((bx0 + 1, by + 1, bx0 + 1 + int((bx1 - bx0 - 2) * frac), by + 7),
                    fill=(0, 160, 255))
    d.text((10, 188), fmt(player.elapsed), font=FONT_SMALL, fill="WHITE")
    right = fmt(player.total) if player.total else "--:--"
    d.text((230 - d.textlength(right, font=FONT_SMALL), 188), right,
           font=FONT_SMALL, fill="WHITE")

    # Volume bar
    d.text((10, 213), "Vol", font=FONT_SMALL, fill="GRAY")
    vx0, vx1 = 45, 230
    d.rectangle((vx0, 217, vx1, 225), outline=(120, 120, 120))
    d.rectangle((vx0 + 1, 218, vx0 + 1 + int((vx1 - vx0 - 2) * player.volume / 100), 224),
                fill=(255, 160, 0))
    return img


def render_list(tracks, sel, playing):
    img = Image.new("RGB", (240, 240), "BLACK")
    d = ImageDraw.Draw(img)
    d.text((10, 6), "Songs  %d / %d" % (sel + 1, len(tracks)), font=FONT_SMALL, fill="GRAY")
    d.line([(10, 28), (230, 28)], fill=(60, 60, 60), width=1)
    first = sel // LIST_ROWS * LIST_ROWS
    for row, i in enumerate(range(first, min(first + LIST_ROWS, len(tracks)))):
        y = 32 + row * 26
        if i == sel:
            d.rectangle((4, y, 236, y + 24), fill=(0, 90, 160))
        color = (0, 255, 0) if i == playing else "WHITE"
        d.text((10, y + 3), fit(d, title_of(tracks[i]), FONT_MED, 220),
               font=FONT_MED, fill=color)
    return img


# ----------------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------------
def find_tracks(folder):
    found = []
    for root, _, files in os.walk(folder):
        for f in files:
            if f.lower().endswith(".mp3"):
                found.append(os.path.join(root, f))
    return sorted(found, key=str.lower)


def main():
    tracks = find_tracks(MUSIC_DIR)
    logging.info("Found %d tracks in %s", len(tracks), MUSIC_DIR)

    disp = ST7789.ST7789()
    disp.Init()
    disp.clear()
    disp.bl_DutyCycle(BACKLIGHT)

    player = Player(AUDIO_DEVICE, START_VOLUME)

    buttons = {
        "press": "GPIO_KEY_PRESS_PIN",
        "key1":  "GPIO_KEY1_PIN",
        "key2":  "GPIO_KEY2_PIN",
    }

    def is_down(attr):
        return disp.digital_read(getattr(disp, attr)) != 0

    prev_down = {}
    last_vol_time = 0.0
    idx = 0
    last_shown = None
    shuffle = False
    repeat = False
    screen_on = True
    browsing = False        # True while the song list is open
    sel = 0                 # highlighted song in the list
    key3_since = None       # when KEY3 was pressed down
    key3_long = False       # long press already handled
    # Left/Right: pin, direction, was down, time pressed (None = nothing pending)
    sides = [["GPIO_KEY_LEFT_PIN", -1, False, None],
             ["GPIO_KEY_RIGHT_PIN", 1, False, None]]

    def show(force=False):
        nonlocal last_shown
        if browsing:
            key = ("list", sel, idx)
        else:
            scroll = scroll_offset(title_of(tracks[idx]), player.elapsed) if tracks else 0
            key = (idx, player.state, int(player.elapsed), player.volume,
                   int(player.total), shuffle, repeat, scroll)
        if force or key != last_shown:
            last_shown = key
            if browsing:
                img = render_list(tracks, sel, idx)
            else:
                img = render(tracks, idx, player)
                d = ImageDraw.Draw(img)
                if shuffle:
                    d.text((140, 8), "SHUF", font=FONT_SMALL, fill=(0, 255, 0))
                if repeat:
                    d.text((195, 8), "LOOP", font=FONT_SMALL, fill=(0, 160, 255))
            disp.ShowImage(img.rotate(270))

    def go(new_idx):
        nonlocal idx
        idx = new_idx % len(tracks)
        player.play(tracks[idx])

    def toggle_shuffle():
        nonlocal shuffle, idx
        shuffle = not shuffle
        if tracks:
            current = tracks[idx]
            if shuffle:
                random.shuffle(tracks)
            else:
                tracks.sort(key=str.lower)
            idx = tracks.index(current)

    def set_screen(on):
        nonlocal screen_on
        screen_on = on
        disp.bl_DutyCycle(BACKLIGHT if on else 0)

    show(force=True)

    try:
        while True:
            now = time.time()

            # One action per press
            for name, attr in buttons.items():
                down = is_down(attr)
                if down and not prev_down.get(name, False):
                    if browsing:
                        if name == "press":
                            go(sel)
                            browsing = False
                    elif name == "press" and tracks:
                        if player.state == "stopped":
                            go(idx)
                        else:
                            player.toggle()
                    elif name == "key1":
                        toggle_shuffle()
                    elif name == "key2":
                        repeat = not repeat
                prev_down[name] = down

            # Left/Right: short = seek, long = change track (page in the list)
            for side in sides:
                attr, direction, was_down, since = side
                down = is_down(attr)
                if down and not was_down:
                    if browsing:
                        sel = max(0, min(len(tracks) - 1, sel + direction * LIST_ROWS))
                    else:
                        since = now
                elif down and since is not None and now - since >= LONG_PRESS:
                    if tracks and not browsing:
                        go(idx + direction)
                    since = None            # handled: release does nothing
                elif not down and since is not None:
                    if not browsing:
                        player.seek(direction * SEEK_STEP)
                    since = None
                side[2], side[3] = down, since

            # KEY3: short = backlight (or close list), long = open/close list
            if is_down("GPIO_KEY3_PIN"):
                if key3_since is None:
                    key3_since = now
                    key3_long = False
                elif not key3_long and now - key3_since >= LONG_PRESS:
                    key3_long = True
                    if tracks:
                        browsing = not browsing
                        sel = idx
                        set_screen(True)
            elif key3_since is not None:
                if not key3_long:
                    if browsing:
                        browsing = False
                    else:
                        set_screen(not screen_on)
                key3_since = None

            # Up/Down repeat while held: scroll the list, or change volume
            if now - last_vol_time > 0.15:
                step = 0
                if is_down("GPIO_KEY_UP_PIN"):
                    step = 1
                elif is_down("GPIO_KEY_DOWN_PIN"):
                    step = -1
                if step:
                    if browsing:
                        sel = (sel - step) % len(tracks)
                    else:
                        player.set_volume(player.volume + step * VOLUME_STEP)
                    last_vol_time = now

            if player.ended and tracks:
                player.ended = False

                if repeat:
                    go(idx)
                else:
                    go(idx + 1)
                    show()
                    time.sleep(0.03)

    except KeyboardInterrupt:
        pass
    finally:
        player.quit()
        disp.module_exit()


if __name__ == "__main__":
    main()