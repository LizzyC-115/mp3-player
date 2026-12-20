#!/usr/bin/env python3

# Auto run this program on boot so the MP3 GUI always appears

import os
import queue
import random
import subprocess
import threading
import time
import tkinter as tk
from tkinter import ttk

try:
    from gpiozero import Button          # the LCD HAT's joystick and keys
except ImportError:
    Button = None

EasyID3 = None

MUSIC_DIR = os.path.expanduser("~/Music/")
SKIP_SECONDS = 10
START_VOLUME = 70                        # percent
VOLUME_STEP = 5
HERE = os.path.dirname(os.path.abspath(__file__))   # so icons load even when started on boot

# Waveshare 1.3inch LCD HAT buttons (BCM pin numbers)
BUTTON_PINS = {
    "up": 6,
    "down": 19,
    "left": 5,
    "right": 26,
    "press": 13,
    "key1": 21,
    "key2": 20,
    "key3": 16,
}
REPEATING = {"up", "down", "left", "right"}     # keep firing while held


# ----------------------------------------------------------------------------
# Songs
# ----------------------------------------------------------------------------
def find_songs(folder):
    found = []
    for folder_path, _, files in os.walk(folder):
        for name in files:
            if name.lower().endswith(".mp3"):
                found.append(os.path.join(folder_path, name))
    return sorted(found, key=str.lower)


def read_tags(path):
    """Return (title, artist). Falls back to the file name if there are no tags."""
    title = os.path.splitext(os.path.basename(path))[0]
    artist = "Unknown artist"
    if EasyID3 is not None:
        try:
            tags = EasyID3(path)
            title = tags.get("title", [title])[0]
            artist = tags.get("artist", [artist])[0]
        except Exception:
            pass
    return title, artist


