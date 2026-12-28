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
        return Secret.password_store_sync(SCHEMA, {"vm": uuid}, Secret.COLLECTION_DEFAULT, f"Virt Menu: {what} {title}", password, None)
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
