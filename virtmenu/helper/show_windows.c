/* The window on a Windows VM's monitor that shows another picture. show.h explains the whole. */
#define COBJMACROS                                  /* the shortcut is made by Windows' own objects, called from C */
#include <winsock2.h>
#include <windows.h>
#include <windowsx.h>
#include <initguid.h>
#include <shlobj.h>
#include "show.h"
#include "through.h"

#define WAKE (WM_APP + 1)

static HWND front_of[SHOWS], boss;                  /* a window for each monitor that is lent, and one that nobody sees for messages */
static HCURSOR shape_of[SHOWS];
static uint32_t shape_had[SHOWS];
static BYTE held[SHOWS][512];                       /* keys that are down in the other VM: scan code, and 256 more for the extended ones */
static struct place at[SHOWS];                      /* where each window is */

/* ---- which monitors there are ---- */

struct search { struct place *to; int n, most; };

/* What the monitor says about itself. Windows keeps it in the registry, under the monitor's own path: \\?\DISPLAY#GSM5B55#5&1a2b3c&0&UID4352#{...} is
 * SYSTEM\CurrentControlSet\Enum\DISPLAY\GSM5B55\5&1a2b3c&0&UID4352 there. */
static void mark_monitor(struct place *t, const wchar_t *device)
{
    DISPLAY_DEVICEW screen = {.cb = sizeof screen};
    wchar_t key[300] = L"SYSTEM\\CurrentControlSet\\Enum\\";
    BYTE id[1024];
    DWORD size = sizeof id;
    if (!EnumDisplayDevicesW(device, 0, &screen, EDD_GET_DEVICE_INTERFACE_NAME) || wcsncmp(screen.DeviceID, L"\\\\?\\", 4)) return;
    wchar_t *end = wcsrchr(screen.DeviceID, L'#');
    if (end) *end = 0;                              /* the part in braces is not of the path */
    for (wchar_t *c = screen.DeviceID; *c; c++) if (*c == L'#') *c = L'\\';
    wcscat(key, screen.DeviceID + 4);               /* at most 128 letters, so it fits */
    wcscat(key, L"\\Device Parameters");
    if (!RegGetValueW(HKEY_LOCAL_MACHINE, key, L"EDID", RRF_RT_REG_BINARY, NULL, id, &size)) place_marks(t, id, size);
}

static BOOL CALLBACK found(HMONITOR m, HDC dc, RECT *r, LPARAM p)
{
    struct search *s = (void *)p;
    MONITORINFOEXW i;
    DISPLAY_DEVICEW card = {.cb = sizeof card}, screen = {.cb = sizeof screen};
    wchar_t text[200];
    (void)dc; (void)r;
    i.cbSize = sizeof i;
    if (s->n >= s->most || !GetMonitorInfoW(m, (MONITORINFO *)&i)) return TRUE;
    struct place *t = &s->to[s->n++];
    t->x = i.rcMonitor.left;
    t->y = i.rcMonitor.top;
    t->w = i.rcMonitor.right - i.rcMonitor.left;
    t->h = i.rcMonitor.bottom - i.rcMonitor.top;
    t->main = i.dwFlags & MONITORINFOF_PRIMARY ? 1 : 0;
    /* The monitor's own name and its card, so that a person can tell a real one from the VM's virtual screen. */
    for (DWORD n = 0; EnumDisplayDevicesW(NULL, n, &card, 0); n++, card.cb = sizeof card)
        if (!wcscmp(card.DeviceName, i.szDevice)) break;
    EnumDisplayDevicesW(i.szDevice, 0, &screen, 0);
    swprintf(text, 200, L"%ls, %ls", screen.DeviceString, card.DeviceString);
    memset(t->name, 0, sizeof t->name);
    if (!WideCharToMultiByte(CP_UTF8, 0, text, -1, t->name, sizeof t->name, NULL, NULL)) t->name[sizeof t->name - 1] = 0;
    mark_monitor(t, i.szDevice);
    return TRUE;
}

static int by_place(const void *a, const void *b)   /* from left to right */
{
    const struct place *p = a, *q = b;
    return p->x != q->x ? (p->x > q->x) - (p->x < q->x) : (p->y > q->y) - (p->y < q->y);
}

int show_places(struct place *to, int most)
{
    struct search s = {to, 0, most};
    EnumDisplayMonitors(NULL, NULL, found, (LPARAM)&s);
    qsort(to, (size_t)s.n, sizeof *to, by_place);
    return s.n;
}

void show_wake(void) { if (boss) PostMessageW(boss, WAKE, 0, 0); }

