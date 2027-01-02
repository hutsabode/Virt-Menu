"""Passwords for remote desktops, in the keyring of the desktop, where the sign-in to Ubuntu protects them."""
import gi

from .debug import log

try:
    gi.require_version("Secret", "1")
    from gi.repository import GLib, Secret
    SCHEMA = Secret.Schema.new("org.virtmenu.Rdp", Secret.SchemaFlags.NONE, {"vm": Secret.SchemaAttributeType.STRING})
except (ImportError, ValueError):
    Secret = None


def keep(uuid, title, password, what="Remote Desktop of"):
    """True if the keyring took it. uuid: the VM's, or another name that finds it again. what: goes before the title in the keyring's own list."""
    if not Secret:
        return False
    try:
        return Secret.password_store_sync(SCHEMA, {"vm": uuid}, Secret.COLLECTION_DEFAULT, f"virtual-virtman: {what} {title}", password, None)
    except GLib.Error as e:
        log.info("Keyring: %s", e.message)
        return False


def find(uuid):
    """The stored password, or None. A keyring that stays locked is no error: the person is then asked for the password as usual."""
    if not Secret:
        return None
    try:
        return Secret.password_lookup_sync(SCHEMA, {"vm": uuid}, None)
    except GLib.Error as e:
        log.info("Keyring: %s", e.message)
        return None


def forget(uuid):
    """Delete the stored password, for example after it turned out to be wrong."""
    if Secret:
        try:
            Secret.password_clear_sync(SCHEMA, {"vm": uuid}, None)
        except GLib.Error as e:
            log.info("Keyring: %s", e.message)


def every():
    """All passwords that virtual-virtman keeps: [{"vm", "label", "password"}], for the backup of the settings. Asks the person to open the keyring when it is locked.
    Raises OSError when it stays locked, because a backup without the passwords must not look like one that has them."""
    if not Secret:
        return []
    try:
        flags = Secret.SearchFlags.ALL | Secret.SearchFlags.UNLOCK | Secret.SearchFlags.LOAD_SECRETS
        out = []
        for item in Secret.password_search_sync(SCHEMA, {}, flags, None):
            value = item.retrieve_secret_sync(None)
            if value is None:
                raise OSError("The keyring with the saved passwords stayed locked.")
            out.append({"vm": item.get_attributes()["vm"], "label": item.get_label(), "password": value.get_text()})
        return sorted(out, key=lambda x: x["vm"])
    except GLib.Error as e:
        log.info("Keyring: %s", e.message)
        raise OSError(f"The keyring with the saved passwords did not answer: {e.message}") from e


def put_back(items):
    """Store what every() gave. Raises OSError when the keyring does not take one."""
    if items and not Secret:
        raise OSError("There is no keyring here.")
    try:
        for x in items:
            if not Secret.password_store_sync(SCHEMA, {"vm": x["vm"]}, Secret.COLLECTION_DEFAULT, x["label"], x["password"], None):
                raise OSError("The keyring did not take a password.")
    except GLib.Error as e:
        raise OSError(f"The keyring did not take the passwords: {e.message}") from e
