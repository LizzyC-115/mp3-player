#!/usr/bin/env python3.12

# Auto run this program on boot so the MP3 GUI always appears

MUSIC_DIR = "~/Music/"

import os
from PIL import *
import tkinter as tk
from tkinter import ttk

def start_music():
    """
    Because home page does not start music, this will run when we click on a song.
    """
    pass

def play_or_pause():
    """
    Starts or stops music that is already playing.
    """
    pass

def fast_forward():
    """
    Send 'f' command to stdin so mpg123 can fast forward
    """
    pass

def rewind():
     """
    Send 'r' command to stdin so mpg123 can fast forward
    """

root = tk.Tk()
root.title("Lizzy's MP3 Player")

mainframe = ttk.Frame(root, padding=(3, 3, 12, 12))
mainframe.grid(column=0, row=0, sticky=(tk.N, tk.W, tk.E, tk.S))

song_title = "Song Title"
song_artist = "Song Artist"

fast_forward_icon = tk.PhotoImage(file="icons/fast-forward.png")
rewind_icon = tk.PhotoImage(file="icons/rewind-button.png")
play_pause_icon = tk.PhotoImage(file="icons/pause.png")


ttk.Button(mainframe, image=fast_forward_icon, command=fast_forward).grid(column=3, row=3, sticky=tk.W)
ttk.Button(mainframe, image=play_pause_icon, command=play_or_pause).grid(column=2, row=3)
ttk.Button(mainframe, image=rewind_icon, command=rewind).grid(column=1, row=3, sticky=tk.E)

ttk.Label(mainframe, text=song_title).grid(column=2, row=1, sticky=tk.W)
ttk.Label(mainframe, text=song_artist).grid(column=2, row=2, sticky=tk.W)


root.columnconfigure(0, weight=1)
root.rowconfigure(0, weight=1)
mainframe.columnconfigure(2, weight=1)
for child in mainframe.winfo_children(): 
    child.grid_configure(padx=5, pady=5)
root.bind("<Space>", play_or_pause)
root.bind("<Right>", fast_forward)
root.bind("<Left>", rewind)

root.mainloop()
