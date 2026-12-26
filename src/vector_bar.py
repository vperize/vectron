"""A thin crimson bar along the top of the screen while something runs. vector_alerts.py starts and ends it.

It lies on top of other windows, but takes no clicks and never becomes the active window.
It ends as soon as its input is closed, so it can't outlive the program that started it.
"""
import math
import os
import sys
import threading
import time

HEIGHT = 4
DARK, BRIGHT = (60, 0, 10), (220, 20, 60)
PERIOD = 2.5  # seconds for one pulse
# Windows' own names: seen through by clicks, layered, not in the task bar, never active
STYLE, FLAGS = -20, 0x20 | 0x80000 | 0x80 | 0x8000000


def colour(at):
    share = (1 - math.cos(2 * math.pi * at / PERIOD)) / 2
    return "#%02x%02x%02x" % tuple(round(low + (high - low) * share) for low, high in zip(DARK, BRIGHT))


def main():
    if sys.stdin is None:
        return
    import tkinter  # not every Python has it
    over = threading.Event()
    threading.Thread(target=lambda: (sys.stdin.read(), over.set()), daemon=True).start()
    window = tkinter.Tk()
    window.overrideredirect(True)
    window.geometry(f"{window.winfo_screenwidth()}x{HEIGHT}+0+0")
    window.attributes("-topmost", True)
    window.attributes("-alpha", 0.9)
    window.update_idletasks()
    if os.name == "nt":
        import ctypes
        user32 = ctypes.windll.user32
        user32.GetParent.restype = ctypes.c_void_p
        user32.GetParent.argtypes = [ctypes.c_void_p]
        user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
        handle = user32.GetParent(window.winfo_id())
        user32.SetWindowLongW(handle, STYLE, user32.GetWindowLongW(handle, STYLE) | FLAGS)

    def pulse():
        if over.is_set():
            window.destroy()
            return
        window.configure(background=colour(time.monotonic()))
        window.after(100, pulse)
    pulse()
    window.mainloop()


if __name__ == "__main__":
    main()
