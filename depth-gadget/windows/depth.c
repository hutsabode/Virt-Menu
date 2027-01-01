/* Depth Gadget: the Amiga's front/back button for Windows 10 and 11.
 *
 * Each click sends the window in front to the back of its monitor's pile, and the next one is in front and has the keyboard. Clicking on and on at the same spot goes through all windows
 * in a steady order and then starts over. The program for Ubuntu (linux/extension/extension.js) does the same and has the same settings.
 *
 * Every button is a small window of its own that stays on top: one in the upper right corner of each monitor, left of the place where full-size windows have their own buttons, and one on
 * each taskbar. Nothing is put into other programs, so a fault here can't harm them, and ending this program takes everything away.
 */
#ifndef UNICODE
#define UNICODE
#define _UNICODE
#endif
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <commctrl.h>
#include <dwmapi.h>
#include <shellapi.h>
#include <stdarg.h>
#include <stdio.h>
#include <wchar.h>

#define VERSION L"1.0.0"
#define BUTTON_CLASS L"DepthGadgetButton"
#define SETTINGS_CLASS L"DepthGadgetSettings"
#define KEY L"Software\\Depth Gadget"
#define RUN L"Software\\Microsoft\\Windows\\CurrentVersion\\Run"
#define WIDE 52                                 /* the corner button at 100 %, in pixels of an unenlarged screen */
#define HIGH 34
#define MOST 1000                               /* windows that are looked at */
#define BUTTONS 32
#define LINES 60                                /* what the report keeps */
#define ABOUT_CLOCK 190                         /* a taskbar of another monitor doesn't tell how wide its clock is, so this much is left free */

enum { CORNER, BAR, FULL, SCALE, DISTANCE, SETTINGS };
static const WCHAR *const names[SETTINGS] = {L"Corner", L"Bar", L"FullScreen", L"Size", L"Distance"};
static const int lowest[SETTINGS] = {0, 0, 0, 50, 0}, highest[SETTINGS] = {1, 1, 1, 400, 4000};
static int settings[SETTINGS] = {1, 1, 1, 100, 240};

typedef struct {
    HWND w, bar;                                /* bar: the taskbar that it is on, or NULL in the corner */
    HMONITOR monitor;
    RECT at;
    int shown, pressed, used;
} Button;
static Button buttons[BUTTONS];
static HINSTANCE me;
static HWND panel, boxes[SETTINGS], start_box, report_box, copy_button;
static HFONT font, mono;
static WCHAR notes[LINES][300];
static int note_count;

/* ---- the report ---- */

static void note(const WCHAR *form, ...) {
    WCHAR text[260];
    SYSTEMTIME t;
    va_list all;
    va_start(all, form);
    _vsnwprintf(text, 259, form, all);
    text[259] = 0;
    va_end(all);
    GetLocalTime(&t);
    _snwprintf(notes[note_count++ % LINES], 299, L"%02d:%02d:%02d.%03d %ls", t.wHour, t.wMinute, t.wSecond, t.wMilliseconds, text);
}

/* The program and the window's number. No titles, because they can hold private things, such as the name of a web page. */
static const WCHAR *name(HWND w) {
    static WCHAR out[4][120];
    static int turn;
    WCHAR *to = out[turn++ % 4], path[MAX_PATH] = L"?";
    DWORD process = 0, length = MAX_PATH;
    if (!w) return L"none";
    GetWindowThreadProcessId(w, &process);
    HANDLE h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, process);
    if (h) {
        if (!QueryFullProcessImageNameW(h, 0, path, &length)) wcscpy(path, L"?");
        CloseHandle(h);
    }
    const WCHAR *last = wcsrchr(path, L'\\');
    _snwprintf(to, 119, L"%.80ls#%x", last ? last + 1 : path, (unsigned)(UINT_PTR)w);
    return to;
}

/* ---- the windows ---- */

/* The windows that a person would call one: what the taskbar shows, and their dialogs. Minimized ones stay minimized, because that was somebody's wish. Windows that are always on top can't
 * go to the back, so they don't take part. "Cloaked" windows are there for Windows only: those of other virtual desktops, and sleeping apps. */
