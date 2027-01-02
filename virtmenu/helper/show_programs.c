/* A window of its own for each program of the other computer, on a Windows VM's monitor.
 *
 * The other way has one window that covers the monitor wherever a program is, so all programs come in front of this VM's windows together, or none does. Here Windows knows each program as a window
 * like any other: it decides what is in front, puts it into the taskbar, and can move and snap it.
 *
 * The picture still comes as one for the whole monitor, just as before, so a film takes the same way and is as fluent. Each window shows its part of it. That has one catch: where one program covers
 * another on the other computer, the picture has nothing of the lower one. So each window keeps what it had there last, and both computers keep the programs in the same order. When a program
 * comes in front here, the other computer hears of it and brings it in front, too, and then the picture has all of it.
 *
 * Both sides can move a window, and each tells the other. What this thread does to a window by itself (see "own_doing") is what the other computer asked for, and isn't sent back.
 *
 * A drag with the other computer's own mouse is that computer's, and it moves its window by itself. So that Windows offers its snap layouts for it, too, Windows gets the same drag at the same time:
 * the button is pressed here as well, on the window that stands for the program, and the mouse goes along (see PLAY_IT). When Windows has snapped it in the end, the other computer hears where. */
#include <winsock2.h>
#include <windows.h>
#include <windowsx.h>
#include <dwmapi.h>
#include <shobjidl.h>
#include <shellapi.h>
#include "show_programs.h"
#include "unseen.h"
#include "share.h"

#define SETTLES 700                                 /* ms in which the other computer does what was asked for here. Until then, what it says about this window is from before */
#define DRAG_IT (WM_APP + 2)
#define PLAY_IT (WM_APP + 3)
#define CALL_OFF (WM_APP + 4)
#define CORNER 16                                   /* a corner is at most so many pixels round */
#ifndef WDA_EXCLUDEFROMCAPTURE
#define WDA_EXCLUDEFROMCAPTURE 0x11
#endif

struct own {
    HWND w;
    struct program is;                              /* what the other computer said last */
    RECT from;                                      /* where the picture has it, only what lies on the monitor */
    RECT at;                                        /* where it is here, on the monitor. The same, but for the time in which somebody here moves it */
    int moving;                                     /* Windows moves it with the mouse now. That needs nothing from the other computer, and its contents go on changing meanwhile */
    int cut_x, cut_y;                               /* how much of it lies left of and above the monitor */
    RECT full;                                      /* as from, but also what lies beyond the monitor's edge */
    int tried;                                      /* Windows had its chance to take part in the present drag. There is one for each time that the mouse comes here with it */
    int called_off;                                 /* the mouse left this monitor or the drag was given up, so what Windows makes of its end doesn't count */
    uint32_t *pixels;                               /* what it shows, also where something covers it */
    int guesses;                                    /* how often the colour of what was never seen may still be looked for, see unseen.h */
    long long guessed;                              /* when that was done last */
    int drawn;                                      /* something new came since then */
    int pw, ph;
    uint32_t dressed;                               /* the number of the dress that it has, see struct dress. 0: none */
    HICON large, little;                            /* its own copies of the icon */
    ULONGLONG asked;                                /* when somebody here moved, minimized or restored it last, or 0 */
};
static struct own own[SHOWS][PROGRAMS];             /* the lowest one first, as the other computer has them */
static int count[SHOWS], had_any[SHOWS];
static void to_front(HWND w);
static uint32_t count_had[SHOWS], front_had[SHOWS], focus_had[SHOWS];
static struct place where[SHOWS];                   /* the monitors */
static ULONGLONG raised[SHOWS];                     /* when somebody brought one in front here last */
static int own_doing;
static HWND playing;                                /* the window that Windows moves with a button that was pressed by PLAY_IT, or NULL */
static ULONGLONG played;                            /* when that was over the last time */
static WNDPROC common;

/* What DRESS said about a window. The thread that listens to the other computer writes it, and the window can come before it or after. Use it locked. */
#define DRESSES 128                                 /* far more than there are windows, because closed ones stay in it until others need the room */
static struct dress { uint32_t id, number; wchar_t app[SHOW_APP]; HICON large, little; } dresses[DRESSES];
static uint32_t dress_count, dress_had;

/* Windows takes an icon as two pictures: the colours with their alpha, and a mask for old programs, which stays empty. */
static HICON icon_from(const uint8_t *pictures, int n, int wanted)
{
    const uint8_t *best = NULL;
    int size = 0;
    for (int i = 0; i < n; i++) {                   /* the smallest one that is large enough, or else the largest */
        uint32_t is;
        memcpy(&is, pictures, 4);
        if (!best || (size < wanted ? (int)is > size : (int)is >= wanted && (int)is < size)) { best = pictures + 4; size = (int)is; }
        pictures += 4 + (size_t)is * is * 4;
    }
    if (!best) return NULL;
    BITMAPINFO b = {.bmiHeader = {sizeof b.bmiHeader, size, -size, 1, 32, BI_RGB, 0, 0, 0, 0, 0}};
    void *to = NULL;
    HBITMAP colours = CreateDIBSection(NULL, &b, DIB_RGB_COLORS, &to, NULL, 0), mask = CreateBitmap(size, size, 1, 1, NULL);
    HICON out = NULL;
    if (colours && mask) {
        memcpy(to, best, (size_t)size * (size_t)size * 4);
        out = CreateIconIndirect(&(ICONINFO){TRUE, 0, 0, mask, colours});
    }
    if (colours) DeleteObject(colours);
    if (mask) DeleteObject(mask);
    return out;
}

