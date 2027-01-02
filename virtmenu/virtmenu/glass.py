"""Draws the monitors of a VM as one picture, or one of them alone, and gives them the mouse and the keyboard."""
import ctypes
import time

import cairo
from gi.repository import Gdk, GLib, Gtk

from . import unseen_window
from .arrange import arrange, fit, nearest
from .beyond import CARD, SHOW, Beyond
from .debug import log
from .displays import HoldKeys
from .distro import HOST
from .picture_memory import BUTTON, CURSOR_PIXELS, MOVE_BY, MOVE_TO, READING, WHEEL
from .ui import on_a_monitor

GL = None                                       # PyOpenGL, once something draws with it, see load_gl()


def load_gl():
    """PyOpenGL takes 10 MB and almost 0.1 seconds. Most of the time no VM shows its graphics card's picture, so it is only loaded with the first Glass."""
    global GL
    if GL is None:
        from OpenGL import GL as loaded
        GL = loaded


BUTTONS = {1: 1, 2: 2, 3: 3, 8: 4, 9: 5}
VERTEX = """#version 150
out vec2 at; uniform vec4 place;
void main() { vec2 p = vec2(gl_VertexID & 1, gl_VertexID >> 1); at = vec2(p.x, p.y);
  gl_Position = vec4(place.x + p.x * place.z, place.y - p.y * place.w, 0, 1); }"""
FRAGMENT = """#version 150
in vec2 at; out vec4 c; uniform sampler2D t; uniform float solid;
void main() { c = texture(t, at); c.a = max(c.a, solid); }"""


CALLS = 0.3                                     # how far to each side of the middle the upper edge calls the bar, as a part of the width
BACK = 36 / 255, 36 / 255, 40 / 255                 # as in All Shot's combined pictures


class Head:
    """One monitor of the VM: its memory, and whether pictures come."""

    def __init__(self, index, memory):
        self.index, self.memory = index, memory
        self.seen_beat, self.seen_at, self.moving, self.arrived = None, 0.0, False, time.monotonic()

    def look(self, now):
        """What the memory says now, and whether the helper in the VM is alive."""
        s = self.memory.state()
        if s and s[0] != self.seen_beat:
            self.moving = self.seen_beat is not None    # the first look can find what a stopped helper left behind
            self.seen_beat, self.seen_at = s[0], now
        return s, bool(s and now - self.seen_at < 3)

    def has_picture(self):
        """Whether a picture of this monitor has come, and the helper goes on sending. False while the monitor only has a size."""
        s = self.memory.state()
        return bool(s and s[3] and s[4])

    def shape(self):
        """(width, height, place on the VM's desktop) of this monitor, or None while the helper has not told its size. See arrange()."""
        s = self.memory.state()
        return (s[1], s[2], self.memory.place()) if s and s[1] and s[2] else None


class Drawn:
    """What one glass has of a monitor on the graphics card."""

    def __init__(self):
        self.textures = [int(x) for x in GL.glGenTextures(2)]
        self.size, self.state, self.pointer, self.stale_small = (0, 0), None, None, True