static int usable(HWND w) {
    LONG_PTR more = GetWindowLongPtrW(w, GWL_EXSTYLE);
    WCHAR class[64] = L"";
    DWORD cloaked = 0;
    RECT r;
    if (!IsWindowVisible(w) || IsIconic(w) || more & (WS_EX_TOPMOST | WS_EX_NOACTIVATE) || (more & WS_EX_TOOLWINDOW && !(more & WS_EX_APPWINDOW))) return 0;
    if (SUCCEEDED(DwmGetWindowAttribute(w, DWMWA_CLOAKED, &cloaked, sizeof cloaked)) && cloaked) return 0;
    if (!GetWindowRect(w, &r) || r.right - r.left < 2 || r.bottom - r.top < 2 || !GetWindowTextLengthW(w)) return 0;
    GetClassNameW(w, class, 64);
    return wcscmp(class, L"Progman") && wcscmp(class, L"WorkerW") && wcscmp(class, L"Windows.UI.Core.CoreWindow");
}

typedef struct { HWND root, members[16]; int count; } Pile;     /* a window with its dialogs, the top one first. They go together: Windows keeps a dialog in front of its window */

/* The piles of one monitor, the one in front first. */
static int find_piles(HMONITOR monitor, Pile *out, int most) {
    int count = 0, seen = 0;
    for (HWND w = GetTopWindow(NULL); w && seen < 20000; w = GetWindow(w, GW_HWNDNEXT), seen++) {
        if (!usable(w)) continue;
        HWND root = w;                          /* GA_ROOTOWNER isn't enough: it finds the owner of popup windows only */
        for (HWND owner; (owner = GetWindow(root, GW_OWNER));) root = owner;
        if (MonitorFromWindow(usable(root) ? root : w, MONITOR_DEFAULTTONEAREST) != monitor) continue;
        int i = 0;
        while (i < count && out[i].root != root) i++;
        if (i == most) break;
        if (i == count) out[count++] = (Pile){.root = root};
        if (out[i].count < 16) out[i].members[out[i].count++] = w;
    }
    return count;
}

/* Whether this window covers its whole monitor as a film or a game does. A maximized window does so as well where the taskbar hides itself, but that one has a title bar. */
static int is_full(HWND w, HMONITOR monitor) {
    MONITORINFO m = {sizeof m};
    RECT r;
    if (!GetMonitorInfoW(monitor, &m) || !GetWindowRect(w, &r)) return 0;
    if (IsZoomed(w) && (GetWindowLongPtrW(w, GWL_STYLE) & WS_CAPTION) == WS_CAPTION) return 0;
    return r.left <= m.rcMonitor.left && r.top <= m.rcMonitor.top && r.right >= m.rcMonitor.right && r.bottom >= m.rcMonitor.bottom;
}

/* ---- what a click does ---- */

/* The piles that had their turn since everything was in front once. Usually the order of the windows alone is enough. But some programs change it themselves, such as the windows that
 * virtual-virtman shows in a VM, and then two windows would take turns forever without this. */
static struct { HMONITOR monitor; HWND front, seen[MOST]; int count; } rounds[BUTTONS];
static HWND expected;                           /* what shall be in front, for a look one second later */
static HMONITOR expected_on;

static void next_window(HMONITOR monitor, const WCHAR *where) {
    static Pile piles[MOST];
    int n = find_piles(monitor, piles, MOST), r = 0, next = 0;
    if (!n) { note(L"%ls: no window", where); return; }
    if (n == 1) {
        note(L"%ls: only one window", where);
        SetForegroundWindow(piles[0].members[0]);
        return;
    }
    while (r < BUTTONS - 1 && rounds[r].monitor && rounds[r].monitor != monitor) r++;
    if (rounds[r].monitor != monitor || rounds[r].front != piles[0].root) rounds[r].count = 0;          /* somebody chose another window meanwhile, so a new round begins with it */
    rounds[r].monitor = monitor;
    if (rounds[r].count < MOST) rounds[r].seen[rounds[r].count++] = piles[0].root;
    for (int i = 1; i < n && !next; i++) {
        int had = 0;
        for (int k = 0; k < rounds[r].count; k++) had |= rounds[r].seen[k] == piles[i].root;
        if (!had) next = i;
    }
    if (!next) {                                /* all had their turn */
        next = 1;
        rounds[r].count = 0;
        rounds[r].seen[rounds[r].count++] = piles[0].root;
    }
    /* The top one first and the window itself last. So the window is the lowest of all, and its dialogs are right above it. A program that hangs must not stop this one. */
    DWORD wrong = 0;
    for (int i = 0; i < piles[0].count; i++) {
        HWND w = piles[0].members[i];
        if (!SetWindowPos(w, HWND_BOTTOM, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | (IsHungAppWindow(w) ? SWP_ASYNCWINDOWPOS : 0))) wrong = GetLastError();
    }
    HWND to = piles[next].members[0];
    /* Windows lets this program choose who has the keyboard, because it got the last click */
    int given = SetForegroundWindow(to);
    if (!given) SetWindowPos(to, HWND_TOP, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS);
    rounds[r].front = piles[next].root;
    note(L"%ls, %d windows: %ls to the back, %ls in front%ls", where, n, name(piles[0].members[0]), name(to), given ? L"" : L", but Windows didn't give it the keyboard");
    if (wrong == ERROR_ACCESS_DENIED) note(L"  the first one runs as administrator, so Windows doesn't let it go to the back");
    else if (wrong) note(L"  Windows didn't move the first one: error %lu", wrong);
    expected = to;
    expected_on = monitor;
    SetTimer(panel, 2, 1000, NULL);
}

