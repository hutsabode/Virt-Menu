"""QEMU Screen gives back the memory of every picture, and of a display that was closed. In virtual-virtman 1.60.0 it kept both for good, about 0.1 GB with each change to another VM.

A stand-in for QEMU speaks the real D-Bus over real sockets here, because the leak was in how GLib and Python hand a message over, which no simpler stand-in would show."""
import gc
import os
import socket
import threading
import time
import weakref

import pytest
from gi.repository import Gio, GLib

from virtmenu import qemu_screen as q

W, H = 1280, 800
SIZE = W * H * 4


def used():
    """MB that this program has for itself now."""
    with open("/proc/self/status") as f:
        return int(next(line for line in f if line.startswith("RssAnon")).split()[1]) / 1024


def until(fn, seconds=10):
    end = time.monotonic() + seconds
    while not fn() and time.monotonic() < end:
        time.sleep(0.01)
    assert fn()


class Qemu:
    """The end of the line that is in QEMU. It stands in for libvirt's object of the VM, too, which opens the line."""

    def __init__(self):
        self.pictures, self.answered, self.line = None, 0, None
        self.context = GLib.MainContext.new()
        self.loop = GLib.MainLoop.new(self.context, False)
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        self.context.push_thread_default()
        self.loop.run()

    def openGraphicsFD(self, _index, _flags):
        mine, theirs = socket.socketpair()
        threading.Thread(target=self._meet, args=(mine,), daemon=True).start()
        return theirs.detach()

    def isActive(self):
        return True

    def _in_loop(self, fn):
        source = GLib.idle_source_new()
        source.set_callback(lambda *_: fn() and False)
        source.attach(self.context)

    def _meet(self, sock):
        flags = Gio.DBusConnectionFlags.AUTHENTICATION_SERVER | Gio.DBusConnectionFlags.DELAY_MESSAGE_PROCESSING
        line = Gio.DBusConnection.new_sync(q._stream(sock.detach()), Gio.dbus_generate_guid(), flags, None, None)

        def asked(connection, message, incoming):
            if not incoming or message.get_message_type() != Gio.DBusMessageType.METHOD_CALL:
                return message
            if message.get_member() == "RegisterListener":
                fd = message.get_unix_fd_list().get(0)
                threading.Thread(target=self._listener, args=(fd,), daemon=True).start()
            answer = Gio.DBusMessage.new_method_reply(message)
            if message.get_member() == "Get":   # whether the mouse takes places
                answer.set_body(GLib.Variant("(v)", (GLib.Variant("b", True),)))
            connection.send_message(answer, Gio.DBusSendMessageFlags.NONE)
            return None
        line.add_filter(asked)
        line.start_message_processing()
        self.line = line                        # kept, or it would close

    def _listener(self, fd):
        self.pictures = Gio.DBusConnection.new_sync(q._stream(fd), Gio.dbus_generate_guid(), Gio.DBusConnectionFlags.AUTHENTICATION_SERVER, None, None)
        self.send("Scanout", "(uuuuay)", W, H, W * 4, q.XRGB, bytes(SIZE))

    def send(self, method, kind, *values):
        """As QEMU does it: the next one does not wait for the answer."""
        *numbers, data = values
        body = GLib.Variant.new_tuple(*(GLib.Variant(k, n) for k, n in zip(kind[1:], numbers)), GLib.Variant.new_from_bytes(GLib.VariantType("ay"), GLib.Bytes.new(data), True))

        def answered(c, result):
            c.call_finish(result)
            self.answered += 1
        self._in_loop(lambda: self.pictures.call(None, f"{q.ROOT}/Listener", q.LISTENS, method, body, None, Gio.DBusCallFlags.NONE, -1, None, answered))


@pytest.fixture
def qemu():
    vm = Qemu()
    yield vm
    vm.loop.quit()


def opened(vm):
    vm.answered, vm.pictures = 0, None
    f = q.Feed("a", lambda: vm, 0)
    until(lambda: f.count and vm.answered)
    assert f.smooth and f.size == (W, H)        # over the line, and not as single pictures
    return f


