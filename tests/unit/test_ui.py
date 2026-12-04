"""ui drawing helpers that outlive one Tk root. Run: python test_ui.py"""
import _root  # noqa: F401  (first: puts the app's folder on sys.path)
import tkinter as tk

import ui


def test_rounded_shapes_survive_a_new_root():
    # The start window's root is destroyed and the wall makes a new one, also named "."; cached corner
    # images from the first root must not be handed to the second (TclError: image "pyimageN" doesn't exist).
    for _ in range(2):
        root = tk.Tk()
        root.withdraw()
        cv = tk.Canvas(root, width=100, height=40)
        ui.rounded(cv, 0, 0, 100, 40, 8, "#FFB547", "#141115")
        root.update_idletasks()
        root.destroy()


if __name__ == "__main__":
    test_rounded_shapes_survive_a_new_root()
    print("ok")
