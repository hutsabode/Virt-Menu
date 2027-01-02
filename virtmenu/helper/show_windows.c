/* The window on a Windows VM's monitor that shows another picture. show.h explains the whole. */
#define COBJMACROS                                  /* the shortcut is made by Windows' own objects, called from C */
#include <winsock2.h>
#include <windows.h>
#include <windowsx.h>
#include <dwmapi.h>
#include <initguid.h>
#include <shlobj.h>
#include "drives.h"
#include "far.h"
#include "show.h"
#include "show_card.h"
#include "show_programs.h"
#include "through.h"
#include "share.h"

#define WAKE (WM_APP + 1)

static HWND front_of[SHOWS], boss;                  /* a window for each monitor that is lent, and one that nobody sees for messages */
static HCURSOR shape_of[SHOWS];
static uint32_t shape_had[SHOWS];
static BYTE held[SHOWS][512];                       /* keys that are down in the other VM: scan code, and 256 more for the extended ones */
static struct card *card_of[SHOWS];                 /* what draws the window, when it is the graphics card */
static int card_failed[SHOWS];                      /* it was tried for this window and didn't work */
static struct place at[SHOWS];                      /* where each window is */
static uint32_t cut_had[SHOWS];                     /* which PARTS its shape was made for */
static struct strip *shape_now[SHOWS];              /* what it covers, or NULL for the whole monitor */
static volatile ULONGLONG switched;                 /* when somebody at the other computer chose a window with Alt+Tab, or 0 */
static int behind[SHOWS];                           /* whether windows of this VM may be in front of it, see go_behind() */
static struct area said[SHOWS][PARTS];              /* where they are, as COVERS said it last */
static int said_count[SHOWS];                       /* how many. -1: none may be */
static int strips_now[SHOWS], own_had[SHOWS];       /* own_had: whether this VM's pointer was the one to be seen */

/* ---- which monitors there are ---- */

struct search { struct place *to; int n, most; };

/* What the monitor says about itself. Windows keeps it in the registry, under the monitor's own path: \\?\DISPLAY#GSM5B55#5&1a2b3c&0&UID4352#{...} is
 * SYSTEM\CurrentControlSet\Enum\DISPLAY\GSM5B55\5&1a2b3c&0&UID4352 there. */
void mark_monitor(struct place *t, const wchar_t *device)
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

/* Adds what drives this monitor behind the other marks: "D=", then the version of the graphics driver, its maker's first word and the pictures per second. A film that skips can come from
 * Windows' own basic driver, with which the card does nothing itself, and nobody sees that from outside. key: where Windows keeps the driver's data, as EnumDisplayDevices() gives it. */
