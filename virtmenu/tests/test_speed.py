"""The speed test: what a result means, the best case, and a short real test with the stand-in for a VM."""
import json
import os
import time

import pytest

pytest.importorskip("gi")

from virtmenu import jpeg, lend, speed, speed_desk, speed_host  # noqa: E402

FULL = 1920 * 1080


def part(way="vnc", scene="film", total=0.02, shown=24.0, sent=FULL * 4, **steps):
    each = {**dict.fromkeys(speed.STEPS, 0.001), "cross": total - 0.005, **steps}
    return {"way": way, "scene": scene, "pictures": 96, "made": 24.0, "shown": shown, "processors": 0.2, "form": "exact", "total": total, "late": total * 1.2, "steps": each, "changed": FULL, "sent": sent}


def result(*runs, **more):
    return {"kind": "virtual-virtman speed test", "version": 1, "when": "2026-12-31 01:00:00", "computer": {"processor": "P", "threads": 24, "memory": 64, "system": "7"}, "where": "a VM", "monitor": [1920, 1080],
            "driver": "", "by_card": False, "link": "network card", "runs": list(runs), "skipped": {}, **more}


def test_the_best_case_is_taken_off_and_never_gives_less_than_nothing():
    r = part(total=0.013)
    found = {s: (here, best, gone) for s, here, best, gone, _sure in speed.lost(r, (1920, 1080))}
    here, best, gone = found["cross"]
    assert best == pytest.approx(FULL * 4 / speed.CROSS + FULL * 4 / speed.COPY) and gone == pytest.approx(here - best)
    assert all(g >= 0 for _h, _b, g in found.values())
    fast = part(take=0.00001)
    assert next(x for x in speed.lost(fast, (1920, 1080)) if x[0] == "take")[3] == 0


def test_what_nobody_knows_is_not_called_a_loss_against_a_figure():
    _s, _here, best, gone, sure = next(x for x in speed.lost(part("rdp"), (1920, 1080)) if x[0] == "pack")
    assert best is None and gone is None and sure == speed.UNKNOWN
    assert "?" in speed.text(result(part("rdp"))) and "at least" in speed.summary(result(part("rdp")))


def test_a_faster_computers_result_takes_the_place_of_the_figures():
    fast = result(part(total=0.006))
    assert next(x for x in speed.lost(part(total=0.02), (1920, 1080), fast) if x[0] == "cross")[1:] == (pytest.approx(0.015), pytest.approx(0.001), pytest.approx(0.014), speed.MEASURED)
    # four times the pixels need four times as long there, too
    assert next(x for x in speed.lost(part(total=0.02), (3840, 2160), fast) if x[0] == "cross")[2] == pytest.approx(0.004)
    assert "measured with this test on P" in speed.text(result(part()), fast)


def test_which_way_is_advised():
    assert speed.advised(result(part(total=0.02), part("mesh", total=0.015))) == "vnc"           # quick enough, and sharper
    assert speed.advised(result(part(total=0.1), part("mesh", total=0.02), part("rdp", total=0.04))) == "mesh"
    assert speed.advised(result(part(total=0.02, shown=9), part("mesh", total=0.05))) == "mesh"  # a way that loses pictures is no way
    skips = result(part(total=0.2, shown=9), part("mesh", total=0.2, shown=15))
    assert speed.advised(skips) == "mesh" and "Films skip" in speed.summary(skips)
    assert speed.advised(result()) == "" and speed.summary(result())


def test_only_a_result_of_this_test_is_loaded(tmp_path):
    good, bad = tmp_path / "good.json", tmp_path / "bad.json"
    good.write_text(json.dumps(result(part())))
    assert speed.load(good)["runs"]
    for wrong in ({}, {"kind": "virtual-virtman speed test", "version": 1}, {**result(part()), "monitor": [0, 1]}, {**result(part()), "runs": [{"way": "x"}]}, [1]):
        bad.write_text(json.dumps(wrong))
        with pytest.raises(ValueError):
            speed.load(bad)
    bad.write_text("no JSON")
    with pytest.raises(ValueError):
        speed.load(bad)