# ----------------------------------------------------------------------------
# mpg123 in remote-control mode (-R): we send text commands, it prints status
# ----------------------------------------------------------------------------
class Mpg123:
    def __init__(self, events):
        self.events = events
        self.proc = subprocess.Popen(
            ["mpg123", "-R"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, bufsize=1)
        threading.Thread(target=self._read, daemon=True).start()

    def send(self, command):
        try:
            self.proc.stdin.write(command + "\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, ValueError, OSError):
            pass

    def _read(self):
        # "@P 0" = stopped/finished, "@P 1" = paused, "@P 2" = playing
        for line in self.proc.stdout:
            if line.startswith("@P"):
                parts = line.split()
                if len(parts) > 1:
                    self.events.put(parts[1])

    def quit(self):
        self.send("QUIT")
        try:
            self.proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.proc.kill()


songs = find_songs(MUSIC_DIR)
events = queue.Queue()           # status messages from mpg123
button_events = queue.Queue()    # button presses from the HAT (gpiozero thread -> Tk thread)
player = Mpg123(events)

current_index = 0
song_loaded = False     # has a song been started yet?
is_playing = False
loaded_at = 0.0
volume = START_VOLUME
shuffle = False


# ----------------------------------------------------------------------------
# Actions
# ----------------------------------------------------------------------------
def start_music(index=None):
    """
    Because home page does not start music, this will run when we click on a song.
    """
    global current_index, song_loaded, is_playing, loaded_at
    if not songs:
        return
    if index is not None:
        current_index = index % len(songs)

    path = songs[current_index]
    player.send("LOAD " + path)
    song_loaded = True
    is_playing = True
    loaded_at = time.time()

    title, artist = read_tags(path)
    song_title.set(title)
    song_artist.set(artist)

    song_list.selection_clear(0, tk.END)
    song_list.selection_set(current_index)
    song_list.see(current_index)
    refresh_play_button()


def play_or_pause(event=None):
    """
    Starts or stops music that is already playing.
    """
    global is_playing
    if not song_loaded:
        selection = song_list.curselection()
        start_music(selection[0] if selection else 0)
        return
    player.send("PAUSE")            # mpg123's PAUSE command toggles
    is_playing = not is_playing
    refresh_play_button()


def fast_forward(event=None):
    """
    Skip ahead. (mpg123's terminal key 'f' means "next track", so in remote
    mode we use JUMP with a time offset instead.)
    """
    if song_loaded:
        player.send("JUMP +%ds" % SKIP_SECONDS)


def rewind(event=None):
    """
    Skip back.
    """
    if song_loaded:
        player.send("JUMP -%ds" % SKIP_SECONDS)


def next_song(event=None):
    if not songs:
        return
    if not song_loaded:
        start_music(current_index)
        return
    if shuffle and len(songs) > 1:
        start_music(random.choice([i for i in range(len(songs)) if i != current_index]))
    else:
        start_music(current_index + 1)


def previous_song(event=None):
    if not songs:
        return
    if not song_loaded:
        start_music(current_index)
        return
    start_music(current_index - 1)


def set_volume(value):
    global volume
    volume = max(0, min(100, value))
    player.send("VOLUME %d" % volume)       # mpg123's own volume, takes effect immediately
    volume_text.set("Volume: %d%%" % volume)


def volume_up(event=None):
    set_volume(volume + VOLUME_STEP)


def volume_down(event=None):
    set_volume(volume - VOLUME_STEP)


def toggle_shuffle(event=None):
    global shuffle
    shuffle = not shuffle
    shuffle_text.set("Shuffle: on" if shuffle else "Shuffle: off")


def on_song_chosen(event=None):
    selection = song_list.curselection()
    if selection:
        start_music(selection[0])


def refresh_play_button():
    icon = pause_icon if is_playing else play_icon
    if icon:
        play_pause_button.configure(image=icon)
    else:
        play_pause_button.configure(text="Pause" if is_playing else "Play")


def poll_player():
    """Check mpg123's status messages a few times a second (keeps Tk thread-safe)."""
    global is_playing
    try:
        while True:
            code = events.get_nowait()
            if code == "2":
                is_playing = True
            elif code == "1":
                is_playing = False
            elif code == "0" and song_loaded and time.time() - loaded_at > 1.0:
                next_song()           # the song finished by itself
                continue
            refresh_play_button()
    except queue.Empty:
        pass
    root.after(200, poll_player)


# ----------------------------------------------------------------------------
# LCD HAT buttons
#   joystick up/down    volume up / down      (hold to repeat)
#   joystick left/right rewind / fast-forward (hold to repeat)
#   joystick press      play / pause
#   KEY1 / KEY2         previous / next song
#   KEY3                shuffle on / off
# ----------------------------------------------------------------------------
ACTIONS = {
    "up": volume_up,
    "down": volume_down,
    "left": rewind,
    "right": fast_forward,
    "press": play_or_pause,
    "key1": previous_song,
    "key2": next_song,
    "key3": toggle_shuffle,
}


def setup_buttons():
    """gpiozero calls back on its own thread, so we only queue the name here and
    let poll_buttons() do the real work on the Tk thread."""
    buttons = []
    if Button is None:
        print("gpiozero not installed: HAT buttons disabled (keyboard still works)")
        return buttons
    for name, pin in BUTTON_PINS.items():
        try:
            repeat = name in REPEATING
            button = Button(pin, pull_up=True, bounce_time=0.05,
                            hold_time=0.3, hold_repeat=repeat)
        except Exception as error:
            print("Button %s (GPIO%d) unavailable: %s" % (name, pin, error))
            continue
        button.when_pressed = lambda n=name: button_events.put(n)
        if repeat:
            button.when_held = lambda n=name: button_events.put(n)
        buttons.append(button)
    return buttons


def poll_buttons():
    try:
        while True:
            ACTIONS[button_events.get_nowait()]()
    except queue.Empty:
        pass
    root.after(50, poll_buttons)


def on_close():
    for button in hat_buttons:
        button.close()
    player.quit()
    root.destroy()


# ----------------------------------------------------------------------------
# Window
# ----------------------------------------------------------------------------
root = tk.Tk()
root.title("Lizzy's MP3 Player")

mainframe = ttk.Frame(root, padding=(3, 3, 12, 12))
mainframe.grid(column=0, row=0, sticky=(tk.N, tk.W, tk.E, tk.S))

song_title = tk.StringVar(value="Song Title")
song_artist = tk.StringVar(value="Song Artist")
volume_text = tk.StringVar(value="Volume: %d%%" % START_VOLUME)
shuffle_text = tk.StringVar(value="Shuffle: off")


def load_icon(name):
    """Returns the icon, or None if the file is missing (the button then shows text)."""
    try:
        return tk.PhotoImage(file=os.path.join(HERE, "icons", name))
    except tk.TclError:
        return None


fast_forward_icon = load_icon("fast-forward.png")
rewind_icon = load_icon("rewind-button.png")
pause_icon = load_icon("pause.png")
play_icon = load_icon("play.png")        # you need to add this one

# takefocus=False stops the Space key from also "clicking" a focused button
ttk.Button(mainframe, image=fast_forward_icon, text=">>", command=fast_forward,
           takefocus=False).grid(column=3, row=3, sticky=tk.W)
play_pause_button = ttk.Button(mainframe, image=play_icon, text="Play",
                               command=play_or_pause, takefocus=False)
play_pause_button.grid(column=2, row=3)
ttk.Button(mainframe, image=rewind_icon, text="<<", command=rewind,
           takefocus=False).grid(column=1, row=3, sticky=tk.E)

ttk.Label(mainframe, textvariable=song_title).grid(column=2, row=1, sticky=tk.W)
ttk.Label(mainframe, textvariable=song_artist).grid(column=2, row=2, sticky=tk.W)

# Home page: list of songs. Double-click (or Enter) starts one.
song_list = tk.Listbox(mainframe, height=8, activestyle="none", exportselection=False)
song_list.grid(column=1, row=4, columnspan=3, sticky=(tk.N, tk.W, tk.E, tk.S))
scrollbar = ttk.Scrollbar(mainframe, orient="vertical", command=song_list.yview)
scrollbar.grid(column=4, row=4, sticky=(tk.N, tk.S))
song_list.configure(yscrollcommand=scrollbar.set)

for path in songs:
    song_list.insert(tk.END, read_tags(path)[0])
if not songs:
    song_list.insert(tk.END, "No MP3 files found in " + MUSIC_DIR)
song_list.bind("<Double-Button-1>", on_song_chosen)
song_list.bind("<Return>", on_song_chosen)

ttk.Label(mainframe, textvariable=volume_text).grid(column=1, row=5, columnspan=2, sticky=tk.W)
ttk.Label(mainframe, textvariable=shuffle_text).grid(column=3, row=5, sticky=tk.W)

root.columnconfigure(0, weight=1)
root.rowconfigure(0, weight=1)
mainframe.columnconfigure(2, weight=1)
mainframe.rowconfigure(4, weight=1)
for child in mainframe.winfo_children():
    child.grid_configure(padx=5, pady=5)

# Keyboard shortcuts (the buttons above do the same on the HAT)
root.bind("<space>", play_or_pause)
root.bind("<Right>", fast_forward)
root.bind("<Left>", rewind)
root.bind("n", next_song)
root.bind("p", previous_song)
root.bind("s", toggle_shuffle)
root.bind("<plus>", volume_up)
root.bind("<equal>", volume_up)
root.bind("<minus>", volume_down)
root.protocol("WM_DELETE_WINDOW", on_close)

hat_buttons = setup_buttons()
set_volume(START_VOLUME)
refresh_play_button()
poll_player()
poll_buttons()
root.mainloop()