int show_dress(uint32_t id, const char *app, const uint8_t *pictures, int n)
{
    HICON large = icon_from(pictures, n, GetSystemMetrics(SM_CXICON)), little = icon_from(pictures, n, GetSystemMetrics(SM_CXSMICON));
    show_lock();
    struct dress *d = &dresses[0];                  /* the one that this window had, or a free one, or the oldest */
    for (int i = 0; i < DRESSES; i++) {
        if (dresses[i].number && dresses[i].id == id) { d = &dresses[i]; break; }
        if (dresses[i].number < d->number) d = &dresses[i];
    }
    if (d->large) DestroyIcon(d->large);
    if (d->little) DestroyIcon(d->little);
    *d = (struct dress){.id = id, .number = ++dress_count, .large = large, .little = little};
    MultiByteToWideChar(CP_UTF8, 0, app, -1, d->app, SHOW_APP);
    show_unlock();
    return 1;
}

void show_undress(void)
{
    show_lock();
    for (int i = 0; i < DRESSES; i++) {
        if (dresses[i].large) DestroyIcon(dresses[i].large);
        if (dresses[i].little) DestroyIcon(dresses[i].little);
        dresses[i] = (struct dress){0};
    }
    show_unlock();
}

/* The name by which the taskbar groups a window. Windows also wants it taken away before the window goes. app: NULL for that.
 * The button can't be pinned: that would pin this helper, and starting it from there does nothing that anybody wants. This has to be said before the name. */
static void group(HWND w, const wchar_t *app)
{
    static const GUID store_id = {0x886d8eeb, 0x8cf2, 0x4446, {0x8d, 0x02, 0xcd, 0xba, 0x1d, 0xbd, 0xcf, 0x99}};       /* IPropertyStore */
    static const PROPERTYKEY name = {{0x9f4c2855, 0x9f79, 0x4b39, {0xa8, 0xd0, 0xe1, 0xd4, 0x2d, 0xe1, 0xd5, 0xf3}}, 5}, no_pin = {{0x9f4c2855, 0x9f79, 0x4b39, {0xa8, 0xd0, 0xe1, 0xd4, 0x2d, 0xe1, 0xd5, 0xf3}}, 9};
    IPropertyStore *s = NULL;
    HRESULT r = SHGetPropertyStoreForWindow(w, &store_id, (void **)&s);
    if (FAILED(r) || !s) { note("The taskbar's name for a window: error %08lx.", (unsigned long)r); return; }
    PROPVARIANT v = {0};                            /* empty: take it away */
    if (app) { v.vt = VT_BOOL; v.boolVal = VARIANT_TRUE; }
    s->lpVtbl->SetValue(s, &no_pin, &v);
    if (app) { v = (PROPVARIANT){0}; v.vt = VT_LPWSTR; v.pwszVal = (wchar_t *)app; }        /* it is copied */
    r = s->lpVtbl->SetValue(s, &name, &v);
    if (SUCCEEDED(r)) r = s->lpVtbl->Commit(s);
    if (FAILED(r)) note("The taskbar's name for a window: error %08lx.", (unsigned long)r);
    else if (app) note("The taskbar groups a window as %ls.", app);
    s->lpVtbl->Release(s);
}

/* Gives one window what is known about its program. Its own copies of the icons, because the list can lose them at any moment. */
static void dress(struct own *o)
{
    wchar_t app[SHOW_APP];
    HICON large = NULL, little = NULL, old_large = o->large, old_little = o->little;
    uint32_t number = 0;
    if (!o->w || !(o->is.flags & PROGRAM_USUAL)) return;
    show_lock();
    for (int i = 0; i < DRESSES; i++)
        if (dresses[i].number && dresses[i].id == o->is.id && dresses[i].number != o->dressed) {
            number = dresses[i].number;
            memcpy(app, dresses[i].app, sizeof app);
            if (dresses[i].large) large = CopyIcon(dresses[i].large);
            if (dresses[i].little) little = CopyIcon(dresses[i].little);
        }
    show_unlock();
    if (!number) return;
    o->dressed = number;
    o->large = large;
    o->little = little;
    group(o->w, app);
    SendMessageW(o->w, WM_SETICON, ICON_BIG, (LPARAM)large);
    SendMessageW(o->w, WM_SETICON, ICON_SMALL, (LPARAM)little);
    if (old_large) DestroyIcon(old_large);
    if (old_little) DestroyIcon(old_little);
}

