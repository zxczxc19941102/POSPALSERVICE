"""Small local line icons, rendered at the active Tk DPI without external assets."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk


def trash_images(master: tk.Misc) -> tuple[tk.PhotoImage, tk.PhotoImage]:
    """Return normal/disabled trash outlines; the caller retains both Tcl images."""
    size = max(16, round(16 * master.winfo_fpixels('1i') / 96))
    style = ttk.Style(master)
    colors = (style.lookup('Danger.TButton', 'foreground') or '#F56C6C',
              style.lookup('TButton', 'foreground', ('disabled',)) or '#A8ABB2')
    images = []
    segments = ((3, 4, 13, 5), (6, 2, 10, 3), (4, 5, 5, 13),
                (11, 5, 12, 13), (4, 13, 12, 14), (6, 7, 7, 12), (9, 7, 10, 12))
    for color in colors:
        image = tk.PhotoImage(master=master, width=size, height=size)
        for x1, y1, x2, y2 in segments:
            image.put(color, to=tuple(round(value * size / 16) for value in (x1, y1, x2, y2)))
        images.append(image)
    return images[0], images[1]
