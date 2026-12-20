#!/usr/bin/env python3

# Auto run this program on boot so the MP3 GUI always appears

import os
import queue
import subprocess
import threading
import time
import tkinter as tk
from tkinter import ttk

EasyID3 = None

MUSIC_DIR = os.path.expanduser("~/Music/")
SKIP_SECONDS = 10
HERE = os.path.dirname(os.path.abspath(__file__))   # so icons load even when started on boot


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
events = queue.Queue()
player = Mpg123(events)

current_index = 0
song_loaded = False     # has a song been started yet?
is_playing = False
loaded_at = 0.0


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


def next_song():
    start_music(current_index + 1)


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


def on_close():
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

root.columnconfigure(0, weight=1)
root.rowconfigure(0, weight=1)
mainframe.columnconfigure(2, weight=1)
mainframe.rowconfigure(4, weight=1)
for child in mainframe.winfo_children():
    child.grid_configure(padx=5, pady=5)
root.bind("<space>", play_or_pause)
root.bind("<Right>", fast_forward)
root.bind("<Left>", rewind)
root.protocol("WM_DELETE_WINDOW", on_close)

refresh_play_button()
poll_player()
root.mainloop()