static void mark_driver(struct place *t, const wchar_t *device, const wchar_t *key)
{
    static const wchar_t root[] = L"\\Registry\\Machine\\";
    wchar_t version[40] = L"?", maker[60] = L"?", text[120];
    DWORD size = sizeof version;
    DEVMODEW mode = {.dmSize = sizeof mode};
    size_t at = 0;
    char line[160];
    if (!_wcsnicmp(key, root, wcslen(root))) {
        key += wcslen(root);
        RegGetValueW(HKEY_LOCAL_MACHINE, key, L"DriverVersion", RRF_RT_REG_SZ, NULL, version, &size);
        size = sizeof maker;
        RegGetValueW(HKEY_LOCAL_MACHINE, key, L"ProviderName", RRF_RT_REG_SZ, NULL, maker, &size);
    }
    for (wchar_t *c = maker; *c; c++) if (*c == L' ') { *c = 0; break; }
    EnumDisplaySettingsW(device, ENUM_CURRENT_SETTINGS, &mode);
    swprintf(text, 120, L"D=%ls %ls, %lu Hz", version, maker, mode.dmDisplayFrequency);
    if (!WideCharToMultiByte(CP_UTF8, 0, text, -1, line, sizeof line, NULL, NULL)) return;
    for (size_t i = 0; i < sizeof t->name; i++) if (t->name[i]) at = i + 2;     /* behind the zero after the last mark. Without marks, behind that of the name */
    if (at + 4 >= sizeof t->name) return;           /* a very long name left no room */
    size_t n = strlen(line), most = sizeof t->name - at - 1;
    memcpy(t->name + at, line, n < most ? n : most);        /* its end may be cut off. The version comes first */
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
    mark_driver(t, i.szDevice, card.DeviceKey);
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
/* What one thread of show_together() gets. */
struct errand { void (*job)(void *); void *what; };
static DWORD WINAPI run_errand(void *p) { struct errand *e = p; e->job(e->what); return 0; }

void show_together(void (*job)(void *), void *each, size_t size, int n)
{
    struct errand e[STRIPES];
    HANDLE t[STRIPES] = {NULL};
    for (int i = 0; i < n - 1; i++) {               /* starting a thread takes far less than one strip does */
        e[i] = (struct errand){job, (char *)each + (size_t)i * size};
        t[i] = CreateThread(NULL, 0, run_errand, &e[i], 0, NULL);
        if (!t[i]) job(e[i].what);                  /* no thread to be had: then here */
    }
    if (n > 0) job((char *)each + (size_t)(n - 1) * size);
    for (int i = 0; i < n - 1; i++) if (t[i]) { WaitForSingleObject(t[i], INFINITE); CloseHandle(t[i]); }
}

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
    return programs_monitor(w);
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
    if (programs_monitor(GetForegroundWindow()) >= 0) {        /* a window among those of this VM: Windows' own keys move it, snap it and change to another one */
        static int windows_key;
        int is = k->vkCode == VK_LWIN || k->vkCode == VK_RWIN, goes = what == WM_KEYDOWN || what == WM_SYSKEYDOWN, ours = held[n][(k->scanCode & 255) + (k->flags & LLKHF_EXTENDED ? 256 : 0)];
        if (is) windows_key = goes;
        if (!ours && (is || windows_key || (k->flags & LLKHF_ALTDOWN && (k->vkCode == VK_TAB || k->vkCode == VK_ESCAPE)))) {
            if (k->flags & LLKHF_ALTDOWN) release_keys(n);     /* Alt went to the program before */
            return CallNextHookEx(NULL, code, what, p);
        }
        if (k->vkCode == VK_LMENU || k->vkCode == VK_RMENU) {  /* both sides need to know that Alt is down */
            held[n][(k->scanCode & 255) + (k->flags & LLKHF_EXTENDED ? 256 : 0)] = (BYTE)goes;
            show_input(n, IN_KEY, (int32_t)(k->scanCode & 255), goes, k->flags & LLKHF_EXTENDED ? 1 : 0);
            return CallNextHookEx(NULL, code, what, p);
        }
    }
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

/* For a still picture: what the window on one monitor shows, and where it is. The memory is another process's, so its size is checked before anything is written. */
static LRESULT copy_cover(void)
{
    LRESULT there = 0;
    MEMORY_BASIC_INFORMATION room;
    HANDLE memory = OpenFileMappingW(FILE_MAP_WRITE | FILE_MAP_READ, FALSE, SHOW_COPY_MEMORY);
    struct cover *c = memory ? MapViewOfFile(memory, FILE_MAP_WRITE | FILE_MAP_READ, 0, 0, 0) : NULL;
    if (!c || !VirtualQuery(c, &room, sizeof room) || room.RegionSize < sizeof *c) goto end;
    struct place want = {.x = c->x, .y = c->y, .w = c->w, .h = c->h};
    for (int i = 0; i < SHOWS && !there; i++) {
        const uint32_t *from = shows[i].out;        /* only this thread writes to it */
        if (!front_of[i] || !from || (!IsWindowVisible(front_of[i]) && !shows[i].windowed) || memcmp(&at[i], &want, 4 * sizeof(int32_t))) continue;
        if (shows[i].ow != want.w || shows[i].oh != want.h || (room.RegionSize - sizeof *c) / 4 / (size_t)want.w < (size_t)want.h) break;
        if (card_of[i]) {                           /* then the drawing is on the card, so it is made here once as well */
            struct box all;
            show_lock();
            show_again(&shows[i]);
            show_mix(&shows[i], &all);
            show_again(&shows[i]);                  /* the card may not have had all of it yet */
            show_unlock();
        }
        memset(c->pixels, 0, (size_t)want.w * want.h * 4);
        if (shows[i].windowed) { programs_copy(i, c->pixels, want.w, want.h, said[i], said_count[i]); there = 1; break; }
        /* A region means that the window covers only parts of the monitor. Without one it covers all of it */
        RECT all = {0, 0, want.w, want.h}, *part = &all;
        DWORD n = 1;
        RGNDATA *parts = NULL;
        HRGN region = CreateRectRgn(0, 0, 0, 0);
        int kind = GetWindowRgn(front_of[i], region);
        if (kind != ERROR) {
            DWORD size = GetRegionData(region, 0, NULL);
            parts = malloc(size ? size : 1);
            n = parts && size && GetRegionData(region, size, parts) ? parts->rdh.nCount : 0;
            part = parts ? (RECT *)parts->Buffer : NULL;
        }
        for (DWORD k = 0; k < n; k++) {
            RECT r;
            if (!IntersectRect(&r, &part[k], &all)) continue;
            for (LONG y = r.top; y < r.bottom; y++)
                for (LONG x = r.left; x < r.right; x++) {
                    int hidden = 0;                 /* a window of this VM is in front there, and the copy has it already */
                    for (int j = 0; j < said_count[i] && !hidden; j++) hidden = x >= said[i][j].x && y >= said[i][j].y && x < said[i][j].x + said[i][j].w && y < said[i][j].y + said[i][j].h;
                    if (!hidden) c->pixels[(size_t)y * want.w + x] = from[(size_t)y * want.w + x] | 0xff000000;
                }
        }
        free(parts);
        DeleteObject(region);
        there = 1;
    }
end:
    if (c) UnmapViewOfFile(c);
    if (memory) CloseHandle(memory);
    return there;
}

static void clicked(void);
static void come_front(int n);
static void work(void);

static LRESULT CALLBACK window(HWND w, UINT m, WPARAM a, LPARAM b)
{
    int n = number_of(w);
    if (w == boss && m == WM_INPUT) {
        RAWINPUT in;
        UINT size = sizeof in;
        if (GetRawInputData((HRAWINPUT)b, RID_INPUT, &in, &size, sizeof in.header) != (UINT)-1 && in.header.dwType == RIM_TYPEMOUSE &&
            in.data.mouse.usButtonFlags & (RI_MOUSE_LEFT_BUTTON_DOWN | RI_MOUSE_RIGHT_BUTTON_DOWN | RI_MOUSE_MIDDLE_BUTTON_DOWN)) clicked();
        return DefWindowProcW(w, m, a, b);          /* it frees the message's memory */
    }
    if (w == boss && (m == WAKE || m == WM_TIMER)) { work(); return 0; }
    if (w == boss && m == SHOW_THROUGH) { let_through(a == 1); return 1; }
    if (w == boss && m == SHOW_COPY) return copy_cover();
    if (n < 0) return DefWindowProcW(w, m, a, b);
    POINT o = programs_place(w);                    /* the picture is the whole monitor's, and a program's window is only a part of it */
    int x = GET_X_LPARAM(b) + o.x, y = GET_Y_LPARAM(b) + o.y;
    static const UINT down[] = {WM_LBUTTONDOWN, WM_MBUTTONDOWN, WM_RBUTTONDOWN}, up[] = {WM_LBUTTONUP, WM_MBUTTONUP, WM_RBUTTONUP};
    switch (m) {
    case WM_MOUSEMOVE: {
        TRACKMOUSEEVENT t = {sizeof t, TME_LEAVE, w, 0};
        TrackMouseEvent(&t);
        if (show_mouse(n, x, y, 0) || !shows[n].both) set_inside(n, 1);      /* Windows also says this when only the window has changed */
        return 0;
    }
    case WM_MOUSELEAVE: set_inside(n, 0); return 0;
    case WM_LBUTTONDOWN: case WM_MBUTTONDOWN: case WM_RBUTTONDOWN: case WM_LBUTTONUP: case WM_MBUTTONUP: case WM_RBUTTONUP:
        for (int i = 0; i < 3; i++)
            if (m == down[i] || m == up[i]) {
                if (m == down[i]) { switched = 0; come_front(n); if (!programs_popup(w)) SetForegroundWindow(w); SetCapture(w); }       /* a drag may leave the monitor */
                else if (!(a & (MK_LBUTTON | MK_MBUTTON | MK_RBUTTON))) ReleaseCapture();
                show_mouse(n, x, y, 1);
                show_input(n, IN_BUTTON, i + 1, m == down[i], 0);
            }
        return 0;
    case WM_XBUTTONDOWN: case WM_XBUTTONUP:
        show_input(n, IN_BUTTON, GET_XBUTTON_WPARAM(a) == XBUTTON1 ? 4 : 5, m == WM_XBUTTONDOWN, 0);
        return TRUE;
    case WM_MOUSEWHEEL: show_input(n, IN_WHEEL, GET_WHEEL_DELTA_WPARAM(a), 0, 0); return 0;
    case WM_MOUSEHWHEEL: show_input(n, IN_WHEEL, 0, GET_WHEEL_DELTA_WPARAM(a), 0); return 0;
    case WM_KILLFOCUS: release_keys(n); return 0;
    case WM_SETCURSOR: SetCursor((shows[n].inside || !shows[n].both) && shows[n].visible && shape_of[n] ? shape_of[n] : NULL); return TRUE;
    case WM_ERASEBKGND: return 1;
    case WM_CLOSE: return 0;                        /* Alt+F4 belongs to the VM that is shown */
    case WM_PAINT: {                                /* something was in front of it: draw everything again */
        PAINTSTRUCT p;
        BeginPaint(w, &p);
        show_lock();
        show_again(&shows[n]);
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
 * through the guest agent, so either way finds what the other one made. Only the system may write there. This part usually runs as the person who is
 * signed in, see launch_as_person() in main.c, and then the icon goes to the same places of that person alone. */
int show_icon(const char *address, int start)
{
    static const int places[2][2] = {{CSIDL_COMMON_DESKTOPDIRECTORY, CSIDL_DESKTOPDIRECTORY}, {CSIDL_COMMON_STARTUP, CSIDL_STARTUP}};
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
        int made = !*address || (i && !start);      /* then it only has to go */
        for (int own = 0; own < 2; own++) {         /* everybody's place first, then the person's */
            if (FAILED(SHGetFolderPathW(NULL, places[i][own], NULL, 0, folder))) continue;
            swprintf(shortcut, MAX_PATH + 40, L"%ls\\Virt Menu.lnk", folder);
            swprintf(page, MAX_PATH + 40, L"%ls\\Virt Menu.url", folder);
            DeleteFileW(shortcut);                  /* what was wanted before */
            DeleteFileW(page);
            /* An old one that can't be taken away would stand beside the new one, with an address that is no longer right */
            if (GetFileAttributesW(shortcut) != INVALID_FILE_ATTRIBUTES || GetFileAttributesW(page) != INVALID_FILE_ATTRIBUTES) { ok = 0; made = 1; continue; }
            /* Without Edge, a page address that opens in whatever browser there is */
            if (!made) made = *edge ? make_shortcut(shortcut, edge, words) : WritePrivateProfileStringW(L"InternetShortcut", L"URL", where, page);
        }
        if (!made) ok = 0;
    }
    if (SUCCEEDED(com)) CoUninitialize();
    SHChangeNotify(SHCNE_ASSOCCHANGED, SHCNF_IDLIST, NULL, NULL);      /* the desktop shows it at once */
    if (!ok) note("The Virt Menu icon could not be made (%lu).", GetLastError());
    else note(*address ? "The Virt Menu icon is on the desktop." : "The Virt Menu icon was taken away.");
    return ok;
}

/* ---- the windows ---- */

/* The mouse and the keys of the computer that this VM runs on, for what is seen around its programs. See PLAY in show.h. */
int show_play(const struct pic_input *e, int x, int y, int w, int h)
{
    struct pic_input f = *e;
    int vw = GetSystemMetrics(SM_CXVIRTUALSCREEN), vh = GetSystemMetrics(SM_CYVIRTUALSCREEN);
    if ((f.type & 0xffff) == IN_MOVE_TO) {
        if (vw < 2 || vh < 2 || f.a < 0 || f.b < 0 || f.a >= w || f.b >= h) return 0;
        f.type = IN_MOVE_FAR;                       /* the middle of the pixel, or rounding lands one short */
        f.a = (int32_t)((((LONGLONG)e->a + x - GetSystemMetrics(SM_XVIRTUALSCREEN)) * 2 + 1) * 32768 / vw);
        f.b = (int32_t)((((LONGLONG)e->b + y - GetSystemMetrics(SM_YVIRTUALSCREEN)) * 2 + 1) * 32768 / vh);
    }
    /* While somebody holds a button of this VM's own mouse, the other mouse doesn't pull its pointer away. And only a button that was pressed from there can be let go from there */
    if ((f.type & 0xffff) == IN_MOVE_FAR && GetAsyncKeyState(VK_LBUTTON) & 0x8000 && !play_holds(1) && !play_holds(3)) return 1;
    if ((f.type & 0xffff) == IN_BUTTON && !f.b && !play_holds(f.a)) {
        if (f.a != 1 || !GetSystemMetrics(SM_SWAPBUTTON) || !play_holds(3)) return 1;
        f.a = 3;                                    /* with the buttons exchanged, a drag was begun with this one, see PLAY_IT */
    }
    play_beneath(&f);
    if ((f.type & 0xffff) == IN_KEY) {              /* Alt+Tab from the other computer is over when Alt goes up, see order_windows() */
        static int alt, tabbed;                     /* only the connection's thread comes here */
        if (f.a == 0x38) {
            if (!f.b && tabbed) switched = GetTickCount64();
            alt = f.b != 0;
            tabbed = 0;
        } else if (f.b && alt && (f.a == 0x0f /* Tab */ || f.a == 0x01 /* Esc */)) tabbed = 1;
    }
    return 1;
}

void show_play_end(void) { let_go(); }

int show_cuts(void) { return 1; }
int show_names(void) { return 0; }
int show_turns_front(void) { return 1; }
int show_windowed(void) { return 1; }
static int seen_at(HWND w, RECT *r);

/* ---- which window is in front ----
 *
 * The window with the other computer's programs used to be above all others for ever, so a window of this VM that was clicked beside them stayed behind them. Now it goes right behind the window
 * that was clicked, and Windows itself keeps the order from then on: each window that is chosen later comes in front of both. A click on one of the programs brings them back in front. They are one
 * window here, so all programs on this monitor come and go together. */
static uint32_t front_had[SHOWS];                   /* the to_front that was carried out last */
static HWND chosen;                                 /* the window that Windows had in front when it was looked at last */
static HWND pressed;                                /* the window that was clicked, until order_windows() deals with it */
static int listens;                                 /* clicks are heard, see hear_clicks() */

/* Whether a person would call it a window: not the desktop, the taskbar, the Start menu or one of ours. A click on those means none of the programs. */
static int usual(HWND w)
{
    static const wchar_t *not[] = {L"Progman", L"WorkerW", L"Shell_TrayWnd", L"Shell_SecondaryTrayWnd", L"NotifyIconOverflowWindow", L"TopLevelWindowForOverflowXamlIsland",
                                   L"XamlExplorerHostIslandWindow", L"MultitaskingViewFrame", L"Windows.UI.Core.CoreWindow", L"#32768" /* a menu */, L"tooltips_class32"};
    wchar_t name[80] = L"";
    if (!w || w == GetDesktopWindow() || number_of(w) >= 0 || !IsWindowVisible(w) || IsIconic(w)) return 0;
    GetClassNameW(w, name, 80);
    for (size_t i = 0; i < sizeof not / sizeof *not; i++) if (!wcscmp(name, not[i])) return 0;
    return 1;
}

/* The place of a window as it is seen, and whether it can be seen at all. Windows 10 counts an invisible edge to a window, and keeps some windows "cloaked": there, but not shown. */
int show_seen_at(void *w, void *r) { return seen_at(w, r); }

static int seen_at(HWND w, RECT *r)
{
    DWORD cloaked = 0;
    BYTE solid = 255;
    DWORD how = 0;
    LONG_PTR style = GetWindowLongPtrW(w, GWL_EXSTYLE);
    if (!IsWindowVisible(w) || IsIconic(w) || style & WS_EX_TRANSPARENT) return 0;       /* the mouse goes through a transparent one */
    if (DwmGetWindowAttribute(w, DWMWA_CLOAKED, &cloaked, sizeof cloaked) == S_OK && cloaked) return 0;
    if (style & WS_EX_LAYERED && GetLayeredWindowAttributes(w, NULL, &solid, &how) && how & LWA_ALPHA && !solid) return 0;
    if (DwmGetWindowAttribute(w, DWMWA_EXTENDED_FRAME_BOUNDS, r, sizeof *r) != S_OK && !GetWindowRect(w, r)) return 0;
    return r->right > r->left && r->bottom > r->top;
}

static void go_behind(int n, HWND w)
{
    if (!front_of[n] || behind[n] || !shows[n].turn || !shows[n].cut) return;
    /* Behind a window that isn't always in front, ours isn't either any more. Without its owner, or Windows would move that one too */
    if (SetWindowPos(front_of[n], w, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER)) behind[n] = 1;
}

static void come_front(int n)
{
    pressed = NULL;
    if (!front_of[n] || !behind[n]) return;
    behind[n] = 0;
    SetWindowPos(front_of[n], HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER);
}

/* The monitor that shows programs and that most of this window is on, or -1. */
static int over_which(HWND w)
{
    RECT r;
    MONITORINFO m = {.cbSize = sizeof m};
    if (!seen_at(w, &r) || !GetMonitorInfoW(MonitorFromRect(&r, MONITOR_DEFAULTTONEAREST), &m)) return -1;
    for (int i = 0; i < SHOWS; i++) if (front_of[i] && at[i].x == m.rcMonitor.left && at[i].y == m.rcMonitor.top) return i;
    return -1;
}

/* A button went down somewhere. The click is heard here before the clicked window knows of it, so ours goes behind it a moment later, in order_windows(). Then it has come in front of the VM's
 * other windows, and those don't cover the programs with it. The window that is in front for Windows can be the clicked one already, although the programs cover a part of it, so nothing but the click tells. */
static ULONGLONG ordered;                           /* when order_windows() was called last */
static void clicked(void)
{
    POINT p;
    if (!GetCursorPos(&p)) return;
    HWND w = GetAncestor(WindowFromPoint(p), GA_ROOT);
    if (usual(w)) { pressed = w; ordered = GetTickCount64(); }
}

/* Raw input comes beside the usual way of the mouse. A hook would see each move before the pointer goes there, and the whole VM's mouse would wait whenever a picture is being drawn here. */
static void hear_clicks(int on)
{
    RAWINPUTDEVICE d = {1, 2, on ? RIDEV_INPUTSINK : RIDEV_REMOVE, on ? boss : NULL};      /* a mouse */
    if (!on == !listens) return;
    if (RegisterRawInputDevices(&d, 1, sizeof d)) listens = on;
    else if (on) { listens = 1; note("Clicks can't be heard (%lu), so only a window that is newly chosen comes in front.", GetLastError()); }
}

/* Says where windows of this VM are in front of the programs, when that has changed. */
static void tell_covers(int n)
{
    struct area now[PARTS];
    int k = 0, steps = 0;
    int windowed = shows[n].windowed;
    if (windowed) k = programs_covers(n, now, PARTS);
    for (HWND w = behind[n] && !windowed ? GetWindow(front_of[n], GW_HWNDPREV) : NULL; w && k < PARTS && steps < 2000; w = GetWindow(w, GW_HWNDPREV), steps++) {
        RECT r, all = {at[n].x, at[n].y, at[n].x + at[n].w, at[n].y + at[n].h}, part;
        if (number_of(w) >= 0 || !seen_at(w, &r) || !IntersectRect(&part, &r, &all)) continue;
        now[k++] = (struct area){part.left - all.left, part.top - all.top, part.right - part.left, part.bottom - part.top};
    }
    int was = said_count[n];                        /* -1: the programs are in front, and that was said */
    int is = behind[n] || windowed ? k : -1;
    if (was == is && (k == 0 || !memcmp(now, said[n], (size_t)k * sizeof *now))) return;
    memcpy(said[n], now, (size_t)k * sizeof *now);
    said_count[n] = is;
    show_covers(n, behind[n] || windowed, now, k);
}

/* Several times a second: what the other computer asked for, and windows that came in front without a click, such as with Alt+Tab. */
static void order_windows(void)
{
    int any = 0;
    HWND w = GetForegroundWindow();
    for (int i = 0; i < SHOWS; i++) {
        if (!front_of[i]) continue;
        show_lock();
        uint32_t wish = shows[i].to_front;
        int turn = shows[i].turn && shows[i].cut && !shows[i].windowed;       /* with a window for each program, Windows does it by itself */
        show_unlock();
        any |= turn;
        if (wish != front_had[i]) switched = 0;     /* the programs were chosen after it */
        if (wish != front_had[i] || !turn) {
            front_had[i] = wish;
            come_front(i);
            chosen = w;                             /* it was in front before, so it doesn't push the programs back */
        }
    }
    hear_clicks(any);
    /* With Alt+Tab, somebody can choose the window that Windows had in front already, for example when it is the only one. Nothing changes for Windows then, but the programs still hide it. So
     * after a moment, in which Windows brings the window in front, that window counts as newly chosen. */
    if (switched && GetTickCount64() - switched > 200) { switched = 0; chosen = NULL; }
    if (w != chosen) {
        chosen = w;
        HWND root = w ? GetAncestor(w, GA_ROOT) : NULL;
        int n = usual(root) ? over_which(root) : -1;
        if (n >= 0) go_behind(n, root);
    }
    if (pressed) {
        int n = usual(pressed) ? over_which(pressed) : -1;
        if (n >= 0) go_behind(n, pressed);
        pressed = NULL;
    }
    for (int i = 0; i < SHOWS; i++) if (front_of[i]) tell_covers(i);
}

int show_cards(void) { return 1; }

/* Gives the window the shape of the host's programs, or of the whole monitor. Windows sends the mouse beside it to what is seen there, as with any window. Returns 1 when everything
 * has to be drawn again, because Windows does not keep what the old shape left out. Call it locked. */
static int shape_window(int n, struct show *s, HRGN *region)
{
    static struct strip strips[STRIPS];
    int count = s->cut ? show_strips(s, strips) : 0;
    cut_had[n] = s->cut_count;
    if (!s->cut == !shape_now[n] && count == strips_now[n] && (!count || !memcmp(strips, shape_now[n], (size_t)count * sizeof *strips))) return 0;
    free(shape_now[n]);
    shape_now[n] = NULL;
    strips_now[n] = 0;
    *region = NULL;                                 /* the whole window */
    if (s->cut) {
        shape_now[n] = malloc((size_t)(count + 1) * sizeof *strips);
        if (!shape_now[n]) return 0;
        memcpy(shape_now[n], strips, (size_t)count * sizeof *strips);
        strips_now[n] = count;
        *region = CreateRectRgn(0, 0, 0, 0);        /* with nothing in it, nothing is covered */
        HRGN one = CreateRectRgn(0, 0, 0, 0);
        for (int i = 0; i < count; i++) {
            SetRectRgn(one, strips[i].x, strips[i].y, strips[i].x + strips[i].w, strips[i].y + strips[i].h);
            CombineRgn(*region, *region, one, RGN_OR);
        }
        DeleteObject(one);
    }
    return 1;
}

static void close_one(int n)
{
    HWND w = front_of[n];
    if (!w) return;
    release_keys(n);
    front_of[n] = NULL;
    behind[n] = said_count[n] = 0;
    programs_close(n);
    card_close(card_of[n]);                         /* before the window that it draws into */
    card_of[n] = NULL;
    card_failed[n] = 0;
    DestroyWindow(w);
    free(shape_now[n]);
    shape_now[n] = NULL;
    strips_now[n] = 0;
    show_lock();
    free(shows[n].out);
    shows[n].out = NULL;
    shows[n].inside = shows[n].carded = 0;
    show_unlock();
    note("Monitor %d is given back.", n + 1);
}

/* Waits until Windows has just put the desktop together for the monitor. It does that at each turn of the monitor, from whatever the windows have in them at that moment. A picture that is being
 * painted right then is seen half new and half old, in stripes and blocks. Painting begins right after it here, so there is a whole turn left for it. A film goes evenly this way, too: each picture
 * is there for whole turns. If Windows takes far longer than a turn, as with a monitor that sleeps, it isn't asked again for some seconds. */
static void in_step(void)
{
    static long long not_before;
    long long began = show_clock();
    if (began < not_before) return;
    HRESULT ok = DwmFlush();
    if (ok != S_OK || show_clock() - began > 60000) not_before = show_clock() + 5000000;
    DWM_TIMING_INFO t = {.cbSize = sizeof t};       /* when the turns are, so that hold() in show.c can keep away from their beginning */
    LARGE_INTEGER f;
    QueryPerformanceFrequency(&f);
    if (ok == S_OK && DwmGetCompositionTimingInfo(NULL, &t) == S_OK && t.qpcRefreshPeriod)
        show_turns((long long)(t.qpcVBlank / (uint64_t)f.QuadPart * 1000000 + t.qpcVBlank % (uint64_t)f.QuadPart * 1000000 / (uint64_t)f.QuadPart), (int32_t)(t.qpcRefreshPeriod * 1000000 / (uint64_t)f.QuadPart));
    else show_turns(0, 0);
}

/* Makes the windows fit what Virt Menu wants, and draws what is new. Returns after how many microseconds a picture is to be drawn that is held back, see hold() in show.c, or -1. */
static long long look_after(void)
{
    long long next = -1;
    int stepped = 0;                                /* once is enough for all monitors */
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
            HRGN shape;                             /* before it is seen, or it would cover everything for a moment */
            if (shape_window(i, s, &shape)) SetWindowRgn(front_of[i], shape, FALSE);
            show_unlock();
            SetWindowPos(front_of[i], HWND_TOPMOST, at[i].x, at[i].y, at[i].w, at[i].h, SWP_NOACTIVATE | (s->windowed || s->new_windowed ? 0 : SWP_SHOWWINDOW));
            /* From now on a click gives it the keys. Only a layered window can let the mouse through to other programs. It is as solid as any other */
            SetWindowLongPtrW(front_of[i], GWL_EXSTYLE, WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_LAYERED | (through_since ? WS_EX_TRANSPARENT : 0));
            SetLayeredWindowAttributes(front_of[i], 0, 255, LWA_ALPHA);
            if (show_hides() && !SetWindowDisplayAffinity(front_of[i], WDA_EXCLUDEFROMCAPTURE))
                note("Monitor %d: the picture there will also be in the copies of this screen (%lu).", i + 1, GetLastError());
            HDC dc = GetDC(front_of[i]);
            PatBlt(dc, 0, 0, at[i].w, at[i].h, BLACKNESS);
            ReleaseDC(front_of[i], dc);
            said_count[i] = -1;                     /* the programs begin in front, which needs no word */
            behind[i] = 0;
            front_had[i] = s->to_front;
            chosen = GetForegroundWindow();
            note("Monitor %d (%d x %d) shows another picture now, %u x %u.", i + 1, at[i].w, at[i].h, s->w, s->h);
        }
        struct box news;
        /* With a window for each program, this one is never seen, but it still stands for the monitor everywhere here */
        show_lock();
        int windowed = s->windowed, by_card = s->by_card && !windowed, blank = !s->finished && !s->windowed && s->new_windowed;
        show_unlock();
        if (!blank && !IsWindowVisible(front_of[i]) == !windowed) {
            ShowWindow(front_of[i], windowed ? SW_HIDE : SW_SHOWNOACTIVATE);
            if (!windowed) programs_close(i);
            show_lock();
            show_again(s);
            show_unlock();
        }
        if (card_of[i] ? !by_card : by_card && !card_failed[i]) {        /* the person has chosen the other way */
            char why[160] = "";
            if (card_of[i]) { card_close(card_of[i]); card_of[i] = NULL; }
            else {
                card_of[i] = card_open(front_of[i], at[i].x, at[i].y, at[i].w, at[i].h, why, sizeof why);
                card_failed[i] = !card_of[i];
            }
            note("Monitor %d: the %s draws now%s%s.", i + 1, card_of[i] ? "graphics card" : "processor", *why ? ": " : "", why);
            show_lock();
            show_again(s);
            show_unlock();
        }
        if (!by_card) card_failed[i] = 0;        /* choosing it again tries again */
        show_lock();
        /* While Windows moves a program with the mouse, everything is drawn at once. Waiting for the even time of a film's picture means to look again and again then, see work(), and Windows takes
         * those messages before the mouse. So a program with constantly new pictures, such as Kodi, came behind its own drag, and Windows' snap layouts never opened for it */
        int moving = programs_moving();
        if (windowed && !moving) { show_unlock(); programs_guess(i); show_lock(); }
        long long wait = moving ? 0 : show_wait(s, show_clock());
        int step = !moving && s->even && s->finished && !wait && !stepped;
        show_unlock();
        if (step) { in_step(); stepped = 1; }       /* without the lock, so that the next picture can arrive meanwhile */
        long long began = show_clock();
        show_lock();
        if (s->shape_count != shape_had[i]) {
            HCURSOR old = shape_of[i];
            shape_had[i] = s->shape_count;
            shape_of[i] = cursor_from(s);
            if (s->inside && s->visible) SetCursor(shape_of[i]);
            if (old) DestroyIcon(old);
        }
        HRGN shape;
        int reshape = !wait && s->cut_count != cut_had[i] && shape_window(i, s, &shape);
        if (reshape) show_again(s);
        if (wait) {
            if (next < 0 || wait < next) next = wait;
            show_unlock();
            continue;
        }
        if (windowed && s->front) { show_unlock(); programs_follow(i, &at[i]); programs_dress(); show_lock(); }
        int draw = card_of[i] ? card_take(card_of[i], s) : show_mix(s, &news), report = s->finished, own = s->inside && s->visible;
        show_unlock();
        if (s->both && own != own_had[i]) {         /* the other mouse took over, or its pointer came: Windows asks for the shape only when its own mouse moves */
            POINT p;
            own_had[i] = own;
            if (GetCursorPos(&p) && number_of(WindowFromPoint(p)) == i) SetCursor(own ? shape_of[i] : NULL);
        }
        if (reshape) SetWindowRgn(front_of[i], shape, FALSE);      /* the region is Windows' from now on. What it leaves free, Windows draws by itself */
        s->carded = card_of[i] != NULL;
        if (card_of[i]) {
            if (draw < 0 || (draw && !card_show(card_of[i]))) {        /* the driver was updated, or has crashed. The processor can always draw */
                note("Monitor %d: the graphics card can't draw any more, so the processor does.", i + 1);
                card_close(card_of[i]);
                card_of[i] = NULL;
                card_failed[i] = 1;
                show_lock();
                show_again(s);
                show_unlock();
                show_wake();
            }
        } else if (draw && windowed) {
            programs_draw(i, news);
        } else if (draw) {                          /* only this thread writes to out, so it needs no lock */
            BITMAPINFO b = {.bmiHeader = {sizeof b.bmiHeader, s->ow, -(news.yy - news.y), 1, 32, BI_RGB, 0, 0, 0, 0, 0}};
            HDC dc = GetDC(front_of[i]);
            SetDIBitsToDevice(dc, news.x, news.y, (DWORD)(news.xx - news.x), (DWORD)(news.yy - news.y), news.x, 0, 0, (UINT)(news.yy - news.y), s->out + (size_t)news.y * s->ow, &b, DIB_RGB_COLORS);
            GdiFlush();
            ReleaseDC(front_of[i], dc);
        }
        if (report) show_drawn(i, began);
    }
    SetThreadExecutionState(any ? ES_CONTINUOUS | ES_DISPLAY_REQUIRED : ES_CONTINUOUS);        /* the monitor stays on while it is lent */
    return next;
}

static HANDLE alarm_clock;                          /* for pictures that are held back */
static HHOOK keys;

/* All that is to be done when something is new, or a tenth of a second has passed. It is called through the window "boss" and not from the loop below, because Windows has a loop of its own while
 * somebody moves a window with the mouse, and that one knows only windows. */
static void work(void)
{
    MSG more;                               /* many wakes are one look */
    while (PeekMessageW(&more, boss, WAKE, WAKE, PM_REMOVE)) { }
    if (through_since && GetTickCount64() - through_since > 500) let_through(0);      /* that mouse rests, or its process ended */
    long long next = look_after();
    if (GetTickCount64() - ordered >= 40) { ordered = GetTickCount64(); order_windows(); }         /* a film wakes this up more often than windows move */
    LARGE_INTEGER when = {.QuadPart = -10 * next};      /* in tenths of a microsecond, and negative for "from now" */
    if (next > 0 && (!alarm_clock || programs_moving() /* Windows' loop doesn't wait for it */ || !SetWaitableTimer(alarm_clock, &when, 0, NULL, NULL, FALSE))) show_wake();      /* then it looks again and again, for some milliseconds */
    int any = 0;
    for (int i = 0; i < SHOWS; i++) any |= front_of[i] != NULL;
    /* The keys are watched only while a monitor is lent. */
    if (any && !keys) keys = SetWindowsHookExW(WH_KEYBOARD_LL, key, GetModuleHandleW(NULL), 0);
    if (!any && keys) { UnhookWindowsHookEx(keys); keys = NULL; }
}

int run_show(void)
{
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);     /* real pixels, however large the text is */
    HINSTANCE me = GetModuleHandleW(NULL);
    WNDCLASSW c = {.lpfnWndProc = window, .hInstance = me, .lpszClassName = L"VirtMenuShow"};
    RegisterClassW(&c);
    programs_start(window);
    boss = CreateWindowExW(0, L"VirtMenuShow", L"", 0, 0, 0, 0, 0, HWND_MESSAGE, NULL, me, NULL);
    show_start();
    if (far_linked() && !far_first() && !my_address()) far_bar_start();          /* a VM's own windows need no bar */
    if (far_linked() && (far_first() || !my_address())) drives_start();         /* who sits at a real computer has to know whose windows these are, and who uses the files */
    SetTimer(boss, 1, 100, NULL);                   /* a resolution can change without any message from Virt Menu, and so can the places of this VM's windows */
    /* A film goes before what else this VM does, or it skips whenever something is busy here. Drawing needs a few milliseconds for each picture, so nothing else is starved */
    SetPriorityClass(GetCurrentProcess(), HIGH_PRIORITY_CLASS);
    SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_HIGHEST);
    /* For pictures that are held back. Windows' usual timers are as coarse as 16 ms, a whole turn of the monitor. This one is exact, but only Windows 10 from 2018 on knows it */
    HANDLE alarm = alarm_clock = CreateWaitableTimerExW(NULL, NULL, 2 /* CREATE_WAITABLE_TIMER_HIGH_RESOLUTION */, TIMER_ALL_ACCESS);
    if (!alarm) alarm = alarm_clock = CreateWaitableTimerExW(NULL, NULL, 0, TIMER_ALL_ACCESS);
    for (MSG m;;) {
        int rings = MsgWaitForMultipleObjectsEx(alarm ? 1 : 0, &alarm, INFINITE, QS_ALLINPUT, MWMO_INPUTAVAILABLE) == WAIT_OBJECT_0 && alarm;
        if (rings) m = (MSG){.hwnd = boss, .message = WAKE};
        else if (!PeekMessageW(&m, NULL, 0, 0, PM_REMOVE)) continue;
        if (m.message == WM_QUIT) break;
        if (m.hwnd == boss && (m.message == WAKE || m.message == WM_TIMER)) {
            SendMessageW(boss, WAKE, 0, 0);
        } else {
            TranslateMessage(&m);
            DispatchMessageW(&m);
        }
    }
    return 1;
}
