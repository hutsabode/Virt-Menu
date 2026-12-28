# Shared functions in place of repeated code

What the person sees and can do stays the same. Only Virt Menu's Python changes, no helper, no new package. stage.sh takes the new files along by itself.
Made against 1.60.0. The order is part 1, part 2, the memory leak fix, part 3. Parts 1 and 2 also apply after the leak fix. The program works after each one.
Run them inside the source folder: `patch -p1` for these three, `patch -p2` for `../memory-leak/memory-leak.patch`.

1. `part-1-files-and-definitions.patch`: reading and writing our own files, downloads, the network check, changes to a VM's definition
2. `part-2-questions-menus-pages.patch`: buttons of questions, choosing files and folders, menus, some page parts
3. `part-3-display.patch`: reading from a connection, pictures, monitors, menus on displays. It needs the memory leak fix first, because both change qemu_screen.py

## Differences between the copies that were kept, as a parameter

| Shared function | What the copies did differently |
|---|---|
| own_files.write_text / write_json | who may read the file, rights of the folder, waiting for the disk, the name of the new file until the exchange (own one for each program and thread where two can write at once), letters such as é as they are |
| own_files.read_json | what counts as empty: {} or [] |
| own_files.download | which error says "Stopped." |
| drivers._page | latest() and releases() say "does not answer", address() lets the error through, because fetch() has its own words |
| cards.yes_or_cancel | colour, which button Enter presses (Cancel where something is deleted, none for bringing back a backup), a third answer |
| cards.choose_path | Cancel (None) is not the same as OK with nothing marked (""), which empties a path field in a form |
| ui.make_menu, open_menu | grey entries, lines, opened by mouse or by keyboard |
| gpu_pages.finish_picture | what the person is told to click afterwards |
| share_others_pages.others_ready | the text while Deskflow is off |
| wire.fill / read | the error when the other side ends the connection. Pictures still go straight into their memory, without a copy |
| spread.for_vm | empty_too: keep a value that says no, where that is not the same as never having chosen |

## Looks alike, but was left alone, because it does something else

- notebook._load: damaged notes must be reported and never saved over. read_json would count them as empty.
- later.load and builder.unfinished: one bad file is skipped or logged, and the others are read.
- mesh_setup.py has its own read and write: it also runs alone as setup-meshcentral.py, and it sets the file's owner.
- screens.fill: the third value of an entry means "is chosen" there, and "can be clicked" in the other menus.
- The driver download in drivers.fetch: it reports every 5 seconds and checks the length, not a checksum.
- core's setting of the memory: it always writes MiB. The other two leave a size alone that is right already.
- The C helper has 61 repeated lines in 8,100. Changing them would mean a new helper in every VM for nothing that anyone would notice.

## Small changes that came along

- A file that only its owner may read is that also when a crash left a new one with other rights. Before, the old rights stayed.
- Files of root with a mode (gpu.write) have it before anything is written to them, not just after.
- The Memory page no longer fails on a definition without currentMemory. The copy in jobs.py had that check, the one on the page did not.
- wrong JSON contents are found before the new file is begun, so nothing is left beside the old one.

## Tests

- All tests: 1,634 passed, 22 skipped, and 3 failed here. The same 3 fail in 1.60.0 on this machine (Ubuntu 24.04): one in test_identify and two in test_share_foreign, where this python3-openssl is too old.
- The real window on libvirt's simulated host, 1.60.0 beside the new one: every widget and text of 42 page addresses (some of them open no page there), 3 menus and 12 questions was written down and compared. All the same. So were the pictures of the menus and questions, but for about 70 pixels at the edges of letters on the Arrange page, which also differ between two runs of 1.60.0.
- New: tests/test_own_files.py, tests/test_shared_steps.py, and more in tests/test_cards.py.
- A real QEMU VM without a system in it, read over VNC and over QEMU's own line with the shared code: the same picture both ways, every pixel.
- Not tried: displays of a VM on libvirt or with a system in it, a VNC server other than QEMU's, real network cards going down and up, a real download of a system or drivers, root's files on a real computer, Fedora and openSUSE.
