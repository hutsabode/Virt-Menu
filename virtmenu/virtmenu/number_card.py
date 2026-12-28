"""A large number on a monitor at a VM's card, for a few seconds.

Two monitors of the same model look the same on a drawing, and nobody knows which socket a cable is in. The number on the monitor itself answers that. It goes there on the same way as
any other picture, see lend.py, so this is a source for a loan like FromHelper and FromVnc: one still picture, and nothing to click."""
import ctypes

import cairo


class FromNumber:
    """size: of the monitor. lines: the large number first, and then what stands below it."""

    def __init__(self, size, lines):
        w, h = self.size = max(1, size[0]), max(1, size[1])
        self.pixels = (ctypes.c_char * (w * h * 4))()           # memory of our own, because the loan sends it by its address
        surface = cairo.ImageSurface.create_for_data(memoryview(self.pixels).cast("B"), cairo.Format.RGB24, w, h, w * 4)
        cr = cairo.Context(surface)
        cr.set_source_rgb(0.10, 0.22, 0.42)
        cr.paint()
        cr.set_source_rgb(1, 1, 1)
        for text, high, at in zip(lines, (0.5, *[0.05] * 5), (0.6, 0.76, 0.84, 0.92)):
            cr.set_font_size(h * high)
            wide = cr.text_extents(text).x_advance
            if wide > w * 0.9:                  # the name of a card can be long
                cr.set_font_size(h * high * w * 0.9 / wide)
                wide = w * 0.9
            cr.move_to((w - wide) / 2, h * at)
            cr.show_text(text)
        surface.finish()

    def state(self, _now):
        return 1, *self.size, ctypes.addressof(self.pixels)

    def pointer(self):
        return (0,) * 8, lambda: b""            # invisible

    def screens(self):
        return 0, None

    def times(self):
        return {}

    def send(self, *_):
        pass

    def close(self):
        pass