void programs_dress(void)
{
    show_lock();
    uint32_t now = dress_count;
    show_unlock();
    if (now == dress_had) return;
    dress_had = now;
    for (int m = 0; m < SHOWS; m++) for (int i = 0; i < count[m]; i++) dress(&own[m][i]);
}

static struct own *find(HWND w, int *n)
{
    for (int m = 0; m < SHOWS; m++)
        for (int i = 0; i < count[m]; i++)
            if (own[m][i].w == w) { if (n) *n = m; return &own[m][i]; }
    return NULL;
}

int programs_monitor(HWND w) { int n = -1; return w && find(w, &n) ? n : -1; }
int programs_popup(HWND w) { struct own *o = w ? find(w, NULL) : NULL; return o && !(o->is.flags & PROGRAM_USUAL); }

POINT programs_place(HWND w)
{
    struct own *o = find(w, NULL);
    return (POINT){o ? o->from.left : 0, o ? o->from.top : 0};
}

int programs_moving(void)
{
    for (int m = 0; m < SHOWS; m++) for (int i = 0; i < count[m]; i++) if (own[m][i].moving) return 1;
    return 0;
}

static int button(void) { return GetSystemMetrics(SM_SWAPBUTTON) ? 3 : 1; }      /* with the buttons exchanged, Windows drags with the right one */

/* Presses the button for PLAY_IT, or lets go of it, if it is still down. */
static void press(int down) { if (down || play_holds(button())) play_beneath(&(struct pic_input){IN_BUTTON, button(), down, 0}); }

/* Whether Windows gave it a place and a size by itself: a part of a snap layout, or a half of the monitor. Only Windows 10 from 2019 on can say it. */
static int snapped(HWND w)
{
    static BOOL (WINAPI *arranged)(HWND);
    static int looked;
    if (!looked) {
        FARPROC there = GetProcAddress(GetModuleHandleW(L"user32.dll"), "IsWindowArranged");
        memcpy(&arranged, &there, sizeof arranged);
        looked = 1;
    }
    return IsZoomed(w) || (arranged && arranged(w));
}

static int soon(ULONGLONG since) { return since && GetTickCount64() - since < SETTLES; }

/* Somebody here moved it or changed its size. The other computer's real window shall do the same. */
static void tell_place(int n, struct own *o, const RECT *r)
{
    struct area a = {r->left - where[n].x - o->cut_x, r->top - where[n].y - o->cut_y, r->right - r->left, r->bottom - r->top};
    /* What lies beyond the monitor's edge can't be seen here, but still belongs to the window. Another size, as after snapping, is meant for all of it */
    int same = a.w == o->at.right - o->at.left && a.h == o->at.bottom - o->at.top;
    show_asked(n, o->is.id, same ? ASKED_MOVE : ASKED_PLACE, &a);
    o->cut_x = same ? o->cut_x : 0;
    o->cut_y = same ? o->cut_y : 0;
    o->at = (RECT){r->left - where[n].x, r->top - where[n].y, r->right - where[n].x, r->bottom - where[n].y};
    o->asked = GetTickCount64();
}

static void paint(struct own *o, HDC dc, RECT r)    /* r: in the window */
{
    if (!o->pixels || r.right <= r.left || r.bottom <= r.top) return;
    BITMAPINFO b = {.bmiHeader = {sizeof b.bmiHeader, o->pw, -(r.bottom - r.top), 1, 32, BI_RGB, 0, 0, 0, 0, 0}};
    SetDIBitsToDevice(dc, r.left, r.top, (DWORD)(r.right - r.left), (DWORD)(r.bottom - r.top), r.left, 0, 0, (UINT)(r.bottom - r.top), o->pixels + (size_t)r.top * (size_t)o->pw, &b, DIB_RGB_COLORS);
}