def test_pictures_go_again_after_they_were_shown(qemu):
    f = opened(qemu)
    one = os.urandom(SIZE)
    for n in range(60):
        if n == 10:                             # by then, every buffer on the way has its size
            before = used()
        qemu.send("Update", "(iiiiuuay)", 0, 0, W, H, W * 4, q.XRGB, one)
        until(lambda: qemu.answered == n + 2)
    assert f.count == 61 and bytes(f.pixels) == one
    f.close()
    f.thread.join(5)
    assert used() - before < 10 * SIZE / 2 ** 20            # 50 pictures came meanwhile, and none of them may stay


def test_every_picture_arrives_in_its_order(qemu):
    f, seen = opened(qemu), []
    f.watch(lambda _area: seen.append(bytes(f.pixels[0:1])))
    for n in range(1, 40):                      # without waiting for the answers
        qemu.send("Update", "(iiiiuuay)", 0, 0, 1, 1, 4, q.XRGB, bytes([n] * 4))
    until(lambda: len(seen) == 39)
    assert seen == [bytes([n]) for n in range(1, 40)]
    f.close()
    f.thread.join(5)


def test_a_closed_display_leaves_nothing_behind(qemu):
    """The feed itself goes, and with it its picture. Open files are not counted, because the stand-in has some of its own in this program."""
    for _ in range(4):
        f = opened(qemu)
        gone = weakref.ref(f)
        f.close()
        f.thread.join(5)
        assert not f.thread.is_alive()
        del f
        gc.collect()
        until(lambda: gone() is None)


def test_an_unknown_picture_ends_the_line(qemu, monkeypatch):
    """Then libvirt's single pictures take over, as before."""
    monkeypatch.setattr(q.Feed, "_by_pictures", lambda self: None)
    f = opened(qemu)
    qemu.send("Scanout", "(uuuuay)", W, H, W * 4, 0x12345678, bytes(SIZE))
    f.thread.join(5)
    assert not f.thread.is_alive() and isinstance(f.failed, ValueError)


def test_a_screenshot_works_while_a_picture_is_on_its_way():
    """ScreenView.take_screenshot() takes "waiting" for the widget that covers a picture, as Direct Access has it. A display without one must not use that name for something else."""
    import inspect

    from virtmenu import qemu_pane
    assert "self.waiting" not in inspect.getsource(qemu_pane.QemuPane)


def test_a_hidden_screen_rests_and_comes_back(qemu, monkeypatch):
    """QEMU sends every change to whoever has the line. When nobody looks, the line is closed. The last picture stays, and the present one comes when somebody looks again."""
    monkeypatch.setattr(q, "DOZE", 0.2)
    qemu.ID, asked = lambda: 7, []
    f, look = opened(qemu), lambda _area: None
    monkeypatch.setattr(f, "_send", lambda _on, method, *_a: asked.append(method))
    f.watch(look)
    time.sleep(0.5)
    assert not f.dozing and f.console           # somebody looks
    f.watch(look, False)
    until(lambda: f.packed)
    assert f.dozing and f.pixels is None and not f.console and f.count and f.size == (W, H) and len(f.packed) < SIZE / 20
    f.resize(1024, 768)                         # nobody can be asked now
    before = f.count
    f.watch(look)
    assert bytes(f.pixels) == bytes(SIZE)       # at once
    until(lambda: f.count > before)             # over a new line
    assert f.smooth and not f.dozing and f.packed is None
    until(lambda: asked)
    assert asked == ["SetUIInfo"]
    f.watch(look, False)
    time.sleep(0.05)
    f.watch(look)                               # back in time
    time.sleep(0.5)
    assert not f.dozing
    f.watch(look, False)
    until(lambda: f.packed)
    qemu.ID = lambda: 8                         # started again meanwhile, so whoever shows it has to take a new feed
    f.poke.set()
    until(lambda: f.over)
    assert f.why
    f.thread.join(5)


def test_a_resting_screen_can_be_closed(qemu, monkeypatch):
    monkeypatch.setattr(q, "DOZE", 0.1)
    qemu.ID = lambda: 7
    f = opened(qemu)
    until(lambda: f.packed)                     # nobody ever looked
    f.close()
    f.thread.join(5)
    assert not f.thread.is_alive()