static void look_again(void) {
    static Pile piles[MOST];
    KillTimer(panel, 2);
    if (!find_piles(expected_on, piles, MOST)) return;
    if (piles[0].members[0] != expected) note(L"  1 s later %ls is in front instead", name(piles[0].members[0]));
    else if (GetForegroundWindow() != expected) note(L"  1 s later the keyboard is with %ls", name(GetForegroundWindow()));
}

/* ---- the buttons ---- */

static void box(HDC dc, int x, int y, int w, int h, COLORREF colour) {
    RECT r = {x, y, x + w, y + h};
    SetBkColor(dc, colour);
    ExtTextOutW(dc, 0, 0, ETO_OPAQUE, &r, NULL, 0, NULL);
}

/* The gadget of Workbench 2: two sheets, one over the other, on a raised plate. Pressed, the plate is sunken and the sheets change places. The black and the light line around it make it
 * stand out from any wallpaper. */
static void draw(HDC dc, int w, int h, int pressed) {
    int line = h < 26 ? 1 : (h + 8) / 17;
    COLORREF light = pressed ? 0 : RGB(255, 255, 255), dark = pressed ? RGB(255, 255, 255) : 0, grey = RGB(170, 170, 170);
    int sw = w * 46 / 100, sh = h * 42 / 100;
    box(dc, 0, 0, w, h, 0);
    box(dc, line, line, w - 2 * line, h - 2 * line, dark);
    box(dc, line, line, w - 3 * line, h - 3 * line, light);
    box(dc, 2 * line, 2 * line, w - 4 * line, h - 4 * line, RGB(102, 136, 187));
    for (int i = 0; i < 2; i++) {
        int x = w * (i ? 38 : 16) / 100, y = h * (i ? 40 : 18) / 100;
        box(dc, x, y, sw, sh, 0);
        box(dc, x + line, y + line, sw - 2 * line, sh - 2 * line, i != pressed ? RGB(255, 255, 255) : grey);
    }
}

static void show_settings(void);

static LRESULT CALLBACK button_proc(HWND w, UINT message, WPARAM a, LPARAM b) {
    Button *one = (Button *)GetWindowLongPtrW(w, GWLP_USERDATA);
    RECT r;
    POINT p = {(short)LOWORD(b), (short)HIWORD(b)};
    switch (message) {
    case WM_MOUSEACTIVATE: return MA_NOACTIVATE;                    /* the keyboard must not leave the window that has it */
    case WM_LBUTTONDOWN:
        SetCapture(w);
        one->pressed = 1;
        InvalidateRect(w, NULL, FALSE);
        return 0;
    case WM_LBUTTONUP:
        if (!one->pressed) return 0;
        ReleaseCapture();
        GetClientRect(w, &r);
        if (PtInRect(&r, p)) next_window(one->monitor, one->bar ? L"taskbar" : L"corner");
        return 0;
    case WM_CAPTURECHANGED:
        one->pressed = 0;
        InvalidateRect(w, NULL, FALSE);
        return 0;
    case WM_RBUTTONUP: show_settings(); return 0;
    case WM_ERASEBKGND: return 1;
    case WM_PAINT: {
        PAINTSTRUCT ps;
        HDC dc = BeginPaint(w, &ps);
        GetClientRect(w, &r);
        draw(dc, r.right, r.bottom, one->pressed);
        EndPaint(w, &ps);
        return 0;
    }
    }
    return DefWindowProcW(w, message, a, b);
}

