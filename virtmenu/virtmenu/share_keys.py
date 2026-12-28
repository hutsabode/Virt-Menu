"""What a key means on this computer: Deskflow and Barrier send "the letter ä", not "the third key in the second row".

libxkbcommon does the work, with the keyboard layout that the desktop hands over. The numbers are X11's names for keys, with a few moved.
"""
import ctypes

SPECIAL = {0xfe20: 0xee20, 0xfe03: 0xef7e, 0xfe08: 0xee08, 0xfe0a: 0xee0a,      # Shift+Tab, AltGr, next and previous layout
           0xfe50: 0x300, 0xfe51: 0x301, 0xfe52: 0x302, 0xfe53: 0x303, 0xfe54: 0x304, 0xfe55: 0x306, 0xfe56: 0x307, 0xfe57: 0x308,
           0xfe58: 0x30a, 0xfe59: 0x30b, 0xfe5a: 0x30c, 0xfe5b: 0x327, 0xfe5c: 0x328}                   # keys that wait for a letter
MEDIA = {0x02: 0xe0b9, 0x03: 0xe0b8, 0x11: 0xe0ae, 0x12: 0xe0ad, 0x13: 0xe0af, 0x14: 0xe0b3, 0x15: 0xe0b2, 0x16: 0xe0b1, 0x17: 0xe0b0,
         0x18: 0xe0ac, 0x19: 0xe0b4, 0x1b: 0xe0aa, 0x26: 0xe0a6, 0x27: 0xe0a7, 0x28: 0xe0a9, 0x29: 0xe0a8, 0x2c: 0xe001, 0x2f: 0xe05f,
         0x30: 0xe0ab, 0x31: 0xe0b3, 0x32: 0xe0b5}
MASKS = ((b"Shift", 1), (b"Control", 2), (b"Mod1", 4), (b"Mod4", 0x10), (b"Mod5", 0x20), (b"Lock", 0x1000), (b"Mod2", 0x2000))
EFFECTIVE = 8


def key_id(sym, letter=0):
    """The number of a key for Deskflow. letter: what it types, in Unicode."""
    if sym < 0x100:
        return sym
    if sym & 0xffffff00 == 0xff00:
        return sym - 0x1000
    if sym & 0xffffff00 == 0x1008ff00:
        return MEDIA.get(sym & 0xff, 0)
    return SPECIAL.get(sym) or (letter if 0x20 <= letter <= 0xffff else 0)      # there is no room for more than 16 bits


def library():
    """The library with the types of all functions that are used. Without the types, Python would cut pointers in half on a 64 bit computer."""
    xkb = ctypes.CDLL("libxkbcommon.so.0")
    p, i, u = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint32
    for name, result, *args in (
            ("xkb_context_new", p, i), ("xkb_context_unref", None, p), ("xkb_keymap_new_from_names", p, p, p, i), ("xkb_keymap_new_from_buffer", p, p, ctypes.c_char_p, ctypes.c_size_t, i, i), ("xkb_state_new", p, p),
            ("xkb_state_unref", None, p), ("xkb_keymap_unref", None, p), ("xkb_state_key_get_one_sym", u, p, u), ("xkb_state_update_key", i, p, u, i),
            ("xkb_state_update_mask", i, p, u, u, u, u, u, u), ("xkb_state_mod_name_is_active", i, p, ctypes.c_char_p, i), ("xkb_keysym_to_utf32", u, u)):
        f = getattr(xkb, name)
        f.restype, f.argtypes = result, args
    return xkb


class Keys:
    """Follows the keyboard: which layout it has, which keys are held, and so what the next key means."""
    def __init__(self):
        self.xkb = library()
        self.context, self.map, self.state, self.told, self.down = self.xkb.xkb_context_new(0), None, None, False, {}

    def layout(self, text):
        """The layout of the desktop, as text."""
        new = self.xkb.xkb_keymap_new_from_buffer(self.context, text, len(text), 1, 0)
        if new:
            if self.map:
                self.xkb.xkb_state_unref(self.state)
                self.xkb.xkb_keymap_unref(self.map)
            self.map, self.state, self.told, self.down = new, self.xkb.xkb_state_new(new), False, {}
        return bool(new)

    def held(self, down, latched, locked, group):
        """The desktop says what Shift and the others do, and which of the layouts is on."""
        if self.state:
            self.told = True
            self.xkb.xkb_state_update_mask(self.state, down, latched, locked, 0, 0, group)

    def let_go(self):
        """Mouse and keyboard come to us anew, and nothing is down that we know of. The keys that were down when they went back to the desktop came up
        there, for example those of Super+Shift+Escape. GNOME does not tell us that. Super and Shift would count as held from then on, and Deskflow
        would press them with every letter."""
        for code in self.down:
            if not self.told:
                self.xkb.xkb_state_update_key(self.state, code + 8, 0)
        self.down = {}

    def mask(self):
        return sum(bit for name, bit in MASKS if self.xkb.xkb_state_mod_name_is_active(self.state, name, EFFECTIVE) == 1) if self.state else 0

    def key(self, code, down):
        """(what it is, what is held with it). A key that comes up is what it was when it went down."""
        if not self.state:
            return 0, 0
        mask = self.mask()
        if down:
            sym = self.xkb.xkb_state_key_get_one_sym(self.state, code + 8)
            self.down[code] = key_id(sym, self.xkb.xkb_keysym_to_utf32(sym))
        what = self.down.get(code, 0) if down else self.down.pop(code, 0)
        if not self.told:                       # a desktop that does not say: work it out
            self.xkb.xkb_state_update_key(self.state, code + 8, int(down))
        return what, mask