/* ---- mouse and keys ---- */

/* Two VMs can show each other's screens on their own monitors. A copy of the screen has every window in it, also the one that covers it with the other VM's picture.
 * So each would send the other's picture back, for ever and with a flicker. Windows can leave a window out of every copy and take what is beneath instead. It can since
 * version 2004 (build 19041). Before that the same wish makes the window black in the copy, so it isn't asked there. */
#ifndef WDA_EXCLUDEFROMCAPTURE
#define WDA_EXCLUDEFROMCAPTURE 0x11
#endif
int show_hides(void)
{
    static int known = -1;
    if (known < 0) {
        LONG (WINAPI *version)(OSVERSIONINFOW *);       /* GetVersionEx says what the program was made for, and not what runs */
        OSVERSIONINFOW v = {.dwOSVersionInfoSize = sizeof v};
        FARPROC there = GetProcAddress(GetModuleHandleW(L"ntdll.dll"), "RtlGetVersion");
        memcpy(&version, &there, sizeof version);
        known = version && !version(&v) && (v.dwMajorVersion > 10 || (v.dwMajorVersion == 10 && v.dwBuildNumber >= 19041));
    }
    return known;
}

/* The mouse of a window that shows this VM elsewhere has to reach the program that is seen there, and that lies beneath the window here. The mouse of the person in front of
 * this monitor has to reach the window. Both are the same mouse for Windows, so the one that plays it says it first. */
static ULONGLONG through_since;                     /* 0: the windows take the mouse */

static void let_through(int on)
{
    if (!on == !through_since) { if (on) through_since = GetTickCount64(); return; }
    through_since = on ? GetTickCount64() : 0;
    if (on) SetPropW(boss, SHOW_THROUGH_MARK, (HANDLE)1); else RemovePropW(boss, SHOW_THROUGH_MARK);
    for (int i = 0; i < SHOWS; i++)
        if (front_of[i]) {
            LONG_PTR style = GetWindowLongPtrW(front_of[i], GWL_EXSTYLE);
            SetWindowLongPtrW(front_of[i], GWL_EXSTYLE, on ? style | WS_EX_TRANSPARENT : style & ~(LONG_PTR)WS_EX_TRANSPARENT);
        }
}

static int number_of(HWND w)
{
    for (int i = 0; w && i < SHOWS; i++) if (front_of[i] == w) return i;
    return -1;
}

static void release_keys(int n)                     /* or a key would stay down in the other VM for ever */
{
    for (int i = 0; i < 512; i++)
        if (held[n][i]) {
            held[n][i] = 0;
            show_input(n, IN_KEY, i & 255, 0, i >> 8);
        }
}

/* While the person works in the window, every key goes to the VM that is shown, also Alt+Tab and the Windows key. An ordinary
 * window would not get those. Scroll Lock stays here and gives the monitor back. Ctrl+Alt+Del always stays here, because Windows gives
 * it to nobody. */
static LRESULT CALLBACK key(int code, WPARAM what, LPARAM p)
{
    const KBDLLHOOKSTRUCT *k = (void *)p;
    int n = code == HC_ACTION ? number_of(GetForegroundWindow()) : -1;
    if (n < 0 || !shows[n].on || k->dwExtraInfo == SHOW_KEY_MARK) return CallNextHookEx(NULL, code, what, p);
    int down = what == WM_KEYDOWN || what == WM_SYSKEYDOWN, extended = k->flags & LLKHF_EXTENDED ? 1 : 0;
    if (k->vkCode == VK_SCROLL) {
        if (down) { release_keys(n); show_leave(n); }
        return 1;
    }
    if (k->scanCode && k->scanCode < 256) {
        held[n][k->scanCode + 256 * (DWORD)extended] = (BYTE)down;
        show_input(n, IN_KEY, (int32_t)k->scanCode, down, extended);
    }
    return 1;
}