static int dpi_of(HMONITOR monitor) {
    static HRESULT (WINAPI *ask)(HMONITOR, int, UINT *, UINT *);
    static int looked;
    UINT x = 96, y = 96;
    if (!looked++) {
        HMODULE lib = LoadLibraryExW(L"shcore.dll", NULL, LOAD_LIBRARY_SEARCH_SYSTEM32);
        if (lib) ask = (void *)GetProcAddress(lib, "GetDpiForMonitor");
    }
    if (ask) ask(monitor, 0, &x, &y);
    return x ? x : 96;
}

static void put(HMONITOR monitor, HWND bar, RECT at, int show) {
    Button *one = NULL;
    for (int i = 0; i < BUTTONS && !one; i++) if (buttons[i].w && buttons[i].monitor == monitor && buttons[i].bar == bar) one = &buttons[i];
    for (int i = 0; i < BUTTONS && !one; i++) if (!buttons[i].w) {
        one = &buttons[i];
        one->w = CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, BUTTON_CLASS, bar ? L"Front and back (taskbar)" : L"Front and back (corner)", WS_POPUP,
                                 at.left, at.top, at.right - at.left, at.bottom - at.top, NULL, NULL, me, NULL);
        if (!one->w) return;
        one->monitor = monitor; one->bar = bar; one->shown = 0;
        SetWindowLongPtrW(one->w, GWLP_USERDATA, (LONG_PTR)one);
    }
    if (!one) return;
    one->used = 1;
    /* Other windows that stay on top, and above all the taskbar when it is clicked, come in front of the button. Then it goes up again. Not for menus and the like: those belong in front. */
    int covered = 0, steps = 0;
    if (bar && show && one->shown) for (HWND w = GetWindow(one->w, GW_HWNDPREV); w && steps < 2000 && !covered; w = GetWindow(w, GW_HWNDPREV), steps++) covered = w == bar;
    if (one->shown == show && EqualRect(&one->at, &at) && !covered) return;
    SetWindowPos(one->w, HWND_TOPMOST, at.left, at.top, at.right - at.left, at.bottom - at.top, SWP_NOACTIVATE | (show ? SWP_SHOWWINDOW : SWP_HIDEWINDOW));
    InvalidateRect(one->w, NULL, FALSE);
    one->at = at;
    one->shown = show;
}

/* The window in front on a monitor, if it covers everything. */
static int full_screen_on(HMONITOR monitor) {
    static Pile first[1];
    return find_piles(monitor, first, 1) && is_full(first[0].members[0], monitor);
}

static BOOL CALLBACK each_monitor(HMONITOR monitor, HDC dc, LPRECT all, LPARAM unused) {
    (void)dc; (void)unused;
    int dpi = dpi_of(monitor), w = MulDiv(WIDE * settings[SCALE] / 100, dpi, 96), h = MulDiv(HIGH * settings[SCALE] / 100, dpi, 96), x = all->right - w - MulDiv(settings[DISTANCE], dpi, 96);
    if (x < all->left) x = all->left;
    RECT at = {x, all->top, x + w, all->top + h};
    POINT mouse;
    int show = 1;
    if (!settings[CORNER]) return TRUE;
    if (full_screen_on(monitor)) show = settings[FULL] && GetCursorPos(&mouse) && PtInRect(&at, mouse);       /* over a film or a game only while the mouse is at its place */
    put(monitor, NULL, at, show);
    return TRUE;
}