def test_a_film_loses_what_nobody_takes():
    film = speed.Film(64, 48)
    film.play(speed.FILM, 24)
    one = film.state(time.monotonic())
    assert one[0] == 1 and film.state(film.next - 0.001)[0] == 1 and film.state(film.next)[0] == 2
    film.play(speed.MOST, None)
    assert film.state(0)[0] == 2                        # nobody took it yet
    film.taken = 2
    assert film.state(0)[0] == 3


@pytest.mark.skipif(jpeg.turbo is None or not lend.lz4, reason="libturbojpeg and liblz4 are needed")
def test_a_whole_test_without_a_vm(monkeypatch):
    monkeypatch.setattr(speed, "WARM", 0.4)
    monkeypatch.setattr(speed, "PARTS", ((speed.FILM, 24, 1), (speed.MOST, None, 0.5)))
    monkeypatch.setattr(speed, "TYPED", (speed.TYPING, 10, 1))
    monkeypatch.setattr(speed, "TURN", 0.2)
    got = json.loads(json.dumps(speed.alone((640, 360))))
    runs = {(r["way"], r["scene"]): r for r in got["runs"]}
    assert set(runs) == {(w, s) for w in ("vnc", "mesh") for s in ("film", "most")} | {("vnc", "typing")} and list(got["skipped"]) == ["rdp"]
    for (way, scene), r in runs.items():
        assert r["pictures"] >= speed.FEW, (way, scene)
        assert r["form"].startswith("JPEG" if way == "mesh" else "exact"), (way, scene)
        assert 0.5 * r["total"] < sum(r["steps"].values()) < 2 * r["total"]
    assert runs["vnc", "typing"]["changed"] <= 2 * 40 * 24 < runs["vnc", "film"]["changed"] == 640 * 360
    assert runs["mesh", "film"]["sent"] < runs["vnc", "film"]["sent"] == 640 * 360 * 4
    assert got["cost"]["on"] > 0 and got["cost"]["off"] > 0 and min(got["cost"]["every"]) > 24 and speed.cost_told(got["cost"])
    assert got["watched"]["seconds"] >= 2 and "Best for films here" in speed.text(got)


def test_what_the_measuring_costs_is_told_only_as_far_as_it_is_known():
    cost = {"on": 0.0030, "off": 0.0028, "sure": 0.0001, "every": [150.0, 155.0], "look": 0.004}
    assert "costs 0.20 ms" in speed.cost_told(cost) and "150 pictures a second with it and 155 without" in speed.cost_told(cost)
    assert "less than the test can tell apart" in speed.cost_told({**cost, "sure": 0.0005})
    assert "Repeat the test" in speed.cost_told({**cost, "off": 0.0035})
    assert speed.cost_told(None) == "" and speed.text(result(part()))         # a result from before this was measured


def test_without_measuring_nothing_is_noted_and_the_order_stays(monkeypatch):
    """The answers to pictures that were not measured must not be taken for those of the next ones."""
    loan = object.__new__(speed.TestLoan)
    loan.quiet, loan.times, loan.part, loan.flights = False, lend.Times("x"), speed.Part("vnc", "film", 0), speed.collections.deque()
    real = loan.times
    loan.measure(False)
    loan.times.add("draw", 1)
    loan.times.flow.made(1)
    assert not real.steps["draw"][0] and loan.times not in lend.Times.recent
    loan.measure(True)
    assert loan.times is real
    loan.part.counts = True
    shot = speed.Shot(loan.part, time.monotonic(), time.monotonic(), 0, 0, 0, 1, 1)
    loan.flights.extend([None, shot])
    monkeypatch.setattr(lend.Loan, "shown", lambda *_a: None)
    loan.shown(1, 0)
    assert not loan.part.pictures
    loan.shown(1, 0)
    assert len(loan.part.pictures) == 1


def test_a_stop_ends_it_soon_and_gives_the_monitor_back():
    began = time.monotonic()
    with pytest.raises(speed.Stopped):
        speed.alone((320, 200), stopped=lambda: time.monotonic() - began > 1)
    assert time.monotonic() - began < 8


# ---- through the desktop ----

def counted(monitors, arrived, shown, drawn=24.0):
    return {"monitors": monitors, "drawn": drawn, "arrived": arrived, "shown": shown}


