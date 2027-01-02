"""Reads disk images of other programs, and writes them into a new disk for a VM, piece by piece.

A disk of VirtualBox that has snapshots is a pile of files: the first image, and for each snapshot a file with what changed after it. QEMU does not know
how VirtualBox piles them up. It refuses such a .vdi, and worse, it opens such a .vmdk as if it were a whole disk, with zeros where the rest should be. So
the pile is put together here:

- Vdi reads VirtualBox's own format directly. It is a table that says for each piece of 1 MiB where it is in the file.
- Other reads everything else through QEMU's own programs: qemu-img says which parts an image holds, and qemu-nbd hands them out.
- Disk is the pile, seen as one disk. Wherever a layer has nothing, the next one below it counts.

Then write_volume() makes the new disk in a storage pool. It sends the finished file through libvirt while it reads, so it needs no password, no second copy on the
way, and no right for the VMs to look into the person's folders. The files that are read are never changed."""
import array
import json
import os
import socket
import struct
import subprocess
import tempfile
import time

DATA, ZERO = "data", "zero"                     # what a layer has at a place. Where it says nothing, the layer below counts
CLUSTER = 1 << 16                               # the piece in which a qcow2 image is organised. This is what qemu-img uses, too
PIECE = 1 << 20                                 # how much is read at once
SEND = 1 << 18                                  # how much libvirt takes at once
VDI_SIGNATURE = 0xbeda107f


class Unreadable(Exception):
    """An image or a machine that can't be read. The text is for the person."""


class Stopped(Exception):
    """The person stopped it."""


def kind_of(path, at=0, size=None):
    """How QEMU calls the format of an image, by what is in the file and not by its name: "vdi", "vmdk", "vhdx", "vpc" (Microsoft's older .vhd), "qcow2", or "raw" for all else.
    at and size: where the image is, when it is inside of another file."""
    with open(path, "rb") as f:
        size = os.fstat(f.fileno()).st_size - at if size is None else size
        f.seek(at)
        head = f.read(512)
        f.seek(at + max(0, size - 512))
        end = f.read(512)
    if head[64:68] == struct.pack("<I", VDI_SIGNATURE):
        return "vdi"
    if head[:4] in (b"KDMV", b"COWD") or head.lstrip()[:21].lower() == b"# disk descriptorfile":
        return "vmdk"
    if head[:8] == b"vhdxfile":
        return "vhdx"
    if head[:4] == b"QFI\xfb":
        return "qcow2"
    return "vpc" if b"conectix" in (head[:8], end[:8]) or end[1:9] == b"conectix" else "raw"     # some old programs wrote 511 bytes at the end