static void on_bar(HWND bar) {
    RECT r, tray = {0};
    if (!settings[BAR] || !bar || !IsWindowVisible(bar) || !GetWindowRect(bar, &r)) return;
    HMONITOR monitor = MonitorFromWindow(bar, MONITOR_DEFAULTTONEAREST);
    MONITORINFO m = {sizeof m};
    GetMonitorInfoW(monitor, &m);
    int h = r.bottom - r.top, w = h * WIDE / HIGH;
    if (r.right - r.left < 4 * h) return;       /* an upright one, which Windows 10 can have, is too narrow */
    HWND corner = FindWindowExW(bar, NULL, L"TrayNotifyWnd", NULL);
    int right = corner && GetWindowRect(corner, &tray) && tray.left > r.left + w && tray.left < r.right ? tray.left : r.right - MulDiv(ABOUT_CLOCK, dpi_of(monitor), 96);
    RECT at = {right - w, r.top, right, r.bottom};
    /* A taskbar that hides itself leaves only a line at the edge. The button goes with it. */
    int there = r.top < m.rcMonitor.bottom - 6 && r.bottom > m.rcMonitor.top + 6;
    put(monitor, bar, at, there && !full_screen_on(monitor));
}

static void place_buttons(void) {
    for (int i = 0; i < BUTTONS; i++) buttons[i].used = 0;
    EnumDisplayMonitors(NULL, NULL, each_monitor, 0);
    on_bar(FindWindowW(L"Shell_TrayWnd", NULL));
    for (HWND bar = NULL; (bar = FindWindowExW(NULL, bar, L"Shell_SecondaryTrayWnd", NULL));) on_bar(bar);
    for (int i = 0; i < BUTTONS; i++) if (buttons[i].w && !buttons[i].used) {
        DestroyWindow(buttons[i].w);
        memset(&buttons[i], 0, sizeof buttons[i]);
    }
}

static void CALLBACK heard(HWINEVENTHOOK hook, DWORD event, HWND w, LONG object, LONG child, DWORD thread, DWORD time) {
    (void)hook; (void)event; (void)w; (void)object; (void)child; (void)thread; (void)time;
    place_buttons();
}

/* ---- the settings ---- */

static int asked(const WCHAR *key, const WCHAR *what, DWORD *value) {
    DWORD size = sizeof *value;
    return !RegGetValueW(HKEY_CURRENT_USER, key, what, RRF_RT_REG_DWORD, NULL, value, &size);
}

static void load(void) {
    DWORD v;
    for (int i = 0; i < SETTINGS; i++) if (asked(KEY, names[i], &v) && (int)v >= lowest[i] && (int)v <= highest[i]) settings[i] = (int)v;
}

static void save(void) {
    for (int i = 0; i < SETTINGS; i++) RegSetKeyValueW(HKEY_CURRENT_USER, KEY, names[i], REG_DWORD, &settings[i], sizeof settings[i]);
}

static int starts(void) { return !RegGetValueW(HKEY_CURRENT_USER, RUN, L"Depth Gadget", RRF_RT_REG_SZ, NULL, NULL, NULL); }

static void set_start(int on) {
    WCHAR path[MAX_PATH], line[MAX_PATH + 16];
    if (!on) { RegDeleteKeyValueW(HKEY_CURRENT_USER, RUN, L"Depth Gadget"); return; }
    GetModuleFileNameW(NULL, path, MAX_PATH);
    _snwprintf(line, MAX_PATH + 15, L"\"%ls\" /quiet", path);
    line[MAX_PATH + 15] = 0;
    RegSetKeyValueW(HKEY_CURRENT_USER, RUN, L"Depth Gadget", REG_SZ, line, (DWORD)((wcslen(line) + 1) * sizeof *line));
}

typedef struct { WCHAR text[60000]; int at; } Report;
static void say(Report *r, const WCHAR *form, ...) {
    va_list all;
    va_start(all, form);
    int n = _vsnwprintf(r->text + r->at, 59990 - r->at, form, all);
    va_end(all);
    if (n > 0) r->at += n;
}

