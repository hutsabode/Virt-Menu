# Four failing tests

Take `failing-tests.patch`. It goes on `virtmenu/wip/next-source.tar.gz` of 28 December 2026 (1.65.0), inside `virtmenu/`, with `patch -p1`. The version number is unchanged.

- **Our code, `share_foreign.py`** (two tests in `test_share_foreign.py`): it passed `as_cryptography` to pyOpenSSL, which knows that only from 24.3 on. With an older one, every
  Deskflow or Barrier computer with encryption was dropped. Ubuntu 26.04 has 25.3 and Leap 16 has 25.0, so they are not affected. The argument was the default anyway, so it is gone.
- **The test, `test_identify.py`**: it expected one exact pixel place, which depends on the fonts. It now works the place out from the real width of the text.
- **The computer the tests ran on, `test_awake.py`**: the package `pci.ids` was missing. Nothing to change, because Virt Menu's DEB needs `pciutils`, which brings it through `libpci3`.
- **`tests/conftest.py`**, its setting for the system stays: the tests now ask for GTK 3 first. With GTK 4 installed too, a test file could fail to load, depending on which file ran before it.

All tests on Ubuntu 24.04: 1745 passed, 24 skipped, none failed. The three files also pass with pyOpenSSL 25.3.0. Not run on Ubuntu 26.04 itself, nor with a real Deskflow computer.