static HCURSOR cursor_from(const struct show *s)    /* this VM's pointer takes the shape of the other one's */
{
    BITMAPV5HEADER h = {.bV5Size = sizeof h, .bV5Width = (LONG)s->pw, .bV5Height = -(LONG)s->ph, .bV5Planes = 1, .bV5BitCount = 32,
                        .bV5Compression = BI_BITFIELDS, .bV5RedMask = 0xff0000, .bV5GreenMask = 0xff00, .bV5BlueMask = 0xff, .bV5AlphaMask = 0xff000000};
    void *bits = NULL;
    HDC dc = GetDC(NULL);
    HBITMAP color = CreateDIBSection(dc, (BITMAPINFO *)&h, DIB_RGB_COLORS, &bits, NULL, 0);
    HBITMAP mask = CreateBitmap((int)s->pw, (int)s->ph, 1, 1, NULL);
    ReleaseDC(NULL, dc);
    HCURSOR c = NULL;
    if (color && mask && bits) {
        memcpy(bits, s->shape, (size_t)s->pw * s->ph * 4);
        ICONINFO i = {FALSE, s->hot_x, s->hot_y, mask, color};
        c = CreateIconIndirect(&i);
    }
    if (color) DeleteObject(color);
    if (mask) DeleteObject(mask);
    return c;
}

static void set_inside(int n, int inside)
{
    if (shows[n].inside == inside) return;
    show_lock();
    shows[n].inside = inside;                       /* the pointer in the picture appears or disappears */
    show_unlock();
    show_wake();
}

static LRESULT CALLBACK window(HWND w, UINT m, WPARAM a, LPARAM b)
{
    int n = number_of(w);
    if (w == boss && m == SHOW_THROUGH) { let_through(a == 1); return 1; }
    if (n < 0) return DefWindowProcW(w, m, a, b);
    static const UINT down[] = {WM_LBUTTONDOWN, WM_MBUTTONDOWN, WM_RBUTTONDOWN}, up[] = {WM_LBUTTONUP, WM_MBUTTONUP, WM_RBUTTONUP};
    switch (m) {
    case WM_MOUSEMOVE: {
        TRACKMOUSEEVENT t = {sizeof t, TME_LEAVE, w, 0};
        TrackMouseEvent(&t);
        set_inside(n, 1);
        show_mouse(n, GET_X_LPARAM(b), GET_Y_LPARAM(b));
        return 0;
    }
    case WM_MOUSELEAVE: set_inside(n, 0); return 0;
    case WM_LBUTTONDOWN: case WM_MBUTTONDOWN: case WM_RBUTTONDOWN: case WM_LBUTTONUP: case WM_MBUTTONUP: case WM_RBUTTONUP:
        for (int i = 0; i < 3; i++)
            if (m == down[i] || m == up[i]) {
                if (m == down[i]) { SetForegroundWindow(w); SetCapture(w); }       /* a drag may leave the monitor */
                else if (!(a & (MK_LBUTTON | MK_MBUTTON | MK_RBUTTON))) ReleaseCapture();
                show_mouse(n, GET_X_LPARAM(b), GET_Y_LPARAM(b));
                show_input(n, IN_BUTTON, i + 1, m == down[i], 0);
            }
        return 0;
    case WM_XBUTTONDOWN: case WM_XBUTTONUP:
        show_input(n, IN_BUTTON, GET_XBUTTON_WPARAM(a) == XBUTTON1 ? 4 : 5, m == WM_XBUTTONDOWN, 0);
        return TRUE;
    case WM_MOUSEWHEEL: show_input(n, IN_WHEEL, GET_WHEEL_DELTA_WPARAM(a), 0, 0); return 0;
    case WM_MOUSEHWHEEL: show_input(n, IN_WHEEL, 0, GET_WHEEL_DELTA_WPARAM(a), 0); return 0;
    case WM_KILLFOCUS: release_keys(n); return 0;
    case WM_SETCURSOR: SetCursor(shows[n].visible && shape_of[n] ? shape_of[n] : NULL); return TRUE;
    case WM_ERASEBKGND: return 1;
    case WM_CLOSE: return 0;                        /* Alt+F4 belongs to the VM that is shown */
    case WM_PAINT: {                                /* something was in front of it: draw everything again */
        PAINTSTRUCT p;
        BeginPaint(w, &p);
        show_lock();
        shows[n].new_from = 0;
        shows[n].new_to = shows[n].h;
        show_unlock();
        EndPaint(w, &p);
        show_wake();
        return 0;
    }
    }
    return DefWindowProcW(w, m, a, b);
}

/* ---- the icon that opens Virt Menu ---- */

