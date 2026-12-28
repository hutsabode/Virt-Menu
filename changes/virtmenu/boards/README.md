# Compendium for Virt Menu: motherboards, graphics cards and guest systems

| File | What it holds |
|---|---|
| `boards.json`, `boards.py` | BIOS menus and known problems by motherboard, and the recognition of the board |
| `cards.json` | graphics cards by family (PCI IDs), their faults and fixes |
| `guests.json` | what each system needs, which processors and cards suit it, and common VM faults |
| `seen.json` | device groups measured on 5,816 computers with 840 boards, by BIOS version |
| `problems.json` | log patterns with fixes, for the log watcher. Each has a `sample` |
| `compendium.py` | matches all of it to the computer |
| `SOURCES.md` | community sites, and the bibliography |

Tests: `python3 -m pytest`. All files belong in one folder. Standard library only, and nothing is changed.
Try it with `python3 compendium.py windows11`.

## For the program

- `advise(addrs, guest)`: list of `id`, `area`, `title`, `why`, `tries` (likeliest first), `sure`, `fit`, `sources`, `log`.
  `fit` is one of `compendium.FITS`, `sure` one of `boards.SURE_TEXT`, which now has `measured` too.
- `check(addrs, guest)`: list of `level` (ok, warn, fail), `title`, `detail`, `sources`. Empty when nothing is on record.
  `fail` only when a source says it cannot work.
- `facts_for(question, addrs, guest)`: `text` for the model (under 6,000 characters), `records`, `nothing`.
- `match_log(text, addrs, guest)`: like `advise`, with the matching `line`.
- `boards.guide()` works as before.

## Limits

- Nothing was tried on real hardware by us.
- `measured` counts come from start-up logs up to January 2025. Newer boards and BIOS versions are missing.
  Computers that used the ACS override option were left out.
- An entry marked `one` comes from one person.
- `guests.json` holds the rules of `compat.json` unchanged.