def test_pictures_that_gnome_keeps_are_told_apart_from_those_lost_later():
    good, starved, later = counted(1, 23.8, 23.8), counted(2, 2.0, 2.0), counted(2, 24, 9)
    assert speed_desk.verdict([good]) == [] == speed_desk.verdict([good, counted(2, 24, 24)])
    said = " ".join(speed_desk.verdict([good, starved]))
    assert "GNOME hands over only 2 of 24" in said and "With 1 it is complete" in said
    assert "GNOME hands over only 2 of 24" in speed_desk.verdict([counted(1, 2, 2)])[0]
    assert "the VM shows only 9 of 24" in speed_desk.verdict([good, later])[0]
    assert "says nothing" in speed_desk.verdict([counted(1, 3, 3, drawn=3)])[0]
    all_of_it = speed.text(result(part(), desk=[good, starved]))
    assert all_of_it.index("GNOME hands over") < all_of_it.index("Best for films here")


# ---- memory and disk ----

GB = speed_host.GB


def host(**more):
    return {"memory": {"total": 64 * GB, "left": 20 * GB, "vms": 40 * GB, "huge": 0, "swap": 8 * GB, "swapped": 0, **more.pop("memory", {})}, "copy": 20e9, "disk": {"write": 3e9, "read": 5e9, "delay": 6e-5, "late": 2e-4, "sync": 1e-3,
            **more.pop("disk", {})}, "disk_why": "", "device": {}, **more}


def seen(least=20 * GB, **worst):
    zero = dict.fromkeys(("in", "out", "again", "memory", "io", "cpu"), 0)
    return {"seconds": 10, "least": least, "middle": {**zero, **{k: v / 2 for k, v in worst.items()}}, "worst": {**zero, **worst}}


def test_a_healthy_computer_gets_no_warning():
    assert speed_host.verdicts(host(), seen()) == [] and "Nothing points to" in speed_host.text(host(), seen(), speed.COPY)


def test_a_lack_of_memory_is_named():
    assert "Memory ran short" in speed_host.verdicts(host(), seen(**{"in": 50e6}))[0]
    assert "Only 1.0 of 64 GB" in " ".join(speed_host.verdicts(host(memory={"left": 1 * GB})))
    assert "Only 1.0 of 64 GB" in " ".join(speed_host.verdicts(host(), seen(least=1 * GB)))
    assert "waited for memory" in " ".join(speed_host.verdicts(host(), seen(memory=0.3)))


def test_a_slow_disk_is_told_by_what_it_does():
    assert "as a hard drive does" in speed_host.verdicts(host(disk={"delay": 0.009}))[0]
    assert "1 of 100 small reads" in speed_host.verdicts(host(disk={"late": 0.05}))[0]
    assert speed_host.verdicts(host(device={"model": "vda", "turns": True})) == []         # Linux says so of many disks that are none


def test_the_kernels_numbers(tmp_path):
    (tmp_path / "pressure").mkdir()
    (tmp_path / "meminfo").write_text("MemTotal: 1000 kB\nMemAvailable: 400 kB\nHugePages_Total: 3\nHugepagesize: 2048 kB\nSwapTotal: 100 kB\nSwapFree: 40 kB\n")
    for pid, name in (("10", "qemu-system-x86"), ("11", "bash")):
        (tmp_path / pid).mkdir()
        (tmp_path / pid / "comm").write_text(name + "\n")
        (tmp_path / pid / "status").write_text("VmRSS:\t  300 kB\n")
    m = speed_host.memory(str(tmp_path))
    assert (m["total"], m["left"], m["vms"], m["huge"], m["swapped"]) == (1000 << 10, 400 << 10, 300 << 10, 6 << 20, 60 << 10)

    def now(pages, waited):
        (tmp_path / "vmstat").write_text(f"pswpin {pages}\npswpout 0\nworkingset_refault_file 0\n")
        (tmp_path / "pressure" / "memory").write_text(f"some avg10=0.00 avg60=0.00 avg300=0.00 total={waited}\nfull total=0\n")
    now(0, 0)
    w = speed_host.Watch(str(tmp_path), 0.3)
    time.sleep(0.45)
    now(1000, 150000)
    time.sleep(0.4)
    got = w.end()
    assert got["worst"]["in"] > 5e6 and got["worst"]["memory"] > 0.3 and "io" not in got["worst"] and got["least"] == 400 << 10
    assert speed_host.told(got)


