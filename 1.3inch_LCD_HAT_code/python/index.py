#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""
MP3 player for the Waveshare 1.3inch LCD HAT (Pi 3, 3.5mm jack). No desktop needed.

NOW PLAYING screen
    joystick up / down      volume up / down        (hold to repeat)
    joystick left / right   rewind / fast-forward   (hold to repeat)
    joystick press          play / pause
    KEY1 / KEY2             previous / next song
    KEY3                    open the song list

SONG LIST screen
    joystick up / down      move the highlight      (hold to repeat)
    joystick press / right  play the highlighted song
    joystick left / KEY3    back to Now Playing
    KEY1                    shuffle on / off

Setup:
    sudo apt install mpg123
    put .mp3 files in ~/Music
Run from the folder with ST7789.py, config.py and Font/:
    python3 lcd_player.py
"""
import os
import time
import random
import logging
import threading
import subprocess

from PIL import Image, ImageDraw, ImageFont
import ST7789
from gpiozero import DigitalInputDevice

try:
    from mutagen.easyid3 import EasyID3      # optional: real title/artist tags
except ImportError:
    EasyID3 = None

# ----------------------------------------------------------------------------
# Settings
# ----------------------------------------------------------------------------
MUSIC_DIR     = os.path.expanduser("~/Music")
AUDIO_DEVICE  = None        # e.g. "hw:2,0" if sound comes out of the wrong output
START_VOLUME  = 70          # percent
VOLUME_STEP   = 5
SKIP_SECONDS  = 10
BACKLIGHT     = 70          # percent
LIST_ROWS     = 6
ROW_H         = 28
HERE          = os.path.dirname(os.path.abspath(__file__))

# name -> (attribute on the display object, BCM pin)
KEYS = {
    "up":    ("GPIO_KEY_UP_PIN",    6),
    "down":  ("GPIO_KEY_DOWN_PIN",  19),
    "left":  ("GPIO_KEY_LEFT_PIN",  5),
    "right": ("GPIO_KEY_RIGHT_PIN", 26),
    "press": ("GPIO_KEY_PRESS_PIN", 13),
    "key1":  ("GPIO_KEY1_PIN",      21),
    "key2":  ("GPIO_KEY2_PIN",      20),
    "key3":  ("GPIO_KEY3_PIN",      16),
}
REPEAT = {"up": 0.15, "down": 0.15, "left": 0.3, "right": 0.3}   # seconds between repeats
REPEAT_DELAY = 0.4

logging.basicConfig(level=logging.INFO)


# ----------------------------------------------------------------------------
# mpg123 in remote-control mode
# ----------------------------------------------------------------------------
class Player:
    def __init__(self, device=None, volume=70):
        cmd = ["mpg123", "-R"] + (["-a", device] if device else [])
        self.log = open("/tmp/mpg123.log", "w")     # check this if there is no sound
        self.proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=self.log, text=True, bufsize=1)
        self.state = "stopped"      # stopped | playing | paused
        self.elapsed = 0.0
        self.total = 0.0
        self.ended = False          # set when a song finishes by itself
        self.loaded_at = 0.0
        self.volume = volume
        threading.Thread(target=self._reader, daemon=True).start()
        self.set_volume(volume)

    def _send(self, line):
        try:
            self.proc.stdin.write(line + "\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, ValueError, OSError):
            logging.error("mpg123 is not running")

    def _reader(self):
        for line in self.proc.stdout:
            if line.startswith("@F"):               # @F frame frames_left sec sec_left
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
                p = line.split()
                code = p[1] if len(p) > 1 else ""
                if code == "2":
                    self.state = "playing"
                elif code == "1":
                    self.state = "paused"
                elif code == "0":
                    # ignore the stop that can arrive right after a LOAD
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
        if self.state != "stopped":
            self._send("JUMP %+ds" % seconds)

    def set_volume(self, vol):
        self.volume = max(0, min(100, vol))
        self._send("VOLUME %d" % self.volume)

    def quit(self):
        self._send("QUIT")
        try:
            self.proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.proc.kill()


# ----------------------------------------------------------------------------
# Drawing helpers
# ----------------------------------------------------------------------------
def load_font(name, size):
    try:
        return ImageFont.truetype(os.path.join(HERE, "Font", name), size)
    except OSError:
        return ImageFont.load_default()

FONT_BIG   = load_font("Font01.ttf", 24)
FONT_MED   = load_font("Font01.ttf", 18)
FONT_SMALL = load_font("Font01.ttf", 14)


def fit(draw, text, font, max_w):
    if draw.textlength(text, font=font) <= max_w:
        return text
    while text and draw.textlength(text + "...", font=font) > max_w:
        text = text[:-1]
    return text + "..."


def wrap2(draw, text, font, max_w):
    words, line1 = text.split(), ""
    for i, w in enumerate(words):
        trial = (line1 + " " + w).strip()
        if draw.textlength(trial, font=font) <= max_w:
            line1 = trial
        else:
            if not line1:
                return [fit(draw, text, font, max_w), ""]
            return [line1, fit(draw, " ".join(words[i:]), font, max_w)]
    return [line1, ""]


def fmt(sec):
    sec = int(sec)
    return "%d:%02d" % (sec // 60, sec % 60)


# ----------------------------------------------------------------------------
# App: state, button actions and the two screens
# ----------------------------------------------------------------------------
class App:
    def __init__(self, tracks, player):
        self.tracks = tracks
        self.player = player
        self.idx = 0            # song loaded / last played
        self.cursor = 0         # highlight in the song list
        self.view = "now"       # "now" | "list"
        self.shuffle = False
        self.tag_cache = {}
        self.last_shown = None

    # ---- songs -------------------------------------------------------------
    def name_of(self, i):
        return os.path.splitext(os.path.basename(self.tracks[i]))[0]

    def tags(self, i):
        if i not in self.tag_cache:
            title, artist = self.name_of(i), ""
            if EasyID3 is not None:
                try:
                    t = EasyID3(self.tracks[i])
                    title = t.get("title", [title])[0]
                    artist = t.get("artist", [""])[0]
                except Exception:
                    pass
            self.tag_cache[i] = (title, artist)
        return self.tag_cache[i]

    def play_index(self, i):
        self.idx = i % len(self.tracks)
        self.cursor = self.idx
        self.player.play(self.tracks[self.idx])

    def next_song(self):
        if self.player.state == "stopped" and self.player.elapsed == 0:
            self.play_index(self.idx)
        elif self.shuffle and len(self.tracks) > 1:
            self.play_index(random.choice([i for i in range(len(self.tracks)) if i != self.idx]))
        else:
            self.play_index(self.idx + 1)

    def previous_song(self):
        if self.player.state == "stopped" and self.player.elapsed == 0:
            self.play_index(self.idx)
        else:
            self.play_index(self.idx - 1)

    def play_pause(self):
        if self.player.state == "stopped":
            self.play_index(self.idx)
        else:
            self.player.toggle()

    # ---- buttons -----------------------------------------------------------
    def handle(self, name):
        if not self.tracks:
            return
        p = self.player
        if self.view == "now":
            if name == "up":      p.set_volume(p.volume + VOLUME_STEP)
            elif name == "down":  p.set_volume(p.volume - VOLUME_STEP)
            elif name == "left":  p.seek(-SKIP_SECONDS)
            elif name == "right": p.seek(SKIP_SECONDS)
            elif name == "press": self.play_pause()
            elif name == "key1":  self.previous_song()
            elif name == "key2":  self.next_song()
            elif name == "key3":
                self.cursor = self.idx
                self.view = "list"
        else:
            if name == "up":      self.cursor = max(0, self.cursor - 1)
            elif name == "down":  self.cursor = min(len(self.tracks) - 1, self.cursor + 1)
            elif name in ("press", "right"):
                self.play_index(self.cursor)
                self.view = "now"
            elif name in ("left", "key3"):
                self.view = "now"
            elif name == "key1":
                self.shuffle = not self.shuffle

    # ---- screens -----------------------------------------------------------
    def render(self):
        img = Image.new("RGB", (240, 240), "BLACK")
        d = ImageDraw.Draw(img)
        if not self.tracks:
            d.text((10, 90), "No MP3 files found", font=FONT_MED, fill="WHITE")
            d.text((10, 120), fit(d, MUSIC_DIR, FONT_SMALL, 220), font=FONT_SMALL, fill="GRAY")
            return img
        if self.view == "list":
            self.render_list(d)
        else:
            self.render_now(d)
        return img

    def header(self, d, left):
        d.text((10, 8), left, font=FONT_SMALL, fill="GRAY")
        if self.shuffle:
            d.text((230 - d.textlength("Shuffle", font=FONT_SMALL), 8), "Shuffle",
                   font=FONT_SMALL, fill=(255, 160, 0))
        d.line([(10, 30), (230, 30)], fill=(60, 60, 60), width=1)

    def render_now(self, d):
        p = self.player
        self.header(d, "Track %d / %d" % (self.idx + 1, len(self.tracks)))

        title, artist = self.tags(self.idx)
        for n, line in enumerate(wrap2(d, title, FONT_BIG, 220)):
            d.text((10, 38 + n * 28), line, font=FONT_BIG, fill="WHITE")
        if artist:
            d.text((10, 98), fit(d, artist, FONT_SMALL, 220), font=FONT_SMALL, fill="GRAY")

        cx, cy = 120, 140
        if p.state == "playing":
            d.polygon([(cx - 12, cy - 16), (cx - 12, cy + 16), (cx + 16, cy)], fill=(0, 255, 0))
        elif p.state == "paused":
            d.rectangle((cx - 14, cy - 16, cx - 4, cy + 16), fill=(255, 200, 0))
            d.rectangle((cx + 4, cy - 16, cx + 14, cy + 16), fill=(255, 200, 0))
        else:
            d.rectangle((cx - 14, cy - 14, cx + 14, cy + 14), fill=(150, 150, 150))

        bx0, bx1, by = 10, 230, 176
        d.rectangle((bx0, by, bx1, by + 8), outline=(120, 120, 120))
        if p.total > 0:
            frac = min(1.0, p.elapsed / p.total)
            d.rectangle((bx0 + 1, by + 1, bx0 + 1 + int((bx1 - bx0 - 2) * frac), by + 7),
                        fill=(0, 160, 255))
        d.text((10, 189), fmt(p.elapsed), font=FONT_SMALL, fill="WHITE")
        right = fmt(p.total) if p.total else "--:--"
        d.text((230 - d.textlength(right, font=FONT_SMALL), 189), right,
               font=FONT_SMALL, fill="WHITE")

        d.text((10, 214), "Vol", font=FONT_SMALL, fill="GRAY")
        vx0, vx1 = 45, 230
        d.rectangle((vx0, 218, vx1, 226), outline=(120, 120, 120))
        d.rectangle((vx0 + 1, 219, vx0 + 1 + int((vx1 - vx0 - 2) * p.volume / 100), 225),
                    fill=(255, 160, 0))

    def render_list(self, d):
        self.header(d, "Songs")
        first = max(0, min(self.cursor - LIST_ROWS // 2, len(self.tracks) - LIST_ROWS))
        for row in range(LIST_ROWS):
            i = first + row
            if i >= len(self.tracks):
                break
            y = 36 + row * ROW_H
            if i == self.cursor:
                d.rectangle((6, y, 234, y + ROW_H - 3), fill=(0, 70, 140))
            playing = (i == self.idx and self.player.state != "stopped")
            label = ("> " if playing else "") + self.name_of(i)
            d.text((12, y + 3), fit(d, label, FONT_MED, 216), font=FONT_MED,
                   fill=(0, 255, 0) if playing else "WHITE")
        d.text((10, 220), "OK:play  KEY1:shuffle  KEY3:back", font=FONT_SMALL, fill="GRAY")

    def show(self, disp):
        p = self.player
        key = (self.view, self.idx, self.cursor, p.state, int(p.elapsed),
               int(p.total), p.volume, self.shuffle)
        if key != self.last_shown:
            self.last_shown = key
            disp.ShowImage(self.render().rotate(270))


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


def open_keys(disp):
    """Use the key objects config.py made; open any it left out ourselves
    (e.g. if the DAC-era config.py disabled GPIO19/21)."""
    keys, own = {}, []
    for name, (attr, pin) in KEYS.items():
        dev = getattr(disp, attr, None)
        if dev is None:
            try:
                dev = DigitalInputDevice(pin, pull_up=True, active_state=None)
                own.append(dev)
            except Exception as e:
                logging.warning("Button %s (GPIO%d) unavailable: %s", name, pin, e)
                continue
        keys[name] = dev
    return keys, own


def main():
    tracks = find_tracks(MUSIC_DIR)
    logging.info("Found %d tracks in %s", len(tracks), MUSIC_DIR)

    disp = ST7789.ST7789()
    disp.Init()
    disp.clear()
    disp.bl_DutyCycle(BACKLIGHT)

    player = Player(AUDIO_DEVICE, START_VOLUME)
    app = App(tracks, player)
    keys, own_keys = open_keys(disp)

    held = {}       # name -> [pressed_at, last_fired]
    try:
        while True:
            now = time.time()
            for name, dev in keys.items():
                if dev.value != 0:                      # pressed reads 1 on this HAT
                    if name not in held:
                        held[name] = [now, now]
                        app.handle(name)
                    elif (name in REPEAT and now - held[name][0] > REPEAT_DELAY
                          and now - held[name][1] > REPEAT[name]):
                        held[name][1] = now
                        app.handle(name)
                else:
                    held.pop(name, None)

            if player.ended and tracks:
                player.ended = False
                app.next_song()

            app.show(disp)
            time.sleep(0.03)
    except KeyboardInterrupt:
        pass
    finally:
        player.quit()
        for dev in own_keys:
            dev.close()
        disp.module_exit()


if __name__ == "__main__":
    main()