static LRESULT CALLBACK window(HWND w, UINT m, WPARAM a, LPARAM b)
{
    int n = -1;
    struct own *o = find(w, &n);
    switch (m) {                                    /* these come while it is being made, too */
    case WM_NCCALCSIZE: if (a) return 0; break;     /* no frame of Windows' own: the program brings its title bar. But Windows knows it as a window that could have one, and so it snaps it */
    case WM_NCHITTEST: return w == playing ? HTCAPTION : HTCLIENT;             /* its edges and its title bar are the other computer's as well. But see PLAY_IT */
    case WM_NCACTIVATE: return DefWindowProcW(w, m, a, -1);        /* -1: draw no title bar */
    case WM_ERASEBKGND: return 1;
    case WM_GETMINMAXINFO: {
        LRESULT r = DefWindowProcW(w, m, a, b);
        ((MINMAXINFO *)b)->ptMinTrackSize = (POINT){1, 1};         /* the other computer knows how small it can be */
        return r;
    }
    }
    if (!o) return DefWindowProcW(w, m, a, b);
    /* The mouse is the other computer's while it takes part in a drag, and that computer knows where it is. Right after the end, the window is where Windows has put it and the picture isn't yet. What
     * the mouse seems to do in the window then would be sent for a wrong place, and pull the pointer there away from the person's hand */
    if (m >= WM_MOUSEFIRST && m <= WM_MOUSELAST && (playing || soon(played))) return 0;
    switch (m) {
    case WM_PAINT: {
        PAINTSTRUCT p;
        HDC dc = BeginPaint(w, &p);
        RECT all = {0, 0, o->pw, o->ph}, r;
        if (IntersectRect(&r, &all, &p.rcPaint)) paint(o, dc, r);
        EndPaint(w, &p);
        return 0;
    }
    case WM_MOUSEACTIVATE: if (!(o->is.flags & PROGRAM_USUAL)) return MA_NOACTIVATE; break;
    case WM_ACTIVATE:
        if (LOWORD(a) != WA_INACTIVE && !HIWORD(a) && !own_doing && w != playing) {
            raised[n] = GetTickCount64();
            show_asked(n, o->is.id, ASKED_FRONT, NULL);
        }
        break;
    case WM_CLOSE: show_asked(n, o->is.id, ASKED_CLOSE, NULL); return 0;       /* the program decides, perhaps after a question */
    case WM_SYSCOMMAND:
        if ((a & 0xfff0) == SC_MAXIMIZE) { show_asked(n, o->is.id, ASKED_LARGE, NULL); return 0; }      /* it comes back with that size */
        break;
    /* The program's own title bar was pressed, and the other computer says that a move begins. From here on it is Windows' move, with everything that Windows offers for it, such as its snap layouts.
     * The other computer hears that the button is up, and afterwards where the window has come to. */
    case DRAG_IT: {
        POINT p;
        if (GetCapture() != w || !(GetAsyncKeyState(GetSystemMetrics(SM_SWAPBUTTON) ? VK_RBUTTON : VK_LBUTTON) & 0x8000) || !GetCursorPos(&p)) return 0;
        show_input(n, IN_BUTTON, 1, 0, 0);
        ReleaseCapture();
        SendMessageW(w, WM_NCLBUTTONDOWN, HTCAPTION, MAKELPARAM(p.x, p.y));
        return 0;
    }
    /* The other computer's own mouse drags the program on this monitor. The mouse is played here all along, so Windows' pointer is at the same place already. Here the button goes down on the window as
     * if all of it were a title bar, and Windows begins to move it. The end comes as a played button, too. */
    case PLAY_IT: {
        POINT p;
        if (o->tried || playing || o->moving || GetCapture() || GetAsyncKeyState(VK_LBUTTON) & 0x8000 || GetAsyncKeyState(VK_RBUTTON) & 0x8000 || !GetCursorPos(&p)) return 0;      /* this VM's own mouse is at it */
        o->tried = 1;
        /* As large as the program is, also beyond the edge. Windows keeps the size for as long as it moves it, and just after it came from another monitor only a strip of it is here */
        own_doing++;
        SetWindowPos(w, NULL, where[n].x + o->full.left, where[n].y + o->full.top, o->full.right - o->full.left, o->full.bottom - o->full.top, SWP_NOACTIVATE | SWP_NOZORDER | SWP_NOOWNERZORDER);
        o->at = o->full;
        o->cut_x = o->cut_y = 0;
        if (WindowFromPoint(p) != w) to_front(w);
        own_doing--;
        if (WindowFromPoint(p) != w) return 0;      /* something that is always in front, such as the taskbar. The button may not go down on that */
        o->called_off = 0;
        playing = w;
        press(1);
        return 0;
    }
    case CALL_OFF:
        if (w != playing) return 0;
        o->called_off = 1;
        if (o->moving) SendMessageW(w, WM_CANCELMODE, 0, 0);        /* Windows gives a move up when the window loses the mouse */
        if (GetCapture() == w) ReleaseCapture();
        press(0);
        o = find(w, NULL);
        if (o && !o->moving) { playing = NULL; played = GetTickCount64(); }        /* it never began, or is over already. Else WM_EXITSIZEMOVE comes */
        return 0;
    case WM_ENTERSIZEMOVE: o->moving = 1; return 0;
    case WM_EXITSIZEMOVE: {
        RECT r, is;
        int here = w == playing, large = IsZoomed(w);
        o->moving = 0;
        if (here) { playing = NULL; played = GetTickCount64(); press(0); }
        if (!GetWindowRect(w, &r)) return 0;
        if (large) {                                /* Windows makes a window that fills the monitor a little larger than that, so that its frame can't be seen. This one has none */
            MONITORINFO m = {.cbSize = sizeof m};
            if (GetMonitorInfoW(MonitorFromWindow(w, MONITOR_DEFAULTTONEAREST), &m) && IntersectRect(&is, &r, &m.rcWork)) r = is;
        }
        /* The other computer has moved its window along, so it is right there already. Its place is needed only when Windows made something else of it */
        if (here && (o->called_off || (!snapped(w) && r.right - r.left == o->at.right - o->at.left && r.bottom - r.top == o->at.bottom - o->at.top))) {
            o->at = (RECT){r.left - where[n].x, r.top - where[n].y, r.right - where[n].x, r.bottom - where[n].y};
            o->asked = GetTickCount64() - (o->called_off ? SETTLES : 0);        /* given up: the other computer's place counts at once */
        } else tell_place(n, o, &r);                /* also the old place, when the move was called off: the other computer may have moved its window a little before */
        return 0;
    }
    case WM_WINDOWPOSCHANGED: {
        const WINDOWPOS *p = (void *)b;
        int small = IsIconic(w) != 0;
        if (own_doing || o->moving) return 0;
        if (small != !!(o->is.flags & PROGRAM_SMALL)) {
            o->is.flags ^= PROGRAM_SMALL;
            o->asked = GetTickCount64();
            show_asked(n, o->is.id, small ? ASKED_SMALL : ASKED_BACK, NULL);
        } else if (!small && (p->flags & (SWP_NOMOVE | SWP_NOSIZE)) != (SWP_NOMOVE | SWP_NOSIZE)) {
            RECT r = {p->x, p->y, p->x + p->cx, p->y + p->cy}, now = o->at;
            OffsetRect(&now, where[n].x, where[n].y);
            if (!EqualRect(&r, &now)) tell_place(n, o, &r);
        }
        return 0;
    }
    }
    return common(w, m, a, b);
}

