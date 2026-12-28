"""The Virt Menu helper over its private network. Copied from Virt Menu 1.2.0. Only one program can listen.

helper/link.c in the VM is the other end. What arrives is laid out like the shared memory, so that the rest of
the program does not need to know the difference. The VM's address is fixed by libvirt, and other VMs cannot
reach this network's VMs. Everything received is checked, because a VM is not trusted.
"""
import ctypes
import mmap
import queue
import socket
import struct
import threading
import time

import logging
from .virtmenu_memory import (ADAPTER, CURSOR, CURSOR_PIXELS, GUEST, IN_HEAD, IN_TAIL, LOG, LOG_SIZE, MAGIC, READING, Memory)

log = logging.getLogger("allshot")
HOST, PORT = "10.213.77.1", 47800
SIZE = 128 << 20
HELLO = b"VMLINK1\0"
STATE, ROWS, SHOW, POINTER, TEXT = 1, 2, 3, 4, 5
BEAT, INPUT, SHOWN = 1, 2, 3


class LinkMemory(Memory):
    def __init__(self, number, host=HOST):
        self.size = SIZE
        self.map = mmap.mmap(-1, SIZE)
        self.base = ctypes.addressof(ctypes.c_char.from_buffer(self.map))
        self.view = memoryview(self.map)
        self.host, self.number, self.beat, self.beat_at = host, number, 0, 0.0
        self.sock = None
        self.closed, self.out, self.shape = False, queue.Queue(1000), (0, 0)
        self.slots_now = self.newest = self.count = 0
        self.building = None
        threading.Thread(target=self._serve, daemon=True, name="picture link").start()

    # -- used by the window, like Memory ----------------------------------

    def tick(self):
        now = time.monotonic()
        if self.sock and now - self.beat_at > 0.2:
            self.beat_at = now
            self._say(BEAT)

    def send(self, kind, a=0, b=0, c=0):
        if self.sock:
            self.put(IN_HEAD, self.u32(IN_HEAD) + 1)
            self._say(INPUT, struct.pack("<Iiii", kind, a, b, c))

    def close(self):
        self.closed = True
        for s in (self.sock, getattr(self, "door", None)):
            if s:
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                s.close()

    # -- the connection ----------------------------------------------------

    def _say(self, kind, data=b""):
        try:
            self.out.put_nowait(struct.pack("<4I", kind, 0, 0, len(data)) + data)
        except queue.Full:
            pass                                # the VM hangs; it will not miss old mouse moves

    def _serve(self):
        said = ""
        while not self.closed:
            try:
                with socket.create_server((self.host, PORT + self.number), backlog=1) as self.door:
                    log.info("Picture link: waiting for the VM on %s port %d", self.host, PORT + self.number)
                    while not self.closed:
                        s, peer = self.door.accept()
                        if self.host == HOST and peer[0] != f"{HOST.rpartition('.')[0]}.{self.number}":
                            log.warning("Picture link: refused a connection from another address")
                            s.close()
                            continue
                        self._talk(s)
            except OSError as e:
                if not self.closed and str(e) != said:
                    said = str(e)
                    log.warning("Picture link: %s", e)
                time.sleep(1)

    def _talk(self, s):
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
        while not self.out.empty():
            self.out.get_nowait()
        self.shape, self.slots_now = (0, 0), 0
        try:
            if bytes(self._read(s, 8)) != HELLO:
                raise ValueError("this is not the helper")
            log.info("Picture link: the VM is connected")
            self.map[0:8] = MAGIC
            self.sock = s
            threading.Thread(target=self._write, args=(s,), daemon=True, name="picture link out").start()
            while not self.closed:
                kind, a, b, size = struct.unpack("<4I", self._read(s, 16))
                self._take(s, kind, a, b, size)
        except (OSError, ValueError, struct.error) as e:
            if not self.closed:
                log.info("Picture link: closed: %s", e)
        finally:
            self.sock = None
            self.out.put(None)
            self.put(GUEST + 16, 0)             # what is shown stays, but nothing new comes
            s.close()

    def _write(self, s):
        try:
            while (data := self.out.get()) is not None:
                s.sendall(data)
        except OSError:
            pass

    @staticmethod
    def _into(s, view):
        at = 0
        while at < len(view):
            n = s.recv_into(view[at:])
            if not n:
                raise OSError("the other end closed")
            at += n

    def _read(self, s, n):
        data = bytearray(n)
        self._into(s, memoryview(data))
        return data

    def _take(self, s, kind, a, b, size):
        w, h = self.shape
        if kind == STATE and size == 192:
            d = self._read(s, size)
            beat, session, w, h, _slots, _seq, _latest, method, fault, took = struct.unpack_from("<10I", d)
            if not (w <= 16384 and h <= 16384):
                raise ValueError("impossible size")
            if (w, h) != self.shape:
                self.shape, self.building = (w, h), None
                room = (SIZE - self.frame(w, h, 0)) // self.slot(w, h) if w and h else 0
                self.slots_now, self.count = min(room, 3) if room >= 2 else 0, 0
                self.put(GUEST + 16, 0)
            struct.pack_into("<3I", self.map, GUEST + 4, session, w, h)
            struct.pack_into("<3I", self.map, GUEST + 28, method, fault, took)
            self.map[ADAPTER:ADAPTER + 128] = bytes(d[64:])
            self.put(GUEST + 16, self.slots_now if self.count else 0)
            self.put(GUEST, beat)
        elif kind == ROWS and self.slots_now and a < h and 0 < b <= h - a and size == b * w * 4:
            if self.building is None:
                reading = self.u32(READING) - 1
                self.building = next(i for i in range(self.slots_now) if (i != self.newest or not self.count) and
                                     (i != reading or self.slots_now < 3))
                if self.count:
                    ctypes.memmove(self.base + self.frame(w, h, self.building), self.base + self.frame(w, h, self.newest), w * h * 4)
            at = self.frame(w, h, self.building) + a * w * 4
            self._into(s, self.view[at:at + size])
        elif kind == SHOW and size == 0:
            if self.building is not None:
                self.newest, self.building = self.building, None
                self.count += 1
                self.put(GUEST + 24, self.newest)
                self.put(GUEST + 20, self.count)
                self.put(GUEST + 16, self.slots_now)
            self._say(SHOWN)
        elif kind == POINTER and 32 <= size <= 32 + 128 * 128 * 4:
            d = self._read(s, size)
            seq, visible, x, y, hx, hy, cw, ch = struct.unpack_from("<2I2i4I", d)
            if size > 32 and size == 32 + cw * ch * 4 and cw <= 128 and ch <= 128:
                self.put(CURSOR, seq | 1)
                self.map[CURSOR_PIXELS:CURSOR_PIXELS + size - 32] = bytes(d[32:])
                struct.pack_into("<4I", self.map, CURSOR + 16, hx, hy, cw, ch)
                self.put(CURSOR, seq & ~1)
            else:
                struct.pack_into("<2I", self.map, CURSOR + 16, hx, hy)
            struct.pack_into("<I2i", self.map, CURSOR + 4, visible, x, y)
        elif kind == TEXT and 0 < size <= LOG_SIZE:
            total = self.u32(LOG)
            for c in self._read(s, size):
                self.map[LOG + 4 + total % LOG_SIZE] = c
                total += 1
            self.put(LOG, total)
        else:
            raise ValueError(f"unexpected message {kind} of {size} bytes")
        self.put(IN_TAIL, self.u32(IN_HEAD))