class Glass(Gtk.GLArea):
    """The area of the window where the VM's screens are drawn, and where the mouse and the keyboard are picked up for the VM.

    It draws with OpenGL, because a large picture that is new many times a second has to be scaled by the graphics card. All positions
    come from view(). Drawing and mouse both use it, so a click always lands on what is seen there.
    """
    def __init__(self, pane, heads=(), first=None):
        """first: for a further window of the same view, the area in the main window. That one has the keyboard and the clock for both, see spread.py."""
        load_gl()
        super().__init__(can_focus=True, hexpand=True, vexpand=True, auto_render=False)
        self.pane, self.heads, self.drawn = pane, list(heads), {}
        self.shape = self.program = self.warped = None      # the pointer that shows, the drawing program, where our own jump goes
        self.laid, self.locked, self.frames, self.uploads, self.error, self.renderer = [], False, 0, 0.0, "", ""
        self.set_required_version(3, 2)
        self.inside = False                     # whether the mouse is over it
        self.keeper = None                      # what holds the drawing of the whole window back while nobody can see it, see unseen_window.py
        self.connect("realize", self._gl_start)
        self.connect("unrealize", self._gl_stop)
        self.connect("render", self._render)
        self.connect("resize", lambda *_: self.queue_render())
        E = Gdk.EventMask
        self.add_events(E.POINTER_MOTION_MASK | E.BUTTON_PRESS_MASK | E.BUTTON_RELEASE_MASK | E.SCROLL_MASK | E.SMOOTH_SCROLL_MASK |
                        E.KEY_PRESS_MASK | E.KEY_RELEASE_MASK | E.FOCUS_CHANGE_MASK | E.ENTER_NOTIFY_MASK | E.LEAVE_NOTIFY_MASK)
        self.connect("motion-notify-event", self._motion)
        self.connect("button-press-event", self._button)
        self.connect("button-release-event", self._button)
        self.connect("scroll-event", self._scroll)
        self.connect("key-press-event", self._key)
        self.connect("key-release-event", self._key)
        self.connect("focus-out-event", self._focus_out)
        self.connect("enter-notify-event", self._entered)
        self.connect("leave-notify-event", self._left)
        self.first, self.only = first, None     # only: which screen a further window shows
        if not first:
            self.add_tick_callback(lambda *_: self.pane.tick())
        self.keys, self.at = HoldKeys(self), (0, 0)
        self.changing = False                   # while the picture changes to the VM's next screen, see _show_next()
        self.warped_at = 0.0                    # when that jump was asked for
        self.taking = False                     # whether this further window has taken the keyboard from the main one, see lock()
        self.beyond = None                      # while the VM's pointer is on a monitor of the VM's own card, see beyond.py
        self.clicks = 0                         # how many are in the log since the monitors last moved, see _note_click()

    def _entered(self, _w, e):
        self.inside = True
        return self._show_shape(True, (e.x, e.y))

    def _left(self, *_):
        self.inside = False
        return False

    def show_heads(self, heads):
        """Draw these monitors from now on. Called often, so it does nothing when they are the same as before."""
        if heads != self.heads:
            self.heads = list(heads)
            self.queue_render()

    def news(self):
        """Is there something new to draw?"""
        for h in self.heads:
            s, d = h.memory.state(), self.drawn.get(h)
            if s and s[3] and s[4] and (d is None or s[1:5] != d.state):
                return True
        return self.locked and not self.beyond or self.view() != self.laid      # it also became known where the monitors stand

    # -- drawing -----------------------------------------------------------

    def _gl_start(self, _area):
        """Prepare the drawing on the graphics card. Runs each time the area gets a new place on the screen to draw on, so nothing from
        before may be expected to be there. What goes wrong is kept in self.error, which the pane then shows to the person."""
        self.make_current()
        self.keeper = unseen_window.Keeper.of(self.get_toplevel())
        err = self.get_error()
        if err:
            self.error = f"{HOST}'s graphics driver cannot draw this: {err.message}"
            log.error(self.error)
            return
        self.renderer = " / ".join(GL.glGetString(x).decode(errors="replace") for x in (GL.GL_RENDERER, GL.GL_VERSION))
        log.info("Direct Access: drawing with %s", self.renderer)
        self.program = GL.glCreateProgram()
        for kind, src in ((GL.GL_VERTEX_SHADER, VERTEX), (GL.GL_FRAGMENT_SHADER, FRAGMENT)):
            s = GL.glCreateShader(kind)
            GL.glShaderSource(s, src)
            GL.glCompileShader(s)
            GL.glAttachShader(self.program, s)
            if not GL.glGetShaderiv(s, GL.GL_COMPILE_STATUS):
                self.error = f"{HOST}'s graphics driver refused a drawing step: " + GL.glGetShaderInfoLog(s).decode(errors="replace")
                log.error(self.error)
                self.program = None
                return
        GL.glLinkProgram(self.program)
        self.place = GL.glGetUniformLocation(self.program, "place")
        self.solid = GL.glGetUniformLocation(self.program, "solid")
        self.vao = GL.glGenVertexArrays(1)
        self.drawn = {}

    def _gl_stop(self, _area):
        """Give back what _gl_start() and _render() took on the graphics card. The pictures go too, and the next _render() sends them afresh."""
        if self.get_context() is None:
            # An area that is destroyed directly, and not with its window, has lost its drawing context already, and all this went with it. The numbers below would then mean
            # things of another area, which would lose its picture.
            self.program, self.drawn = None, {}
            return
        self.make_current()
        if self.program:
            for d in self.drawn.values():
                GL.glDeleteTextures(d.textures)
            GL.glDeleteVertexArrays(1, [self.vao])
            GL.glDeleteProgram(self.program)
            self.program, self.drawn = None, {}

    def view(self):
        """[(monitor, x, y, width, height)]: where each one is in this area, in the area's own units."""
        shown = [(h, s) for h in self.heads if (s := h.shape())]
        places, (w, h) = arrange([s for _h, s in shown])
        if not w or not h:
            return []
        a = self.get_allocation()
        placed = fit(places, (w, h), (a.width, a.height), self._full_screen())
        return [(head, *place) for (head, _s), place in zip(shown, placed)]

    def whole(self):
        """(width, height) of all that is shown together, or None before the VM has told it. Only its proportions matter: the picture's
        area takes the same shape, see displays.Shaped."""
        size = arrange([s for h in self.heads if (s := h.shape())])[1]
        return size if size[0] and size[1] else None

    def _ground(self, several):
        """The colour where no picture is. In the normal window it is the window's own, so that nothing black surrounds the picture. In full
        screen it is black, or grey behind several screens, so that a black one can be told from no screen."""
        if self._full_screen():
            return BACK if several else (0, 0, 0)
        ok, c = self.get_style_context().lookup_color("theme_bg_color")
        return (c.red, c.green, c.blue) if ok else (0.96, 0.96, 0.96)

    def _full_screen(self):
        """Whether the window around this area is full screen now. The window itself is asked, instead of keeping a note of it here,
        so that it is also right for a picture that connects again meanwhile, and when the desktop ends full screen by itself."""
        win = self.get_toplevel().get_window()
        return bool(win and win.get_state() & Gdk.WindowState.FULLSCREEN)

    def _upload(self, m, d, state):
        """Bring the newest picture of a monitor from the shared memory to the graphics card. Returns whether that worked.

        The helper writes into several slots in turn. READING tells it which slot is being read here, so that it leaves that one alone and
        no picture is half old and half new.
        """
        _beat, w, h, _slots, _seq, latest, _fault = state
        for _ in range(4):                      # claim the newest slot; the VM may just have moved on
            m.put(READING, latest + 1)
            now = m.state()
            if not now or not now[3] or now[1:3] != (w, h):
                return False
            if now[5] == latest:
                break
            latest = now[5]
        GL.glBindTexture(GL.GL_TEXTURE_2D, d.textures[0])
        GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 4)
        data = ctypes.c_void_p(m.base + m.frame(w, h, latest))
        if d.size != (w, h):
            GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGBA8, w, h, 0, GL.GL_BGRA, GL.GL_UNSIGNED_BYTE, data)
            for p, v in ((GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR), (GL.GL_TEXTURE_WRAP_S, GL.GL_CLAMP_TO_EDGE),
                         (GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE)):
                GL.glTexParameteri(GL.GL_TEXTURE_2D, p, v)
            d.size = (w, h)
        else:
            GL.glTexSubImage2D(GL.GL_TEXTURE_2D, 0, 0, 0, w, h, GL.GL_BGRA, GL.GL_UNSIGNED_BYTE, data)
        m.put(READING, 0)
        d.state, d.stale_small = (w, h, state[3], now[4]), True
        return True

    def _render(self, _area, _ctx):
        """Draw everything once: the grey ground, each monitor in its place, and the VM's pointer while the mouse is locked.

        GTK calls this after queue_render(). A picture goes to the graphics card only when it is a new one, because that is the slow part.
        """
        if not self.program:
            return True
        scale, a = self.get_scale_factor(), self.get_allocation()
        GL.glViewport(0, 0, a.width * scale, a.height * scale)
        before, view = self.laid, self.view()
        self.laid = view
        if before and view != before:
            GLib.idle_add(self._aim_again)
        GL.glClearColor(*self._ground(len(view) > 1), 1)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT)
        for gone in [h for h in self.drawn if h not in self.heads]:
            GL.glDeleteTextures(self.drawn.pop(gone).textures)
        GL.glUseProgram(self.program)
        GL.glBindVertexArray(self.vao)
        for head, x, y, w, h in view:
            m, s = head.memory, head.memory.state()
            d = self.drawn.get(head) or self.drawn.setdefault(head, Drawn())
            if s and s[3] and s[4] and s[1:5] != d.state:
                began = time.monotonic()
                if self._upload(m, d, s):
                    self.frames += 1
                    self.uploads += time.monotonic() - began
            if not d.state:                     # its place is there, but no picture yet
                GL.glEnable(GL.GL_SCISSOR_TEST)
                GL.glScissor(round(x * scale), round((a.height - y - h) * scale), round(w * scale), round(h * scale))
                GL.glClearColor(0, 0, 0, 1)
                GL.glClear(GL.GL_COLOR_BUFFER_BIT)
                GL.glDisable(GL.GL_SCISSOR_TEST)
                continue
            GL.glBindTexture(GL.GL_TEXTURE_2D, d.textures[0])
            # Much smaller than the original: average, or thin lines vanish.
            small = min(w / d.size[0], h / d.size[1]) * scale < 0.75
            if small and d.stale_small:
                GL.glGenerateMipmap(GL.GL_TEXTURE_2D)
                d.stale_small = False
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR_MIPMAP_LINEAR if small else GL.GL_LINEAR)
            self._quad(a, x, y, w, h, 1.0)
        if self.locked and not self.beyond:
            for head, x, y, w, h in view:
                d = self.drawn.get(head)
                if d and d.state:
                    self._draw_pointer(a, head.memory, d, x, y, w / d.size[0], h / d.size[1])
        return True

    def _quad(self, a, x, y, w, h, solid):
        """Draw the picture that was bound last into this rectangle, given in the area's own units. OpenGL counts from -1 to 1 with the
        upper edge at 1, so it is converted here. solid: 1 ignores the picture's transparency, 0 keeps it, for the pointer."""
        GL.glUniform4f(self.place, 2 * x / a.width - 1, 1 - 2 * y / a.height, 2 * w / a.width, 2 * h / a.height)
        GL.glUniform1f(self.solid, solid)
        GL.glDrawArrays(GL.GL_TRIANGLE_STRIP, 0, 4)

    def _draw_pointer(self, a, m, d, x, y, across, down):
        """The VM's pointer, while the mouse belongs to the VM. across and down: how much its screen is enlarged in each direction."""
        seq, visible, cx, cy, hx, hy, w, h = m.cursor()
        if not visible or not w or seq & 1:
            return
        GL.glBindTexture(GL.GL_TEXTURE_2D, d.textures[1])
        if d.pointer != seq:
            GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGBA8, w, h, 0, GL.GL_BGRA, GL.GL_UNSIGNED_BYTE, ctypes.c_void_p(m.base + CURSOR_PIXELS))
            for p in (GL.GL_TEXTURE_MIN_FILTER, GL.GL_TEXTURE_MAG_FILTER):
                GL.glTexParameteri(GL.GL_TEXTURE_2D, p, GL.GL_LINEAR)
            d.pointer = seq
        GL.glEnable(GL.GL_BLEND)
        GL.glBlendFunc(GL.GL_ONE, GL.GL_ONE_MINUS_SRC_ALPHA)
        self._quad(a, x + (cx - hx) * across, y + (cy - hy) * down, w * across, h * down, 0.0)
        GL.glDisable(GL.GL_BLEND)

    def _show_shape(self, again=False, at=None):
        """Ubuntu's pointer takes the shape of the VM's pointer, so the two never drift apart."""
        win = self.get_window()
        if win is None:
            return
        self.at = at or self.at
        found = self._point(*self.at)
        want, m = "blank" if self.locked else "arrow", found and found[0].memory
        if m and not self.locked and self.drawn.get(found[0]):
            seq, visible, _x, _y, hx, hy, w, h = m.cursor()
            # Never without a pointer: the VM hides its own while it is on another monitor, and the way out needs one.
            if visible and w:
                want = (found[0].index, seq)
        if (want == self.shape and not again) or (isinstance(want, tuple) and want[1] & 1):
            return
        self.shape, d = want, self.get_display()
        if isinstance(want, tuple):
            raw = bytearray(m.map[CURSOR_PIXELS:CURSOR_PIXELS + w * h * 4])
            pic = cairo.ImageSurface.create_for_data(raw, cairo.FORMAT_ARGB32, w, h)
            win.set_cursor(Gdk.Cursor.new_from_surface(d, pic, hx, hy))
        else:
            win.set_cursor(Gdk.Cursor.new_from_name(d, "none" if want == "blank" else "default"))

    # -- keyboard and mouse ------------------------------------------------

    def _point(self, x, y):
        """(monitor, x, y in its pixels) of the place under the pointer, or of the closest one."""
        view = self.view()
        if not view:
            return None
        head, left, top, w, h = view[nearest([v[1:] for v in view], x, y)]
        shape = head.shape()
        if not shape or not w or not h:
            return None
        gw, gh = shape[:2]
        return head, min(max(int((x - left) * gw / w), 0), gw - 1), min(max(int((y - top) * gh / h), 0), gh - 1)

    def _aim(self, x, y):
        """Tell the VM where the pointer is: the monitor and the place on it, in that monitor's own pixels."""
        found = self._point(x, y)
        if found:
            self.pane.memory.send(MOVE_TO, found[1], found[2], found[0].index + 1)

    def has_pointer(self):
        """Whether this computer's pointer is over this area now."""
        win = self.get_window()
        if not win or not self.get_mapped():
            return False
        _w, x, y, _m = win.get_device_position(self.get_display().get_default_seat().get_pointer())
        a = self.get_allocation()               # its window is the one around it
        return a.x <= x < a.x + a.width and a.y <= y < a.y + a.height

    def _aim_again(self):
        """The screens are drawn elsewhere now, for example since full screen began, so the pointer is over another place of the VM without
        having moved. Tell the VM, or a click would still go to the old place."""
        win = self.get_window()
        if win and self.keys.over and not self.locked and self.get_mapped():
            _w, x, y, _m = win.get_device_position(self.get_display().get_default_seat().get_pointer())
            a = self.get_allocation()
            if a.x <= x < a.x + a.width and a.y <= y < a.y + a.height:      # its window is the one around it
                self.at = x - a.x, y - a.y
                self._aim(*self.at)
        return False

    def _motion(self, _w, e):
        """The mouse moved. Normally the VM gets the place, so both pointers stay together. While locked it gets only how far the mouse
        moved, which is what games want, and the pointer here is brought back to the middle before it reaches an edge."""
        self.at = e.x, e.y
        if self.first:
            self.first.keys._moved()            # the mouse is still over the VM, so the keyboard stays held for it
        if self.locked:
            a = self.get_allocation()
            mid = a.width // 2, a.height // 2
            if time.monotonic() - self.warped_at > 0.3:     # no event came for that jump, for example because the pointer was there already
                self.warped = None
            if self.warped and abs(e.x - mid[0]) + abs(e.y - mid[1]) < abs(e.x - self.last[0]) + abs(e.y - self.last[1]):
                # Our own jump back to the middle. The hand can have moved on meanwhile, and GTK then tells of both in one event. So only the way from the
                # middle counts. Else the jump itself would be taken for a movement, and the VM's pointer would fly back.
                self.last, self.warped = mid, None
            dx, dy = round(e.x - self.last[0]), round(e.y - self.last[1])
            self.last = (e.x, e.y)
            if self.beyond:
                if self._move_beyond(dx, dy):
                    return True                 # it is back, and the pointer is no longer held
            elif dx or dy:
                self.pane.memory.send(MOVE_BY, dx, dy)
            if not self.warped and (abs(e.x - mid[0]) > a.width / 4 or abs(e.y - mid[1]) > a.height / 4):
                self._to_middle()
            return True
        self._aim(e.x, e.y)
        self._go_beyond(e.x, e.y)
        return False                            # the full screen tab wants to know too

    # The way onto the VM's own monitors, see beyond.py

    def _neighbours(self):
        """The arrangement for that way, or None when there is none now: the person has not turned it on, this is not full screen, or several screens show."""
        view, pane = self.view(), self.pane
        choice = pane.at_edge()
        if not choice or len(view) != 1 or not self._full_screen():
            return None
        shown = view[0][0]
        real = lambda h: h.index not in pane.simulated or h.index in pane.on_desk       # one without a monitor of its own can show on one, see Spread.arrange()
        if choice == CARD and not real(shown):  # what stands beside a simulated screen on the desktop does not stand beside it in the room
            return None
        way = Beyond(shown, [h for h in pane.heads if h is not shown and not pane.elsewhere(self, h) and (choice == SHOW or real(h))])
        return way if len(way.heads) > 1 else None

    def _host_goes_on(self, side):
        """Whether this computer has a monitor of its own behind this edge, at the place of the pointer. Its pointer then goes there, as always."""
        d = self.get_display()
        _s, x, y = d.get_default_seat().get_pointer().get_position()
        g = d.get_monitor_at_window(self.get_window()).get_geometry()
        x = x if not side[0] else g.x - 1 if side[0] < 0 else g.x + g.width
        y = y if not side[1] else g.y - 1 if side[1] < 0 else g.y + g.height
        return on_a_monitor(d, x, y)

    def _go_beyond(self, x, y):
        """The pointer touches an edge: if the VM has a monitor of its own there, go on to it. The middle of the upper edge belongs to the bar of full screen, which must
        always come when it is called. A monitor above is reached beside it."""
        a = self.get_allocation()
        side = (-1, 0) if x < 1 else (1, 0) if x >= a.width - 1 else (0, 1) if y >= a.height - 1 else (0, -1) if y < 1 and abs(x / a.width - 0.5) > CALLS else None
        if not side or not (way := self._neighbours()) or self._host_goes_on(side):
            return
        _h, left, top, w, h = self.view()[0]
        if way.leave(min(max((x - left) / w, 0), 1), min(max((y - top) / h, 0), 1), side):
            self.lock(True, way)
            if self.locked:
                head = way.place()[0]
                self._move_beyond(0, 0)
                if self.pane.at_edge() == SHOW:
                    self._show_next(way, head)
                else:
                    log.info("The mouse goes on to monitor %d, which is plugged into the VM's card", head.index + 1)

    def _show_next(self, way, head):
        """This monitor shows the VM's next screen from now on. The pointer stays held until the desktop has noticed that it is, because only then can it be put on
        the other side of the picture. What the hand does meanwhile counts, too."""
        self.changing = True
        self.pane.show_next(head.index, self)

        def there():
            self.changing = False
            if self.beyond is way:              # else the person took the mouse back in the meantime
                now, across, down = way.share()
                if now is not head:             # already on to a third one
                    self.pane.show_next(now.index, self)
                view = self.view()
                _h, left, top, w, h = view[0] if view else (None, 0, 0, 1, 1)
                self.come_back((left + across * w, top + down * h) if view else None)
            return False
        GLib.timeout_add(120, there)

    def _move_beyond(self, dx, dy):
        """The hand moved while the VM's pointer is on another monitor. True when it came back to the screen that shows here."""
        way = self.beyond
        view = self.view()
        if not view:
            return False
        _h, left, top, w, h = view[0]
        if self.changing and way.crosses_back(dx * way.rects[0][2] / w, dy * way.rects[0][3] / h):
            return False                        # a trembling hand. The picture has just begun to change, and would change back
        back = way.move(dx * way.rects[0][2] / w, dy * way.rects[0][3] / h)     # as fast as over the picture, whatever size that has
        if back is None:
            head, x, y = way.place()
            self.pane.memory.send(MOVE_TO, x, y, head.index + 1)
            return False
        self.come_back((left + back[0] * w, top + back[1] * h))
        return True

    def come_back(self, at=None):
        """This computer's pointer appears again: at this place, or where it was held."""
        if at:
            self._put_pointer(*at)              # while it is still held, because the desktop lets a program move a hidden pointer only
        self.lock(False)
        if at:
            self.at = at
            self._aim(*at)

    def look_beyond(self, alive):
        """Runs all the time while the pointer is out there: end it when its way is gone. A VM that hangs, a monitor that was unplugged or full screen that
        ended must not keep the mouse. alive: whether the helper in the VM answers."""
        if self.beyond and not self.changing and not (alive and self.beyond.same(self._neighbours())):
            log.info("The mouse comes back, because the way to the VM's own monitor is gone")
            self.come_back()

    def _to_middle(self):
        """Put Ubuntu's pointer in the middle of the area. That causes a motion event of its own, which _motion() must not send to the VM,
        so the place is remembered in self.warped."""
        a = self.get_allocation()
        self.warped, self.warped_at = (a.width // 2, a.height // 2), time.monotonic()
        self._put_pointer(*self.warped)

    def _put_pointer(self, x, y):
        """Move Ubuntu's pointer to this place of the area."""
        a, win = self.get_allocation(), self.get_window()
        _o, left, top = win.get_origin()
        dev = self.get_display().get_default_seat().get_pointer()
        dev.warp(win.get_screen(), round(left + a.x + x), round(top + a.y + y))     # its window is the one around it

    def _button(self, _w, e):
        """A mouse button went down or up. The place is sent first, because the pointer can have come here without a motion event."""
        if e.type in (Gdk.EventType._2BUTTON_PRESS, Gdk.EventType._3BUTTON_PRESS):
            return True                         # GTK's extra events; the VM counts clicks itself
        self.grab_focus()
        if e.button in BUTTONS:
            if not self.locked:
                self._aim(e.x, e.y)
                if e.type == Gdk.EventType.BUTTON_PRESS:
                    self._note_click(e.x, e.y)
            self.pane.memory.send(BUTTON, BUTTONS[e.button], int(e.type == Gdk.EventType.BUTTON_PRESS))
        return True

    def _note_click(self, x, y):
        """Put the first clicks into the log, with the place that the VM was told and the one where its pointer then shows. When the mouse is
        off, the difference tells whether the monitor, the place or the scale is wrong. Only a few, until the monitors stand elsewhere."""
        found = self._point(x, y)
        if not found or self.clicks >= 8:
            return
        self.clicks += 1
        head, there_x, there_y = found
        before = head.memory.state()

        def look():
            _seq, visible, now_x, now_y, *_rest = head.memory.cursor()
            log.info("Click on monitor %d at %d, %d. The VM shows its pointer %s", head.index + 1, there_x, there_y,
                     f"at {now_x}, {now_y}" if visible else "elsewhere, or draws it into the picture")
            GLib.timeout_add(850, answered)
            return False

        def answered():
            """A click that changed nothing on the screen has perhaps not reached the program there, although the pointer is right."""
            now = head.memory.state()
            log.info("One second after that click, the VM had sent %s", "no new picture" if not before or not now or now[4] == before[4] else "new pictures")
            return False
        GLib.timeout_add(150, look)             # the VM needs a moment to move it

    def _scroll(self, _w, e):
        """The wheel turned. 120 is one notch for Windows and Linux. Touchpads send parts of a notch, older mice only a direction."""
        ok, dx, dy = e.get_scroll_deltas()
        if not ok:
            dx, dy = {Gdk.ScrollDirection.UP: (0, -1), Gdk.ScrollDirection.DOWN: (0, 1), Gdk.ScrollDirection.LEFT: (-1, 0),
                      Gdk.ScrollDirection.RIGHT: (1, 0)}.get(e.direction, (0, 0))
        if round(dy * 120):
            self.pane.memory.send(WHEEL, -round(dy * 120), 0)
        if round(dx * 120):
            self.pane.memory.send(WHEEL, 0, round(dx * 120))
        return True

    def _key(self, _w, e):
        """A key went down or up. Everything goes to the VM, except for Scroll Lock, which locks the mouse, and F11, which is full screen.
        Hardware codes are 8 higher here than the Linux key codes that press() takes, a rule from the X server."""
        down = e.type == Gdk.EventType.KEY_PRESS
        if e.keyval == Gdk.KEY_Scroll_Lock:
            if down:
                self.pane.lock(not self.pane.locked)        # it can be held in another window of the same view
            return True
        if e.keyval == Gdk.KEY_F11:
            return False                        # full screen. The window sees every key first and acts on this one, see App._key()
        self.pane.press(e.hardware_keycode - 8, down)
        return True

    def lock(self, on, beyond=None):
        """For games: the mouse and every key go to the VM until Scroll Lock is pressed again. beyond: the same while the VM's pointer is on a monitor of its own
        card, where it gets places instead of movements. Whatever ends one of them ends the other."""
        seat = self.get_display().get_default_seat()
        self.keys.pause = on
        self.keys.release()
        if on:
            blank = Gdk.Cursor.new_from_name(self.get_display(), "none")
            if self.first:                      # the desktop holds the mouse only for a window that has the keyboard, so this one needs it now
                self.first.keys.pause = self.taking = True
                self.first.keys.release()
                self.get_toplevel().take_keys(True)
            if seat.grab(self.get_window(), Gdk.SeatCapabilities.ALL, True, blank, None, None) != Gdk.GrabStatus.SUCCESS:
                self.keys.pause = False
                self._keys_back()
                self.keys.look()
                return
            self.last = self.at                 # where the pointer is before it goes to the middle
            self.locked, self.beyond = True, beyond
            self._to_middle()
        else:
            seat.ungrab()
            self.locked, self.beyond, self.changing = False, None, False
            self.keys.look()
            self._keys_back()
        self._show_shape(True)
        self.queue_render()

    def _keys_back(self):
        """On a further monitor: the main window has the keyboard again, as always."""
        if self.first and self.taking:
            self.first.keys.pause = self.taking = False
            self.get_toplevel().take_keys(False)

    def _focus_out(self, *_):
        """The keyboard goes elsewhere. Keys that are down are let go in the VM, which would not see them come up, and the mouse is freed."""
        self.pane.let_go()
        if any(g.taking and g is not self for g in self.pane.glasses()):
            return False                        # it only goes to the area on another monitor that holds the mouse now
        if self.pane.locked:
            self.pane.lock(False)
        return False
