/* Keeps a Linux VM's screen on, and unlocked, for as long as it shows something of the other computer. show_linux.c includes this file.
 *
 * GNOME and KDE turn the screen off after some minutes without this VM's own mouse or keyboard, and then lock it. A film of the other computer went dark like that, and a program that was moved here
 * was behind the lock screen, where nobody sees it. In Windows, one call in show_windows.c does this.
 *
 * What video players do is right here, too: they ask the desktop over D-Bus, by the name org.freedesktop.ScreenSaver, which GNOME, KDE and XFCE answer to. It counts until it is taken back or the
 * connection ends, so nothing stays behind when the helper stops. What the person has set is not changed, and locking the screen by hand still works.
 *
 * An answer can take seconds, so a thread of its own asks, and no picture waits for it. */

#define SAVER "org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver", "org.freedesktop.ScreenSaver"
#define ASK_AGAIN 30                                /* seconds after which a desktop that didn't agree is asked again. It may still be starting */

static atomic_int stays_on;                         /* whether the screen has to stay on now */

static void *keep_on(void *unused)
{
    /* Part of systemd, which the helper needs in any case. Loaded only now, like the X libraries, so that the helper also starts without it */
    void *lib = dlopen("libsystemd.so.0", RTLD_NOW);
    int (*open_bus)(void **) = lib ? (int (*)(void **))dlsym(lib, "sd_bus_open_user") : NULL;
    int (*call)(void *, const char *, const char *, const char *, const char *, void *, void **, const char *, ...) =
        lib ? (int (*)(void *, const char *, const char *, const char *, const char *, void *, void **, const char *, ...))dlsym(lib, "sd_bus_call_method") : NULL;
    void *(*close_bus)(void *) = lib ? (void *(*)(void *))dlsym(lib, "sd_bus_flush_close_unref") : NULL;
    void *bus = NULL;
    int said = 0;
    (void)unused;
    if (!open_bus || !call || !close_bus) { note("This VM's screen can go dark while it shows programs: libsystemd is missing."); return NULL; }
    for (int wait = 0;; sleep(1)) {
        if (wait) wait--;
        if (!atomic_load(&stays_on)) {
            if (bus) bus = close_bus(bus);          /* the desktop takes it back by itself when the one who asked has gone */
            wait = 0;
        } else if (!bus && !wait) {
            int bad = open_bus(&bus);
            if (bad < 0) bus = NULL;
            else if ((bad = call(bus, SAVER, "Inhibit", NULL, NULL, "ss", "virtual-virtman", "Programs of another computer are shown here")) < 0) bus = close_bus(bus);
            if (bad < 0) wait = ASK_AGAIN;
            if (said != (bad < 0 ? 2 : 1)) {        /* once for each way it can go, and not every time */
                said = bad < 0 ? 2 : 1;
                if (bad < 0) note("This VM's screen can go dark while it shows programs: the desktop doesn't keep it on (%s).", strerror(-bad));
                else note("This VM's screen stays on while it shows programs of the other computer.");
            }
        }
    }
    return NULL;
}

/* on: whether anything of the other computer is shown here now. Called with every round of the windows, so it costs nothing when nothing changes. */
static void stay_on(int on)
{
    static int started;
    pthread_t t;
    atomic_store(&stays_on, on);
    if (!on || started) return;
    started = 1;
    if (!pthread_create(&t, NULL, keep_on, NULL)) pthread_detach(t);
}