void programs_start(WNDPROC mouse_and_keys)
{
    HINSTANCE me = GetModuleHandleW(NULL);
    WNDCLASSW c = {.lpfnWndProc = window, .hInstance = me, .lpszClassName = L"VirtMenuProgram", .hIcon = LoadIconW(me, MAKEINTRESOURCEW(1))};
    common = mouse_and_keys;
    CoInitializeEx(NULL, COINIT_APARTMENTTHREADED);     /* for group() */
    RegisterClassW(&c);
}

static void drop(int n, struct own *o)
{
    HWND w = o->w;
    if (w && GetCapture() == w) show_let_go(n);     /* only for the window that was pressed: a hint that closes during a drag elsewhere must not end the drag */
    o->w = NULL;                                    /* its last messages belong to nobody */
    if (w && w == playing) { playing = NULL; played = GetTickCount64(); press(0); }        /* the drag went on to another monitor */
    if (w && o->dressed) group(w, NULL);
    if (w) DestroyWindow(w);
    if (o->large) DestroyIcon(o->large);
    if (o->little) DestroyIcon(o->little);
    o->large = o->little = NULL;
    o->dressed = 0;
    free(o->pixels);
    o->pixels = NULL;
}

void programs_close(int n)
{
    if (!had_any[n]) return;
    own_doing++;
    for (int i = 0; i < count[n]; i++) drop(n, &own[n][i]);
    own_doing--;
    count[n] = had_any[n] = 0;
    count_had[n] = 0;
    focus_had[n] = 0;
}

/* Gives it memory for a window of this size. What it showed stays, seen from the upper left corner, until something new comes. */
static int fit(struct own *o, int w, int h)
{
    if (o->pixels && w == o->pw && h == o->ph) return 0;
    uint32_t *more = calloc((size_t)w * (size_t)h, 4);
    if (!more) return 0;
    for (int y = 0; o->pixels && y < h && y < o->ph; y++) memcpy(more + (size_t)y * (size_t)w, o->pixels + (size_t)y * (size_t)o->pw, (size_t)(w < o->pw ? w : o->pw) * 4);
    free(o->pixels);
    o->pixels = more;
    o->guesses = GUESSES;
    o->guessed = 0;
    o->pw = w;
    o->ph = h;
    return 1;
}

static void to_front(HWND w)                        /* Windows lets only the program that has the keys put a window in front of others. Being always in front for a moment does it as well */
{
    SetWindowPos(w, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER);
    SetWindowPos(w, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER);
}

/* Whether Windows has ours in the same order. Its own windows may be between them. */
static int in_order(int n)
{
    int i = count[n] - 1, steps = 0;
    for (HWND w = GetTopWindow(NULL); w && i >= 0 && steps < 5000; w = GetWindow(w, GW_HWNDNEXT), steps++) {
        while (i >= 0 && own[n][i].is.flags & PROGRAM_SMALL) i--;
        if (i >= 0 && own[n][i].w == w) { i--; continue; }
        for (int k = 0; k < i; k++) if (own[n][k].w == w && !(own[n][k].is.flags & PROGRAM_SMALL)) return 0;
    }
    return 1;
}

static int is_below(HWND low, HWND high)
{
    int steps = 0;
    for (HWND w = GetWindow(high, GW_HWNDNEXT); w && steps < 5000; w = GetWindow(w, GW_HWNDNEXT), steps++) if (w == low) return 1;
    return 0;
}