static BOOL CALLBACK tell_monitor(HMONITOR monitor, HDC dc, LPRECT all, LPARAM to) {
    static Pile piles[MOST];
    static int number;
    Report *r = (Report *)to;
    (void)dc;
    if (!r->text[0]) number = 0;
    say(r, L"Monitor %d: %ldx%ld at %ld,%ld, enlarged to %d %%%ls\r\n", ++number, all->right - all->left, all->bottom - all->top, all->left, all->top, dpi_of(monitor) * 100 / 96,
        full_screen_on(monitor) ? L", a full-screen program" : L"");
    for (int i = 0; i < BUTTONS; i++) if (buttons[i].w && buttons[i].monitor == monitor)
        say(r, L"  button, %ls: %ls, at %ld,%ld size %ldx%ld\r\n", buttons[i].bar ? L"taskbar" : L"corner", buttons[i].shown ? L"seen" : L"hidden", buttons[i].at.left, buttons[i].at.top,
            buttons[i].at.right - buttons[i].at.left, buttons[i].at.bottom - buttons[i].at.top);
    int n = find_piles(monitor, piles, MOST);
    for (int i = 0; i < n; i++) {
        HWND w = piles[i].members[0];
        RECT at = {0};
        GetWindowRect(w, &at);
        say(r, L"  %ls%ls: %ldx%ld at %ld,%ld%ls%ls\r\n", name(w), piles[i].count > 1 ? L" and more of it" : L"", at.right - at.left, at.bottom - at.top, at.left, at.top,
            is_full(w, monitor) ? L", full screen" : IsZoomed(w) ? L", maximized" : L"", w == GetForegroundWindow() ? L", has the keyboard" : L"");
    }
    return TRUE;
}

static const WCHAR *make_report(void) {
    static Report r;
    OSVERSIONINFOW v = {sizeof v};
    LONG (WINAPI *ask)(OSVERSIONINFOW *) = (void *)GetProcAddress(GetModuleHandleW(L"ntdll.dll"), "RtlGetVersion");
    memset(&r, 0, sizeof r);
    if (ask) ask(&v);
    say(&r, L"Depth Gadget " VERSION L", Windows %lu.%lu build %lu\r\nSettings:", v.dwMajorVersion, v.dwMinorVersion, v.dwBuildNumber);
    for (int i = 0; i < SETTINGS; i++) say(&r, L" %ls=%d", names[i], settings[i]);
    say(&r, L" StartWithWindows=%d\r\n\r\n", starts());
    EnumDisplayMonitors(NULL, NULL, tell_monitor, (LPARAM)&r);
    say(&r, L"\r\nWhat happened:\r\n");
    for (int i = note_count > LINES ? note_count - LINES : 0; i < note_count; i++) say(&r, L"%ls\r\n", notes[i % LINES]);
    return r.text;
}

enum { ID_BOX = 100, ID_START = 120, ID_REPORT, ID_COPY, ID_QUIT };

static void copy_report(HWND w) {
    const WCHAR *text = make_report();
    SetWindowTextW(report_box, text);
    size_t size = (wcslen(text) + 1) * sizeof *text;
    HGLOBAL h = GlobalAlloc(GMEM_MOVEABLE, size);
    if (!h) return;
    memcpy(GlobalLock(h), text, size);
    GlobalUnlock(h);
    if (OpenClipboard(w)) {
        EmptyClipboard();
        if (SetClipboardData(CF_UNICODETEXT, h)) h = NULL;
        CloseClipboard();
        SetWindowTextW(copy_button, h ? L"Copy" : L"Copied");
        SetTimer(w, 3, 2000, NULL);
    }
    if (h) GlobalFree(h);
}

static HWND add(const WCHAR *class, const WCHAR *text, DWORD style, int id) {
    HWND w = CreateWindowExW(!wcscmp(class, L"EDIT") ? WS_EX_CLIENTEDGE : 0, class, text, WS_CHILD | WS_VISIBLE | style, 0, 0, 10, 10, panel, (HMENU)(INT_PTR)id, me, NULL);
    return w;
}

static HWND words[2], quit_button, show_button;