/* A shortcut to Edge, which shows the page as a window of its own, without tabs. Edge is part of Windows 10 and 11. */
static BOOL make_shortcut(const wchar_t *file, const wchar_t *program, const wchar_t *words)
{
    IShellLinkW *link = NULL;
    IPersistFile *disk = NULL;
    wchar_t mine[MAX_PATH];
    if (FAILED(CoCreateInstance(&CLSID_ShellLink, NULL, CLSCTX_INPROC_SERVER, &IID_IShellLinkW, (void **)&link))) return FALSE;
    GetModuleFileNameW(NULL, mine, MAX_PATH);
    IShellLinkW_SetPath(link, program);
    IShellLinkW_SetArguments(link, words);
    IShellLinkW_SetIconLocation(link, mine, 0);     /* the helper has Virt Menu's icon */
    BOOL ok = SUCCEEDED(IShellLinkW_QueryInterface(link, &IID_IPersistFile, (void **)&disk)) && SUCCEEDED(IPersistFile_Save(disk, file, TRUE));
    if (disk) IPersistFile_Release(disk);
    IShellLinkW_Release(link);
    return ok;
}

/* Puts it on everybody's desktop, and into the folder of what starts by itself. The same places and names as in virtmenu/in_vm.py, which does this
 * through the guest agent, so either way finds what the other one made. */
int show_icon(const char *address, int start)
{
    static const int places[] = {CSIDL_COMMON_DESKTOPDIRECTORY, CSIDL_COMMON_STARTUP};
    static const wchar_t *homes[] = {L"ProgramFiles(x86)", L"ProgramFiles"};
    wchar_t edge[MAX_PATH] = L"", folder[MAX_PATH], shortcut[MAX_PATH + 40], page[MAX_PATH + 40], where[SHOW_ADDRESS], words[SHOW_ADDRESS + 16];
    int ok = 1;
    MultiByteToWideChar(CP_UTF8, 0, address, -1, where, SHOW_ADDRESS);
    swprintf(words, SHOW_ADDRESS + 16, L"--app=%ls", where);
    for (int i = 0; i < 2 && !*edge; i++) {
        wchar_t home[MAX_PATH];
        DWORD n = GetEnvironmentVariableW(homes[i], home, MAX_PATH - 60);
        if (!n || n >= MAX_PATH - 60) continue;
        swprintf(edge, MAX_PATH, L"%ls\\Microsoft\\Edge\\Application\\msedge.exe", home);
        if (GetFileAttributesW(edge) == INVALID_FILE_ATTRIBUTES) *edge = 0;
    }
    HRESULT com = CoInitializeEx(NULL, COINIT_APARTMENTTHREADED);
    for (int i = 0; i < 2; i++) {
        if (FAILED(SHGetFolderPathW(NULL, places[i], NULL, 0, folder))) { ok = 0; continue; }
        swprintf(shortcut, MAX_PATH + 40, L"%ls\\Virt Menu.lnk", folder);
        swprintf(page, MAX_PATH + 40, L"%ls\\Virt Menu.url", folder);
        DeleteFileW(shortcut);                      /* what was wanted before */
        DeleteFileW(page);
        if (!*address || (i && !start)) continue;
        /* Without Edge, a page address that opens in whatever browser there is */
        if (*edge ? !make_shortcut(shortcut, edge, words) : !WritePrivateProfileStringW(L"InternetShortcut", L"URL", where, page)) ok = 0;
    }
    if (SUCCEEDED(com)) CoUninitialize();
    SHChangeNotify(SHCNE_ASSOCCHANGED, SHCNF_IDLIST, NULL, NULL);      /* the desktop shows it at once */
    if (!ok) note("The Virt Menu icon could not be made (%lu).", GetLastError());
    else note(*address ? "The Virt Menu icon is on the desktop." : "The Virt Menu icon was taken away.");
    return ok;
}

/* ---- the windows ---- */

static void close_one(int n)
{
    HWND w = front_of[n];
    if (!w) return;
    release_keys(n);
    front_of[n] = NULL;
    DestroyWindow(w);
    show_lock();
    free(shows[n].out);
    shows[n].out = NULL;
    shows[n].inside = 0;
    show_unlock();
    note("Monitor %d is given back.", n + 1);
}