static void order(int n, uint32_t focus, int called)
{
    int top = -1, fresh = 0;
    for (int i = 0; i < count[n]; i++) if (!(own[n][i].is.flags & PROGRAM_SMALL)) { top = i; fresh = own[n][i].asked == 1; }
    if (top < 0) return;
    if (fresh || ((called || focus != focus_had[n]) && focus && !soon(raised[n]))) to_front(own[n][top].w);      /* a new menu, or a program that was chosen on the other computer */
    /* Only what stands too high goes down. One that is below the next higher program already stays there, however many of Windows' own windows are between the two. All of them went right behind each
     * other once, and then the choice of one program brought the others in front of Windows' windows with it */
    if (!in_order(n) && !soon(raised[n]))
        for (int i = top - 1, above = top; i >= 0; i--)
            if (!(own[n][i].is.flags & PROGRAM_SMALL)) {
                if (!is_below(own[n][i].w, own[n][above].w)) SetWindowPos(own[n][i].w, own[n][above].w, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER);
                above = i;
            }
}

void programs_follow(int n, const struct place *at)
{
    static struct program now[PROGRAMS];
    static struct own next[PROGRAMS];
    struct show *s = &shows[n];
    int k = 0;
    uint32_t focus = 0;
    show_lock();
    uint32_t number = s->program_count, called = s->program_front;
    int all = s->programs, left = s->left, top = s->top, vw = s->vw, vh = s->vh, w = (int)s->w, h = (int)s->h;
    if (had_any[n] && number == count_had[n] && !memcmp(&where[n], at, 4 * sizeof(int32_t))) {
        show_unlock();
        /* While somebody here has moved a window or brought it in front, the other computer isn't listened to. If it had other ideas, such as a smallest size, they count now */
        int waits = 0;
        for (int i = 0; i < count[n]; i++) if (own[n][i].asked > 1 && !soon(own[n][i].asked)) waits = 1;
        if (raised[n] && !soon(raised[n])) waits = 1;
        if (!waits) return;
        show_lock();
    }
    memcpy(now, s->program, sizeof now);
    show_unlock();
    if (vw < 1 || vh < 1 || !w || !h) return;
    own_doing++;
    memset(next, 0, sizeof next);
    for (int i = 0; i < all; i++) {
        struct program *p = &now[i];
        struct own o = {0};
        for (int j = 0; j < count[n]; j++) if (own[n][j].w && own[n][j].is.id == p->id) { o = own[n][j]; own[n][j].w = NULL; own[n][j].pixels = NULL; break; }
        RECT full = {left + (int)((long long)p->x * vw / w), top + (int)((long long)p->y * vh / h), left + (int)((long long)(p->x + p->w) * vw / w), top + (int)((long long)(p->y + p->h) * vh / h)};
        RECT screen = {left, top, left + vw, top + vh}, r;
        int small = p->flags & PROGRAM_SMALL;
        if (!IntersectRect(&r, &full, &screen)) {
            if (!small) { if (o.w) drop(n, &o); continue; }
            r = (RECT){left, top, left + 1, top + 1};               /* it only has to be in the taskbar */
        }
        int is_new = !o.w, waits = soon(o.asked) || o.moving, drags = !is_new && p->flags & PROGRAM_DRAG && !(o.is.flags & PROGRAM_DRAG), title = is_new || strcmp(o.is.title, p->title);
        if (is_new) {
            int usual = p->flags & PROGRAM_USUAL;
            wchar_t name[sizeof p->title];
            MultiByteToWideChar(CP_UTF8, 0, p->title, -1, name, sizeof p->title);
            o.w = CreateWindowExW(usual ? WS_EX_APPWINDOW : WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, L"VirtMenuProgram", name, usual ? WS_OVERLAPPEDWINDOW : WS_POPUP,
                                  at->x + r.left, at->y + r.top, r.right - r.left, r.bottom - r.top, NULL, NULL, GetModuleHandleW(NULL), NULL);
            if (!o.w) continue;
            if (show_hides()) SetWindowDisplayAffinity(o.w, WDA_EXCLUDEFROMCAPTURE);
            DWORD corners = p->flags & PROGRAM_ROUND ? 2 /* DWMWCP_ROUND */ : 1 /* DWMWCP_DONOTROUND */;
            DwmSetWindowAttribute(o.w, 33 /* DWMWA_WINDOW_CORNER_PREFERENCE */, &corners, sizeof corners);      /* Windows 11. An older one leaves them square */
            o.asked = 1;                                            /* new, see order() */
            o.is = *p;
            dress(&o);                                              /* before it is seen, or its button would jump from one group to another */
        } else if (title) {
            wchar_t name[sizeof p->title];
            MultiByteToWideChar(CP_UTF8, 0, p->title, -1, name, sizeof p->title);
            SetWindowTextW(o.w, name);
        }
        if (!is_new && !waits) o.asked = 0;
        o.full = small ? r : full;
        if (!(p->flags & PROGRAM_HERE)) o.tried = 0;
        /* It counts from here on, and not when the message comes. The button was let go already when it isn't down: then Windows finishes the move by itself in a moment */
        int joins = p->flags & PROGRAM_HERE && !small && !o.tried, leaves = o.w && o.w == playing && !(p->flags & PROGRAM_HERE) && play_holds(button());
        if (is_new || !waits) {
            RECT old = o.at;
            o.is = *p;
            if (!small) {
                o.at = o.from = r;
                o.cut_x = r.left - full.left;
                o.cut_y = r.top - full.top;
                fit(&o, r.right - r.left, r.bottom - r.top);
                if (!is_new && IsIconic(o.w)) ShowWindow(o.w, SW_SHOWNOACTIVATE);
            }
            next[k] = o;
            /* From here on it can be found by its messages */
            if (!small && (is_new || !EqualRect(&old, &r) || memcmp(&where[n], at, 4 * sizeof(int32_t))))
                SetWindowPos(o.w, NULL, at->x + r.left, at->y + r.top, r.right - r.left, r.bottom - r.top, SWP_NOACTIVATE | SWP_NOZORDER | SWP_NOOWNERZORDER | (is_new ? SWP_FRAMECHANGED : 0));
            if (small && !IsIconic(o.w)) ShowWindow(o.w, SW_SHOWMINNOACTIVE);
        } else {
            uint32_t flags = o.is.flags;
            o.is = *p;
            o.is.flags = (p->flags & ~(uint32_t)PROGRAM_SMALL) | (flags & PROGRAM_SMALL);
            /* The picture has it there already. While Windows moves it along, all of it stays in memory, or it would shift in its window as soon as a part of it is beyond the edge */
            if (!small) o.from = o.w == playing ? full : r;
            fit(&o, o.from.right - o.from.left, o.from.bottom - o.from.top);
            next[k] = o;
        }
        if (drags) PostMessageW(o.w, DRAG_IT, 0, 0);
        if (joins) PostMessageW(o.w, PLAY_IT, 0, 0);
        if (leaves) PostMessageW(o.w, CALL_OFF, 0, 0);
        if (p->flags & PROGRAM_FOCUS) focus = p->id;
        k++;
    }
    for (int j = 0; j < count[n]; j++) if (own[n][j].w) drop(n, &own[n][j]);      /* closed, or on another monitor now */
    memcpy(own[n], next, sizeof next);
    count[n] = k;
    had_any[n] = 1;
    where[n] = *at;
    programs_draw(n, (struct box){0, 0, at->w, at->h});             /* before a new one is seen */
    for (int i = 0; i < k; i++)
        if (own[n][i].asked == 1 && !(own[n][i].is.flags & PROGRAM_SMALL)) {
            ShowWindow(own[n][i].w, SW_SHOWNOACTIVATE);
            HDC dc = GetDC(own[n][i].w);
            paint(&own[n][i], dc, (RECT){0, 0, own[n][i].pw, own[n][i].ph});
            ReleaseDC(own[n][i].w, dc);
        }
    if (soon(raised[n])) {                          /* it is looked at once more when that is over */
        for (int i = 0; i < k; i++) if (own[n][i].asked == 1) to_front(own[n][i].w);      /* but a menu that was just opened is in front at once */
    } else {
        order(n, focus, called != front_had[n]);
        raised[n] = 0;
        focus_had[n] = focus;
        front_had[n] = called;
    }
    for (int i = 0; i < k; i++) if (own[n][i].asked == 1) own[n][i].asked = 0;
    count_had[n] = number;
    own_doing--;
}

