# MeshCentral with MySQL or MariaDB

`mysql.patch` goes on the 1.47.0 source (`patch -p1`). It touches mesh_setup.py, mesh_pages.py, share_options_pages.py (`only_when`), later.py (the database password is in no draft), the README and tests/test_mesh_setup.py.

- **Accounts** are found whatever database the server uses. Before, only the built-in file was looked at.
- **Database** on the page "Set up a server on this computer", or `--database existing|new|builtin`. Without a choice it stays as it is.
- **Moving** to an empty database: the server stops, its data folder is copied to `before-database-change-…`, MeshCentral's own `--nedbtodb` copies everything, and the numbers are compared. If something is missing, the old settings come back.
- **A database with a MeshCentral in it** is never written over. If the server has accounts too, it takes `--take` or the tick.
- The keys of the server are never touched.
- The name for the account may stay empty when there are accounts.

Tested in an Ubuntu 26.04 with MySQL 8.4.13, and against MariaDB 10.11: moving 2 accounts and 301 computers to each, going back, both sides with accounts, a wrong password, no server at the port, a database of another program, one that may only be read, one that refuses new lines, a server set up by hand on MariaDB, and a database that is gone.
Not tested: installing MySQL on a computer that has none, because the test system has no systemd, and MeshCentral's own nightly backup from there. Its command, mysqldump, was run with the same sign-in and worked.
The same 4 tests fail here as before: test_assistant 1, test_share_foreign 2, test_identify 1.

`as-it-is-now.patch` goes on top of `mysql.patch`. Two-step sign-in and Wayland on the setup page are lists that start with "As it is now", like the database, and send nothing unless the person chooses. The page can't read the server's settings without root, and a tick turned two-step sign-in back on by accident. mesh_setup.py is not changed by it.