class Vdi:
    """One .vdi file. All numbers in it are little-endian. Their places are from VirtualBox's own source, VDICore.h."""

    def __init__(self, file, at=0, size=None):
        self.file, self.at, self.files = file, at, [file]
        self.f = open(file, "rb")
        self.f.seek(at)
        h = self.f.read(512)
        name = os.path.basename(file)
        if len(h) < 512 or struct.unpack_from("<I", h, 64)[0] != VDI_SIGNATURE:
            raise Unreadable(f"{name} is no .vdi image.")
        if struct.unpack_from("<I", h, 68)[0] >> 16 != 1:
            raise Unreadable(f"{name} is from a very old VirtualBox. Open it in a newer one and copy the disk there first.")
        self.form, = struct.unpack_from("<I", h, 76)        # 1 grows, 2 has its full size, 4 is a layer of a snapshot
        table, self.data = struct.unpack_from("<II", h, 340)
        self.size, self.block, self.extra, blocks = struct.unpack_from("<QIII", h, 368)
        self.parent = h[424:440]         # the image that it builds on, all zeros for none
        if not self.block or self.block % 512 or blocks != -(-self.size // self.block) or blocks > 1 << 28:
            raise Unreadable(f"{name} is damaged: its sizes do not fit together.")
        self.f.seek(at + table)
        self.table = array.array("I", self.f.read(4 * blocks))
        if len(self.table) != blocks:
            raise Unreadable(f"{name} is not complete. It may not be completely downloaded or copied.")

    @property
    def layer(self):
        """Whether this is only a part of a disk."""
        return self.form == 4 or any(self.parent)

    def runs(self):
        """[(start, length, DATA or ZERO)] in order."""
        out = []
        for i, where in enumerate(self.table):
            if where == 0xffffffff:             # nothing was ever written here
                continue
            what = ZERO if where == 0xfffffffe else DATA
            start = i * self.block
            length = min(self.block, self.size - start)
            if out and out[-1][2] == what and out[-1][0] + out[-1][1] == start:
                out[-1] = (out[-1][0], out[-1][1] + length, what)
            else:
                out.append((start, length, what))
        return out

    def read(self, start, length):
        """Bytes from a part that runs() calls DATA."""
        out = []
        while length:
            i, inside = divmod(start, self.block)
            n = min(length, self.block - inside)
            self.f.seek(self.at + self.data + self.table[i] * (self.block + self.extra) + self.extra + inside)
            some = self.f.read(n)
            if len(some) != n:
                raise Unreadable(f"{os.path.basename(self.file)} ends too early. It is not completely downloaded or copied.")
            out.append(some)
            start, length = start + n, length - n
        return b"".join(out)

    def close(self):
        self.f.close()


def _tool(*args):
    r = subprocess.run(args, capture_output=True, text=True, errors="replace", stdin=subprocess.DEVNULL)
    if r.returncode:
        raise Unreadable(r.stderr.strip()[-600:] or f"{args[0]} did not work.")
    return r.stdout


def address(file, at=0, size=None, kind=None):
    """An image in the words of QEMU's programs. The format is always said, because QEMU's own guess can be led astray by what a VM has written to its disk."""
    kind = kind or kind_of(file, at, size)
    inner = {"driver": "file", "filename": file}
    if size is not None:
        inner = {"driver": "raw", "offset": at, "size": size, "file": inner}
    # QEMU works out the size of a .vhd from cylinders and heads, as very old programs did. For one of VirtualBox that is up to some MiB too small. This takes the size that is written in it
    more = {"force_size_calc": "current_size"} if kind == "vpc" else {}
    return "json:" + json.dumps({"driver": kind, "file": inner, **more})


class Other:
    """An image that QEMU can read."""

    def __init__(self, file, at=0, size=None):
        self.file, self.address = file, address(file, at, size)
        self.kind = kind_of(file, at, size)
        self.child = self.sock = self.folder = None
        if self.kind == "vpc" and self._vhd_kind(at, size) == 4:
            raise Unreadable(f"{os.path.basename(file)} is a layer of a snapshot in Microsoft's .vhd format, which can't be put together here. In VirtualBox, clone the machine with “Current machine state”, or "
                             "export it as an .ova file, and use that.")
        info = json.loads(_tool("qemu-img", "info", "-U", "--output=json", self.address))
        self.size = info["virtual-size"]
        about = (info.get("format-specific") or {}).get("data") or {}
        self.locked = bool(info.get("encrypted"))
        # The other files that this one names. Whoever made the image chose them, so the caller has to look whether they may be read
        names = [e.get("filename", "") for e in about.get("extents") or ()] + [info.get("full-backing-filename") or info.get("backing-filename") or "", about.get("data-file") or ""]
        self.files = [file, *dict.fromkeys(n if os.path.isabs(n) else os.path.join(os.path.dirname(file), n) for n in names if n and not n.startswith("json:") and n != file)]
        self.layer = self.kind == "vmdk" and self._below(at)

    def _vhd_kind(self, at, size):
        with open(self.file, "rb") as f:
            end = os.fstat(f.fileno()).st_size if size is None else at + size
            f.seek(end - 512)
            foot = f.read(512)
        return struct.unpack_from(">I", foot, 60)[0] if foot[:8] == b"conectix" else 0

    def _below(self, at):
        """Whether VirtualBox wrote into a .vmdk that it is a layer of a snapshot. QEMU does not look at that."""
        with open(self.file, "rb") as f:
            f.seek(at)
            text = f.read(65536)
        name = b'ddb.uuid.parent="'
        i = text.find(name)
        return i >= 0 and any(c not in b"0-" for c in text[i + len(name):i + len(name) + 36])

    def runs(self):
        out = []
        for x in json.loads(_tool("qemu-img", "map", "-U", "--output=json", self.address)):
            if x["present"] or x["data"]:
                out.append((x["start"], x["length"], ZERO if x["zero"] else DATA))
        return out

    def _connect(self):
        """Start the program that hands out the contents, and greet it as the NBD protocol wants it."""
        self.folder = tempfile.TemporaryDirectory(prefix="virtmenu-")
        place = os.path.join(self.folder.name, "disk")
        self.child = subprocess.Popen(["qemu-nbd", "--read-only", "--persistent", "--shared=1", "-k", place, self.address], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        until = time.monotonic() + 20
        self.sock = socket.socket(socket.AF_UNIX)
        while True:
            try:
                self.sock.connect(place)
                break
            except OSError:
                if self.child.poll() is not None or time.monotonic() > until:
                    said = self.child.stderr.read().decode(errors="replace").strip() if self.child.poll() is not None else "It does not answer."
                    raise Unreadable(f"{os.path.basename(self.file)} can't be opened. {said[-500:]}") from None
                time.sleep(0.02)
        self.sock.settimeout(120)
        if self._take(16) != b"NBDMAGICIHAVEOPT":
            raise Unreadable("QEMU's program for reading images answers in an unknown way.")
        self._take(2)
        self.sock.sendall(struct.pack(">I8sII", 3, b"IHAVEOPT", 1, 0))      # the short way: name the export, which has the empty name
        self._take(10)

    def _take(self, n):
        parts = bytearray()
        while len(parts) < n:
            some = self.sock.recv(min(n - len(parts), 1 << 20))
            if not some:
                raise Unreadable(f"Reading {os.path.basename(self.file)} ended too early. The file may be damaged.")
            parts += some
        return bytes(parts)

    def read(self, start, length):
        if self.sock is None:
            self._connect()
        self.sock.sendall(struct.pack(">IHHQQI", 0x25609513, 0, 0, 1, start, length))
        magic, wrong, _handle = struct.unpack(">IIQ", self._take(16))
        if magic != 0x67446698 or wrong:
            raise Unreadable(f"{os.path.basename(self.file)} can't be read at {start >> 20} MiB. The file may be damaged or not completely downloaded.")
        return self._take(length)

    def close(self):
        if self.sock:
            self.sock.close()
        if self.child:
            self.child.terminate()
            self.child.wait()
            self.child.stderr.close()
        if self.folder:
            self.folder.cleanup()
        self.sock = self.child = self.folder = None


def open_layer(where):
    """where: dict(file, at, size), the last two only for an image inside of another file."""
    return (Vdi if kind_of(**{"path" if k == "file" else k: v for k, v in where.items()}) == "vdi" else Other)(**where)


class Disk:
    """A pile of images as one disk. layers: [dict(file, …)], the newest one first."""

    def __init__(self, layers):
        self.layers = []
        try:
            for where in layers:
                self.layers.append(open_layer(where))
            last = self.layers[-1]
            if last.layer:
                raise Unreadable(f"{os.path.basename(last.file)} is only a layer of a disk: it holds what changed after a snapshot. Choose the machine's .vbox file instead, which knows the other layers.")
            self.size = self.layers[0].size
            self.parts = self._pile()
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        for x in self.layers:
            x.close()

    def _pile(self):
        """[(start, length, layer)] in order: where the disk has something, and which layer has it there."""
        found, open_ = [], [(0, self.size)]     # open_: what no layer above has said anything about
        for x in self.layers:
            left, runs, i = [], x.runs(), 0
            for start, length in open_:
                at, end = start, start + length
                while i and runs[i - 1][0] + runs[i - 1][1] > start:
                    i -= 1                      # one run can reach over several open places
                while i < len(runs) and runs[i][0] < end:
                    a, b = max(at, runs[i][0]), min(end, runs[i][0] + runs[i][1])
                    if b > a:
                        if a > at:
                            left.append((at, a - at))
                        if runs[i][2] == DATA:
                            found.append((a, b - a, x))
                        at = b
                    i += 1
                if at < end:
                    left.append((at, end - at))
            open_ = left
        return sorted(found, key=lambda p: p[0])

    def used(self):
        """How many bytes there are to copy."""
        return sum(p[1] for p in self.parts)

    def read(self, start, length):
        """These bytes of the disk, with zeros where it has nothing."""
        out = bytearray(min(length, max(0, self.size - start)))
        for at, n, x in self.parts:
            a, b = max(start, at), min(start + len(out), at + n)
            if b > a:
                out[a - start:b - start] = x.read(a, b - a)
        return bytes(out)

    def pieces(self):
        """(start, bytes) in order, of everything that isn't empty. Each begins at a whole CLUSTER and is not longer than PIECE."""
        at = buffer = None

        def fresh(start):
            return bytearray(min(PIECE, -(-(self.size - start) // CLUSTER) * CLUSTER))
        for start, length, x in self.parts:
            end = start + length
            while start < end:
                window = start // PIECE * PIECE
                if at != window:
                    if buffer is not None:
                        yield from self._cut(at, buffer)
                    at, buffer = window, fresh(window)
                n = min(end, window + PIECE) - start
                buffer[start - window:start - window + n] = x.read(start, n)
                start += n
        if buffer is not None:
            yield from self._cut(at, buffer)

    @staticmethod
    def _cut(at, buffer):
        """Leave out the clusters that are all zeros."""
        begin, view = None, bytes(buffer)
        for i in range(0, len(view) + 1, CLUSTER):
            full = i < len(view) and view.count(0, i, i + CLUSTER) != len(view[i:i + CLUSTER])
            if full and begin is None:
                begin = i
            elif not full and begin is not None:
                yield at + begin, view[begin:i]
                begin = None


# -- writing --------------------------------------------------------------------

class _Sender:
    """A stream of libvirt into a volume."""

    def __init__(self, conn, vol, at, length, flags=0):
        self.stream = conn.newStream(0)
        vol.upload(self.stream, at, length, flags)

    def send(self, data):
        for i in range(0, len(data), SEND):
            part = data[i:i + SEND]
            while part:
                part = part[self.stream.send(part):]

    def __enter__(self):
        return self

    def __exit__(self, kind, *_):
        if kind is None:
            self.stream.finish()
        else:
            try:
                self.stream.abort()
            except Exception:                   # the first error is the one that matters
                pass


def _round(n):
    return -(-n // CLUSTER)


def write_qcow2(conn, vol, disk, told):
    """Write the disk as a qcow2 file into an empty volume. told(bytes): called as it goes on, and may raise Stopped.

    The file is: a head, then room for the two tables at the top (which count for every cluster of the file how often it is used, and where the parts of the disk are), then the contents
    in the order of the disk, then the lower halves of both tables. Head and top tables are written at the very end, so a file that was not finished can't be mistaken for a disk.
    The numbers are from QEMU's docs/interop/qcow2.txt."""
    clusters = _round(disk.size)
    entries, counts = CLUSTER // 8, CLUSTER // 2            # how many places fit into one cluster of a table
    l1 = -(-clusters // entries)
    l1_clusters = max(1, _round(l1 * 8))
    most = clusters + l1 + l1_clusters + 2      # clusters that the file can have at most, then those for the counting itself
    blocks = most // (counts - 1) + 2
    top = max(1, _round(blocks * 8))
    first = 1 + top + l1_clusters               # the contents begin here
    place, tables = first, {}
    done = 0
    with _Sender(conn, vol, first * CLUSTER, 0) as out:
        for start, data in disk.pieces():
            out.send(data)
            for c in range(start // CLUSTER, (start + len(data)) // CLUSTER):
                table = tables.get(c // entries)
                if table is None:
                    table = tables[c // entries] = array.array("Q", bytes(CLUSTER))
                table[c % entries] = place * CLUSTER | 1 << 63          # the top bit says that nobody else uses it
                place += 1
            done += len(data)
            told(done)
        level1 = array.array("Q", bytes(l1_clusters * CLUSTER))
        for n in sorted(tables):
            level1[n] = place * CLUSTER | 1 << 63
            tables[n].byteswap()
            out.send(tables[n].tobytes())
            place += 1
        # Every cluster of the file is used once, those with these numbers as well
        need = 1
        while need * counts < place + need:
            need += 1
        total, table_top = place + need, array.array("Q", bytes(top * CLUSTER))
        for n in range(need):
            here = min(counts, total - n * counts)
            out.send((b"\0\1" * here).ljust(CLUSTER, b"\0"))
            table_top[n] = (place + n) * CLUSTER
    level1.byteswap()
    table_top.byteswap()
    head = struct.pack(">4sIQIIQIIQQIIQQQQII", b"QFI\xfb", 3, 0, 0, 16, disk.size, 0, l1, (1 + top) * CLUSTER, CLUSTER, top, 0, 0, 0, 0, 0, 4, 104)
    told(done)
    with _Sender(conn, vol, 0, first * CLUSTER) as out:
        out.send(head.ljust(CLUSTER, b"\0") + table_top.tobytes() + level1.tobytes())


def write_raw(conn, vol, disk, told, holes):
    """Write the disk as it is. holes: whether the volume can leave out what is empty. A drive or an LVM volume can't: it may have old contents there.

    libvirt has a kind of stream that knows about holes, but it got stuck for ever at the end of an upload when this was tried (libvirt 10.0). So each part is a stream of its
    own, at its place in the file, and small gaps are filled with zeros so that there are not too many of them."""
    near = 4 * PIECE if holes else disk.size
    out, at, done, nothing = None, 0, 0, bytes(SEND)
    try:
        for start, data in disk.pieces():
            if out is None or start - at > near:
                if out is not None:
                    out.__exit__(None)
                    out = None
                at = start if holes else 0
                out = _Sender(conn, vol, at, 0)
            while at < start:
                n = min(SEND, start - at)
                out.send(nothing[:n])
                at += n
                told(done)
            data = data[:disk.size - start]     # the last cluster can be longer than the disk
            out.send(data)
            at += len(data)
            done += len(data)
            told(done)
        if not holes:
            out = out or _Sender(conn, vol, 0, 0)
            while at < disk.size:
                n = min(SEND, disk.size - at)
                out.send(nothing[:n])
                at += n
                told(done)
        if out is not None:
            out.__exit__(None)
            out = None
    finally:
        if out is not None:                     # something went wrong, or the person stopped it
            out.__exit__(True)


def write_volume(conn, pool, name, disk, form, told):
    """Make a disk for a VM out of this one, as qcow2 or raw. Returns the volume. When it fails or is stopped, nothing stays behind."""
    import xml.etree.ElementTree as ET
    files = ET.fromstring(pool.XMLDesc(0)).get("type") in ("dir", "fs", "netfs", "gluster")
    form = form if files else "raw"             # an LVM volume or a partition is the disk itself
    root = ET.Element("volume")
    ET.SubElement(root, "name").text = name
    # A qcow2 file is written byte by byte, so for libvirt it is a plain file at first, which grows
    ET.SubElement(root, "capacity", unit="bytes").text = str(0 if form == "qcow2" else disk.size)
    if files:
        ET.SubElement(root, "allocation").text = "0"
        ET.SubElement(ET.SubElement(root, "target"), "format", type="raw")
    vol = pool.createXML(ET.tostring(root, encoding="unicode"), 0)
    try:
        if form == "qcow2":
            write_qcow2(conn, vol, disk, told)
            pool.refresh(0)                     # so that libvirt sees what it has become
            vol = pool.storageVolLookupByName(name)
        else:
            write_raw(conn, vol, disk, told, files)
        return vol
    except BaseException:
        try:
            vol.delete(0)
        except Exception:                       # the first error is the one that matters
            pass
        raise