def test_the_disk_test_leaves_nothing_behind(tmp_path, monkeypatch):
    monkeypatch.setattr(speed_host, "SIZE", 8 << 20)
    try:
        got = speed_host.disk(str(tmp_path))
    except OSError as e:                                # a file system without O_DIRECT, such as in memory
        assert "past the cache" in str(e)
    else:
        assert min(got.values()) > 0
    assert os.listdir(tmp_path) == []
    with pytest.raises(InterruptedError):
        try:
            speed_host.disk(str(tmp_path), lambda: True)
        except OSError as e:
            raise InterruptedError if "past the cache" in str(e) else e
    monkeypatch.setattr(speed_host.shutil, "disk_usage", lambda _f: type("U", (), {"free": 1000})())
    with pytest.raises(OSError, match="are free"):
        speed_host.disk(str(tmp_path))
    assert os.listdir(tmp_path) == []


# ---- the page: a finished test saves its result and its choice without a press ----

@pytest.fixture
def page(tmp_path, monkeypatch):
    """page(result) opens the real page, "tests" with this result and returns (the window's stand-in, the page). The jobs run at once and not in a thread, so a test here takes no time."""
    gi = pytest.importorskip("gi")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk
    if not Gtk.init_check([])[0]:
        pytest.skip("no screen")
    from virtmenu import gpu, speed_pages
    monkeypatch.setattr(speed, "FOLDER", str(tmp_path / "speed"))
    monkeypatch.setattr(speed_pages, "WATCHED", 0.2)

    class Window(speed_pages.SpeedPages):
        lender, data, saved = None, {gpu.URI: {"vms": []}}, 0

        def __init__(self, where):
            self.cfg, self.told, self.asked, self.answer, self.later = {"desk_way": "", "lend_ok": {}}, [], 0, True, None
            self.speed_places = lambda: [("alone", "Alone", None, 0), ("u|0", "Win, monitor 1", object() if where != "an imitated VM" else None, 0)]
            self.speed_desk = lambda *_a: {"desk": [], "desk_why": "not here"}

        start_lending = every = go = lambda *_a: None

        def save(self):
            self.saved += 1

        def vm(self, _uri, _uuid):
            return {"name": "Win"}

        def ask(self, *_a, **_k):
            self.asked += 1
            return self.answer

        def say(self, text):
            self.told.append(text)

        def bg(self, fn, done=None, doing=None, failed=None):
            """At once, or when a test calls later()."""
            def go():
                try:
                    got = fn()
                except Exception as e:
                    return failed(e)
                done(got)
            if self.later is None:
                go()
            else:
                self.later = go

    def opened(result, press="Start the test", **more):
        def test(_folder, _films, _say, stopped):
            if stopped():
                raise speed.Stopped
            return result
        monkeypatch.setattr(speed, "with_host", test)
        w = Window(result["where"])
        vars(w).update(more)
        p = w.page_speed()
        find(p, press).clicked()
        return w, p
    return opened


def widgets(w):
    yield w
    for c in w.get_children() if hasattr(w, "get_children") else []:
        yield from widgets(c)


def find(p, name):
    """The button with this name, or None."""
    return next((w for w in widgets(p) if type(w).__name__ == "Button" and w.get_label() == name), None)


def words(p):
    return " ".join(w.get_text() for w in widgets(p) if type(w).__name__ == "Label")


def kept():
    return [json.load(open(os.path.join(speed.FOLDER, f))) for f in sorted(os.listdir(speed.FOLDER))]


def test_a_finished_test_saves_its_result_and_its_choice_without_a_press(page):
    w, p = page(result(part(total=0.1), part("mesh", total=0.02)))
    assert w.cfg["desk_way"] == "mesh" and w.saved == 2 and w.asked == 1 and len(kept()) == 1 and "The result is saved. Chosen for films" in words(p)
    assert not find(p, "Use MeshCentral's way for films")
    find(p, "Go back to choosing by itself").clicked()                          # one press, and all is as before
    assert w.cfg["desk_way"] == "" and w.saved == 3 and not find(p, "Go back to choosing by itself")
    find(p, "Use MeshCentral's way for films").clicked()                        # and the choice is still offered
    assert w.cfg["desk_way"] == "mesh" and not find(p, "Use MeshCentral's way for films")
    find(p, "Start the test").clicked()                                         # the same again: nothing to change, and nothing to go back to
    assert w.saved == 4 and w.asked == 1 and "It was chosen before, too." in words(p) and not find(p, "Go back to choosing by itself")