/* Makes the windows fit what Virt Menu wants, and draws what is new. */
static void look_after(void)
{
    static ULONGLONG listed;
    static struct place now[SHOWS];
    static int count;
    if (GetTickCount64() - listed > 500 || !count) {       /* somebody may change the resolution */
        listed = GetTickCount64();
        memset(now, 0, sizeof now);
        count = show_places(now, SHOWS);
    }
    int any = 0;
    for (int i = 0; i < SHOWS; i++) {
        struct show *s = &shows[i];
        show_lock();
        int on = s->on && i < count;
        show_unlock();
        if (!on) { close_one(i); continue; }
        any = 1;
        if (front_of[i] && memcmp(&at[i], &now[i], 4 * sizeof(int32_t))) close_one(i);
        if (!front_of[i]) {
            /* It appears without taking the keyboard away from whatever the person does on another monitor. */
            at[i] = now[i];
            uint32_t *out = malloc((size_t)at[i].w * at[i].h * 4);
            if (!out) continue;
            front_of[i] = CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, L"VirtMenuShow", L"Virt Menu", WS_POPUP, at[i].x, at[i].y, at[i].w,
                                          at[i].h, NULL, NULL, GetModuleHandleW(NULL), NULL);
            show_lock();
            show_fit(s, out, at[i].w, at[i].h);
            show_unlock();
            SetWindowPos(front_of[i], HWND_TOPMOST, at[i].x, at[i].y, at[i].w, at[i].h, SWP_NOACTIVATE | SWP_SHOWWINDOW);
            /* From now on a click gives it the keys. Only a layered window can let the mouse through to other programs. It is as solid as any other */
            SetWindowLongPtrW(front_of[i], GWL_EXSTYLE, WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_LAYERED | (through_since ? WS_EX_TRANSPARENT : 0));
            SetLayeredWindowAttributes(front_of[i], 0, 255, LWA_ALPHA);
            if (show_hides() && !SetWindowDisplayAffinity(front_of[i], WDA_EXCLUDEFROMCAPTURE))
                note("Monitor %d: the picture there will also be in the copies of this screen (%lu).", i + 1, GetLastError());
            HDC dc = GetDC(front_of[i]);
            PatBlt(dc, 0, 0, at[i].w, at[i].h, BLACKNESS);
            ReleaseDC(front_of[i], dc);
            note("Monitor %d (%d x %d) shows another picture now, %u x %u.", i + 1, at[i].w, at[i].h, s->w, s->h);
        }
        int from, to;
        long long began = show_clock();
        show_lock();
        if (s->shape_count != shape_had[i]) {
            HCURSOR old = shape_of[i];
            shape_had[i] = s->shape_count;
            shape_of[i] = cursor_from(s);
            if (s->inside) SetCursor(shape_of[i]);
            if (old) DestroyIcon(old);
        }
        int draw = show_mix(s, &from, &to), report = s->finished;
        show_unlock();
        if (draw) {                                 /* only this thread writes to out, so it needs no lock */
            BITMAPINFO b = {.bmiHeader = {sizeof b.bmiHeader, s->ow, -(to - from), 1, 32, BI_RGB, 0, 0, 0, 0, 0}};
            HDC dc = GetDC(front_of[i]);
            SetDIBitsToDevice(dc, 0, from, (DWORD)s->ow, (DWORD)(to - from), 0, 0, 0, (UINT)(to - from), s->out + (size_t)from * s->ow, &b, DIB_RGB_COLORS);
            GdiFlush();
            ReleaseDC(front_of[i], dc);
        }
        if (report) show_drawn(i, began);
    }
    SetThreadExecutionState(any ? ES_CONTINUOUS | ES_DISPLAY_REQUIRED : ES_CONTINUOUS);        /* the monitor stays on while it is lent */
}

int run_show(void)
{
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);     /* real pixels, however large the text is */
    HINSTANCE me = GetModuleHandleW(NULL);
    WNDCLASSW c = {.lpfnWndProc = window, .hInstance = me, .lpszClassName = L"VirtMenuShow"};
    RegisterClassW(&c);
    boss = CreateWindowExW(0, L"VirtMenuShow", L"", 0, 0, 0, 0, 0, HWND_MESSAGE, NULL, me, NULL);
    show_start();
    HHOOK keys = NULL;
    SetTimer(boss, 1, 250, NULL);                   /* a resolution can change without any message from Virt Menu */
    for (MSG m; GetMessageW(&m, NULL, 0, 0) > 0;) {
        if (m.hwnd == boss && (m.message == WAKE || m.message == WM_TIMER)) {
            MSG more;                               /* many wakes are one look */
            while (PeekMessageW(&more, boss, WAKE, WAKE, PM_REMOVE)) { }
            if (through_since && GetTickCount64() - through_since > 500) let_through(0);      /* that mouse rests, or its process ended */
            look_after();
            int any = 0;
            for (int i = 0; i < SHOWS; i++) any |= front_of[i] != NULL;
            /* The keys are watched only while a monitor is lent. */
            if (any && !keys) keys = SetWindowsHookExW(WH_KEYBOARD_LL, key, me, 0);
            if (!any && keys) { UnhookWindowsHookEx(keys); keys = NULL; }
        } else {
            TranslateMessage(&m);
            DispatchMessageW(&m);
        }
    }
    return 1;
}