/* Takes b away from the rectangles in all, of which there are n. Returns how many there are then. With too many pieces, some are left out: they come with the next picture that has them. */
static int without(RECT *all, int n, int most, RECT b)
{
    int k = 0;
    RECT out[PARTS];
    for (int i = 0; i < n; i++) {
        RECT a = all[i], c;
        if (!IntersectRect(&c, &a, &b)) { if (k < PARTS) out[k++] = a; continue; }
        RECT four[4] = {{a.left, a.top, a.right, c.top}, {a.left, c.bottom, a.right, a.bottom}, {a.left, c.top, c.left, c.bottom}, {c.right, c.top, a.right, c.bottom}};
        for (int j = 0; j < 4; j++) if (four[j].right > four[j].left && four[j].bottom > four[j].top && k < PARTS) out[k++] = four[j];
    }
    if (k > most) k = most;
    memcpy(all, out, (size_t)k * sizeof *out);
    return k;
}

/* Beside a round corner the picture is black, because the other computer keeps what is beneath the programs black. Windows makes corners round in its own way, so what is black there gets the colour
 * that comes next in its row. */
static void fill_corners(struct own *o)
{
    int high = o->ph / 2 < CORNER ? o->ph / 2 : CORNER, wide = o->pw / 2 < CORNER ? o->pw / 2 : CORNER;
    for (int k = 0; k < 2 * high; k++) {
        int y = k < high ? k : o->ph - 1 - (k - high), in = k < high ? k : k - high, most = 0;
        uint32_t *row = o->pixels + (size_t)y * (size_t)o->pw;
        while (most < wide && (CORNER - most) * (CORNER - most) + (CORNER - in) * (CORNER - in) > CORNER * CORNER) most++;      /* no more than a circle leaves out */
        int l = 0, r = 0;
        while (l <= most && l < o->pw && !(row[l] & 0xffffff)) l++;
        while (r <= most && r < o->pw && !(row[o->pw - 1 - r] & 0xffffff)) r++;
        if (l <= most) for (int x = 0; x < l; x++) row[x] = row[l];
        if (r <= most) for (int x = 0; x < r; x++) row[o->pw - 1 - x] = row[o->pw - 1 - r];
    }
}