def test_a_test_without_a_vm_saves_its_result_but_chooses_nothing(page):
    w, p = page(result(part(), where="an imitated VM"))
    assert w.cfg["desk_way"] == "" and not w.saved and len(kept()) == 1 and "ran without a VM" in words(p)


def test_a_full_disk_loses_neither_the_result_nor_the_choice(page, monkeypatch):
    def full(*_a):
        raise OSError("No space left on device")
    monkeypatch.setattr(speed.own_files, "write_json", full)
    w, p = page(result(part()))
    assert w.cfg["desk_way"] == "vnc" and "could not be written" in words(p) and "Best for films here" in words(p)


def test_what_was_watched_is_saved_too_and_is_no_best_case(page, monkeypatch):
    seen = {"seconds": 60, "least": 8 << 30, "middle": {"in": 0, "out": 0, "again": 0}, "worst": {"in": 0, "out": 0, "again": 0}}
    monkeypatch.setattr(speed_host, "Watch", lambda: type("W", (), {"end": lambda _s: seen})())
    monkeypatch.setattr(speed_host, "verdicts", lambda *_a: [])
    w, p = page(result(part()), "Watch while I play a film")
    assert [x["watched"] for x in kept()] == [seen] and "Saved in" in words(p) and not w.saved
    with pytest.raises(ValueError):
        speed.load(os.path.join(speed.FOLDER, os.listdir(speed.FOLDER)[0]))


def test_the_test_goes_on_and_saves_while_another_page_is_open(page):
    w, p = page(result(part()), later=True)
    assert find(p, "Stop") and not find(p, "Start the test")
    p.destroy()                                                                 # another page opens
    assert w.speed_job and not w.speed_job["stop"]
    w.later()
    assert not w.speed_job and len(kept()) == 1 and w.cfg["desk_way"] == "vnc" and "The result is saved." in w.told[-1]
    again = w.page_speed()
    assert "The result is saved." in words(again) and "Best for films here" in words(again) and find(again, "Start the test")


def test_a_page_that_is_opened_during_a_test_can_end_it(page):
    w, p = page(result(part()), later=True)
    p.destroy()
    again = w.page_speed()
    find(again, "Watch while I play a film").clicked()                          # not both at once
    assert "A test is running" in words(again)
    find(again, "Stop").clicked()
    w.later()
    assert "The test was stopped." in words(again) and find(again, "Start the test") and not os.path.exists(speed.FOLDER) and w.cfg["desk_way"] == ""


def test_the_question_comes_before_the_test_and_a_no_leaves_only_the_desktop_out(page):
    w, p = page(result(part()), answer=False)
    assert w.asked == 1 and w.cfg["lend_ok"] == {} and len(kept()) == 1
    assert type(w).__mro__[1].speed_desk(w, ("u|0",), lambda: False, print, {"u"})["desk"] == []


def test_a_test_that_was_cut_short_is_saved_but_chooses_nothing(page):
    w, p = page(result(part(), cut="The monitor was given back during the test.", cost=None))
    assert len(kept()) == 1 and w.cfg["desk_way"] == "" and "The test ended early" in words(p) and "Best for films here" in words(p)


def test_what_was_measured_stays_when_the_monitor_goes_away(monkeypatch):
    """With the real loan and the stand-in: during the second way, something else takes the monitor."""
    monkeypatch.setattr(speed, "WARM", 0.3)
    monkeypatch.setattr(speed, "PARTS", ((speed.FILM, 24, 0.8),))
    monkeypatch.setattr(speed, "TYPED", (speed.TYPING, 10, 0.5))
    loans = []
    made = speed.TestLoan.__init__
    monkeypatch.setattr(speed.TestLoan, "__init__", lambda self, *a, **k: (made(self, *a, **k), loans.append(self))[0])
    got = speed.alone((320, 200), lambda text: loans[0].stop("Taken") if text.startswith("MeshCentral") else None)
    assert "Taken" in got["cut"] and got["cost"] is None and [r["way"] for r in got["runs"]] == ["vnc", "vnc"] and "Best for films here" in speed.text(json.loads(json.dumps(got)))