static void arrange_settings(int dpi) {
    RECT r;
    GetClientRect(panel, &r);
#define PX(n) MulDiv(n, dpi, 96)
    if (font) DeleteObject(font);
    if (mono) DeleteObject(mono);
    font = CreateFontW(-PX(18), 0, 0, 0, FW_NORMAL, 0, 0, 0, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");
    mono = CreateFontW(-PX(14), 0, 0, 0, FW_NORMAL, 0, 0, 0, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, FIXED_PITCH, L"Consolas");
    HWND rows[] = {boxes[CORNER], boxes[BAR], boxes[FULL], start_box};
    int y = PX(14), wide = r.right - PX(32);
    for (int i = 0; i < 4; i++, y += PX(36)) MoveWindow(rows[i], PX(16), y, wide, PX(30), TRUE);
    for (int i = 0; i < 2; i++, y += PX(40)) {
        MoveWindow(boxes[SCALE + i], PX(16), y, PX(90), PX(32), TRUE);
        MoveWindow(words[i], PX(118), y + PX(4), wide - PX(102), PX(28), TRUE);
    }
    y += PX(8);
    MoveWindow(show_button, PX(16), y, PX(160), PX(40), TRUE);
    MoveWindow(copy_button, PX(188), y, PX(110), PX(40), TRUE);
    MoveWindow(quit_button, PX(310), y, PX(110), PX(40), TRUE);
    y += PX(52);
    MoveWindow(report_box, PX(16), y, wide, r.bottom - y - PX(16), TRUE);
    for (HWND w = GetWindow(panel, GW_CHILD); w; w = GetWindow(w, GW_HWNDNEXT)) SendMessageW(w, WM_SETFONT, (WPARAM)(w == report_box ? mono : font), TRUE);
}

static int filling;                             /* the fields are being filled by the program, so their changes aren't the person's */

static void show_settings(void) {
    WCHAR text[16];
    filling = 1;
    for (int i = 0; i < SETTINGS; i++) {
        if (i < SCALE) SendMessageW(boxes[i], BM_SETCHECK, settings[i], 0);
        else { _snwprintf(text, 15, L"%d", settings[i]); SetWindowTextW(boxes[i], text); }
    }
    SendMessageW(start_box, BM_SETCHECK, starts(), 0);
    filling = 0;
    ShowWindow(panel, IsIconic(panel) ? SW_RESTORE : SW_SHOW);
    SetForegroundWindow(panel);
}

static LRESULT CALLBACK panel_proc(HWND w, UINT message, WPARAM a, LPARAM b) {
    static UINT bar_made;
    switch (message) {
    case WM_CREATE:
        panel = w;
        bar_made = RegisterWindowMessageW(L"TaskbarCreated");
        /* The same words as in the settings of the program for Ubuntu */
        boxes[CORNER] = add(L"BUTTON", L"Button in the upper right corner of each screen", BS_AUTOCHECKBOX | WS_TABSTOP, ID_BOX + CORNER);
        boxes[BAR] = add(L"BUTTON", L"Button in the taskbar", BS_AUTOCHECKBOX | WS_TABSTOP, ID_BOX + BAR);
        boxes[FULL] = add(L"BUTTON", L"Also over full-screen programs, when the mouse is at its place", BS_AUTOCHECKBOX | WS_TABSTOP, ID_BOX + FULL);
        start_box = add(L"BUTTON", L"Start with Windows", BS_AUTOCHECKBOX | WS_TABSTOP, ID_START);
        boxes[SCALE] = add(L"EDIT", L"", ES_NUMBER | WS_TABSTOP, ID_BOX + SCALE);
        boxes[DISTANCE] = add(L"EDIT", L"", ES_NUMBER | WS_TABSTOP, ID_BOX + DISTANCE);
        words[0] = add(L"STATIC", L"Size in percent, 50 to 400", 0, 0);
        words[1] = add(L"STATIC", L"Distance from the right edge. A small one can cover the close button", 0, 0);
        show_button = add(L"BUTTON", L"Debug report", WS_TABSTOP, ID_REPORT);
        copy_button = add(L"BUTTON", L"Copy", WS_TABSTOP, ID_COPY);
        quit_button = add(L"BUTTON", L"Quit", WS_TABSTOP, ID_QUIT);
        report_box = add(L"EDIT", L"", ES_MULTILINE | ES_READONLY | WS_VSCROLL | WS_TABSTOP, 0);
        arrange_settings(dpi_of(MonitorFromWindow(w, MONITOR_DEFAULTTONEAREST)));
        SetTimer(w, 1, 100, NULL);
        return 0;
    case WM_SIZE: arrange_settings(dpi_of(MonitorFromWindow(w, MONITOR_DEFAULTTONEAREST))); return 0;
    case WM_DPICHANGED: {
        RECT *r = (RECT *)b;
        SetWindowPos(w, NULL, r->left, r->top, r->right - r->left, r->bottom - r->top, SWP_NOZORDER | SWP_NOACTIVATE);
        return 0;
    }
    case WM_COMMAND: {
        int id = LOWORD(a), what = id - ID_BOX;
        if (id == ID_REPORT) SetWindowTextW(report_box, make_report());
        else if (id == ID_COPY) copy_report(w);
        else if (id == ID_QUIT) DestroyWindow(w);
        else if (id == ID_START) set_start(SendMessageW(start_box, BM_GETCHECK, 0, 0) == BST_CHECKED);
        else if (what >= 0 && what < SETTINGS && !filling && (what < SCALE || HIWORD(a) == EN_CHANGE)) {
            int v = what < SCALE ? SendMessageW(boxes[what], BM_GETCHECK, 0, 0) == BST_CHECKED : (int)GetDlgItemInt(w, id, NULL, FALSE);
            if (v < lowest[what] || v > highest[what]) return 0;                /* a number that isn't typed to its end yet */
            settings[what] = v;
            save();
            place_buttons();
        }
        return 0;
    }
    case WM_TIMER: {
        static int turn;
        if (a == 2) look_again();
        else if (a == 3) { KillTimer(w, 3); SetWindowTextW(copy_button, L"Copy"); }
        else if (a == 1) {                      /* Changes are mostly told by heard(). This is for the mouse over a full-screen program, and for what nobody tells, such as the taskbar's width. */
            POINT p;
            int near_one = 0;
            static int was_near;
            GetCursorPos(&p);
            for (int i = 0; i < BUTTONS; i++) near_one |= buttons[i].w && !buttons[i].bar && PtInRect(&buttons[i].at, p);
            if (near_one != was_near || ++turn % 4 == 0) place_buttons();
            was_near = near_one;
        }
        return 0;
    }
    case WM_DISPLAYCHANGE: place_buttons(); break;
    case WM_APP: show_settings(); return 0;     /* the program was started again */
    case WM_CLOSE: ShowWindow(w, SW_HIDE); return 0;        /* the buttons stay. Quit ends them */
    case WM_CTLCOLORSTATIC: SetBkMode((HDC)a, TRANSPARENT); return (LRESULT)GetSysColorBrush(COLOR_WINDOW);
    case WM_DESTROY: PostQuitMessage(0); return 0;
    }
    if (bar_made && message == bar_made) place_buttons();
    return DefWindowProcW(w, message, a, b);
}

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE unused, LPWSTR words_given, int show) {
    (void)unused; (void)show;
    me = instance;
    DWORD known;
    int first = !asked(KEY, names[CORNER], &known);
    CreateMutexW(NULL, FALSE, L"DepthGadget.hutsabode");
    if (GetLastError() == ERROR_ALREADY_EXISTS) {               /* it runs already, so this only opens its settings */
        HWND other = FindWindowW(SETTINGS_CLASS, NULL);
        DWORD process;
        if (other) {
            GetWindowThreadProcessId(other, &process);
            AllowSetForegroundWindow(process);
            PostMessageW(other, WM_APP, 0, 0);
        }
        return 0;
    }
    load();
    if (first) { save(); set_start(1); }
    HICON icon = LoadIconW(me, MAKEINTRESOURCEW(1));
    WNDCLASSW button = {.lpfnWndProc = button_proc, .hInstance = me, .lpszClassName = BUTTON_CLASS, .hCursor = LoadCursorW(NULL, (LPCWSTR)IDC_HAND)};
    WNDCLASSW window = {.lpfnWndProc = panel_proc, .hInstance = me, .lpszClassName = SETTINGS_CLASS, .hCursor = LoadCursorW(NULL, (LPCWSTR)IDC_ARROW), .hIcon = icon,
                        .hbrBackground = GetSysColorBrush(COLOR_WINDOW)};
    RegisterClassW(&button);
    RegisterClassW(&window);
    POINT zero = {0, 0};
    int dpi = dpi_of(MonitorFromPoint(zero, MONITOR_DEFAULTTOPRIMARY));
    if (!CreateWindowExW(0, SETTINGS_CLASS, L"Depth Gadget", WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN, CW_USEDEFAULT, CW_USEDEFAULT, PX(740), PX(620), NULL, NULL, me, NULL)) return 1;
    SetWinEventHook(EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND, NULL, heard, 0, 0, WINEVENT_OUTOFCONTEXT);
    place_buttons();
    if (first || !wcsstr(words_given, L"/quiet")) show_settings();
    MSG m;
    while (GetMessageW(&m, NULL, 0, 0) > 0) {
        if (IsDialogMessageW(panel, &m)) continue;
        TranslateMessage(&m);
        DispatchMessageW(&m);
    }
    return 0;
}