void programs_draw(int n, struct box news)
{
    const struct show *s = &shows[n];
    if (!s->out) return;
    for (int i = 0; i < count[n]; i++) {
        struct own *o = &own[n][i];
        RECT all[PARTS] = {{news.x, news.y, news.xx, news.yy}}, is = {o->from.left, o->from.top, o->from.left + o->pw, o->from.top + o->ph}, screen = {0, 0, s->ow, s->oh};
        if (o->is.flags & PROGRAM_SMALL || !o->pixels || !IntersectRect(&all[0], &all[0], &is) || !IntersectRect(&all[0], &all[0], &screen)) continue;
        int k = 1, corners = 0;
        for (int j = i + 1; j < count[n] && k; j++) if (!(own[n][j].is.flags & PROGRAM_SMALL)) k = without(all, k, PARTS, own[n][j].from);
        for (int j = 0; j < k; j++) {
            OffsetRect(&all[j], -is.left, -is.top);
            for (int y = all[j].top; y < all[j].bottom; y++)
                see(o->pixels + (size_t)y * (size_t)o->pw + all[j].left, s->out + (size_t)(y + is.top) * (size_t)s->ow + all[j].left + is.left, (size_t)(all[j].right - all[j].left));
            corners |= (all[j].left < CORNER || all[j].right > o->pw - CORNER) && (all[j].top < CORNER || all[j].bottom > o->ph - CORNER);
        }
        if (!k) continue;
        if (corners && o->is.flags & PROGRAM_ROUND) fill_corners(o);
        HDC dc = GetDC(o->w);
        for (int j = 0; j < k; j++) paint(o, dc, all[j]);
        o->drawn = 1;
        ReleaseDC(o->w, dc);
    }
    GdiFlush();
}

void programs_guess(int n)
{
    for (int i = 0; i < count[n]; i++) {
        struct own *o = &own[n][i];
        long long now = (long long)GetTickCount64();
        if (!o->drawn || !o->guesses || !o->pixels || now - o->guessed < GUESS_EVERY) continue;
        o->guessed = now;
        o->guesses--;
        o->drawn = 0;
        if (!fill_unseen(o->pixels, (size_t)o->pw * (size_t)o->ph)) { o->guesses = 0; continue; }      /* all of it is real */
        HDC dc = GetDC(o->w);                       /* Windows takes the previews from what is painted */
        paint(o, dc, (RECT){0, 0, o->pw, o->ph});
        ReleaseDC(o->w, dc);
    }
}

int programs_covers(int n, struct area *to, int most)
{
    RECT ours[PROGRAMS], screen = {where[n].x, where[n].y, where[n].x + where[n].w, where[n].y + where[n].h};
    int seen = 0, usual = 0, k = 0, steps = 0;
    for (int i = 0; i < count[n]; i++) usual += !(own[n][i].is.flags & PROGRAM_SMALL);
    for (HWND w = GetTopWindow(NULL); w && seen < usual && k < most && steps < 5000; w = GetWindow(w, GW_HWNDNEXT), steps++) {      /* nothing of ours is below the lowest one */
        RECT r, all[PARTS];
        struct own *o = find(w, NULL);
        if (o) {
            if (programs_monitor(w) == n && !(o->is.flags & PROGRAM_SMALL)) { ours[seen] = o->at; OffsetRect(&ours[seen++], where[n].x, where[n].y); }
            continue;
        }
        if (!show_seen_at(w, &r) || !IntersectRect(&all[0], &r, &screen)) continue;
        int m = 1;
        for (int i = 0; i < seen && m; i++) m = without(all, m, PARTS, ours[i]);
        for (int i = 0; i < m && k < most; i++) to[k++] = (struct area){all[i].left - screen.left, all[i].top - screen.top, all[i].right - all[i].left, all[i].bottom - all[i].top};
    }
    return k;
}

void programs_copy(int n, uint32_t *to, int w, int h, const struct area *hidden, int many)
{
    for (int i = 0; i < count[n]; i++) {
        const struct own *o = &own[n][i];
        if (o->is.flags & PROGRAM_SMALL || !o->pixels) continue;
        for (int y = 0; y < o->ph; y++)
            for (int x = 0; x < o->pw; x++) {
                int a = o->at.left + x, b = o->at.top + y, gone = a < 0 || b < 0 || a >= w || b >= h;
                for (int j = 0; j < many && !gone; j++) gone = a >= hidden[j].x && b >= hidden[j].y && a < hidden[j].x + hidden[j].w && b < hidden[j].y + hidden[j].h;
                if (!gone) to[(size_t)b * (size_t)w + (size_t)a] = o->pixels[(size_t)y * (size_t)o->pw + (size_t)x] | 0xff000000;
            }
    }
}
