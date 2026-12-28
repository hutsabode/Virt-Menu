/* Draws the card's picture on the virtual screen, for the displays that can show nothing but that one: QEMU Screen and SPICE.
 *
 * Windows' own "Duplicate these displays" does this better, but it can refuse when the two monitors are on different graphics cards, as they are here. Then
 * the virtual screen extends the desktop, and this window covers it. The mouse of QEMU Screen still lands where it is seen: Windows takes the places of
 * QEMU's tablet for places on its main monitor, and that is the card's. */
#include <windows.h>
#include <stdlib.h>
#include <string.h>
#include "helper.h"
#include "repeat.h"

enum { FAST = 33, SLOW = 150, LOOK = 500 };         /* milliseconds between two pictures while something changes, while nothing does, and between two looks at the monitors */

static wchar_t from_device[32], to_device[32];      /* written only while the thread rests */
static volatile LONG wanted, resting = 1;

/* A copy of the card's picture that lies in this program's memory, so that two of them can be compared. */
struct copy { HDC dc; HBITMAP bits; HGDIOBJ old; BYTE *pixels; int w, h; };

static void drop_copy(struct copy *c)
{
    if (c->dc) {
        SelectObject(c->dc, c->old);
        DeleteDC(c->dc);
    }
    if (c->bits) DeleteObject(c->bits);
    ZeroMemory(c, sizeof *c);
}

static BOOL make_copy(struct copy *c, int w, int h)
{
    BITMAPINFO i = {.bmiHeader = {.biSize = sizeof i.bmiHeader, .biWidth = w, .biHeight = -h, .biPlanes = 1, .biBitCount = 32}};
    drop_copy(c);
    c->bits = CreateDIBSection(NULL, &i, DIB_RGB_COLORS, (void **)&c->pixels, NULL, 0);
    c->dc = c->bits ? CreateCompatibleDC(NULL) : NULL;
    if (!c->dc) {
        drop_copy(c);
        return FALSE;
    }
    c->old = SelectObject(c->dc, c->bits);
    c->w = w;
    c->h = h;
    return TRUE;
}

/* The pointer is not in what BitBlt copies. */
static void draw_pointer(HDC to, const RECT *from)
{
    CURSORINFO c = {.cbSize = sizeof c};
    ICONINFO i;
    if (!GetCursorInfo(&c) || !(c.flags & CURSOR_SHOWING) || !PtInRect(from, c.ptScreenPos) || !GetIconInfo(c.hCursor, &i))
        return;
    DrawIconEx(to, c.ptScreenPos.x - from->left - (int)i.xHotspot, c.ptScreenPos.y - from->top - (int)i.yHotspot, c.hCursor, 0, 0, 0, NULL, DI_NORMAL);
    if (i.hbmMask) DeleteObject(i.hbmMask);
    if (i.hbmColor) DeleteObject(i.hbmColor);
}

/* As large as it fits, in the middle, when the two monitors have different sizes. */
static void put(HWND window, const struct copy *c, int w, int h)
{
    HDC dc = GetDC(window);
    if (!dc) return;
    if (c->w == w && c->h == h)
        BitBlt(dc, 0, 0, w, h, c->dc, 0, 0, SRCCOPY);
    else {
        int wide = w, high = (int)((long long)c->h * w / c->w);
        if (high > h) {
            high = h;
            wide = (int)((long long)c->w * h / c->h);
        }
        PatBlt(dc, 0, 0, w, h, BLACKNESS);          /* what the picture leaves free. Seen only when the sizes differ */
        SetStretchBltMode(dc, HALFTONE);
        SetBrushOrgEx(dc, 0, 0, NULL);
        StretchBlt(dc, (w - wide) / 2, (h - high) / 2, wide, high, c->dc, 0, 0, c->w, c->h, SRCCOPY);
    }
    ReleaseDC(window, dc);
}

/* A thread can only change to another desktop, such as the one for signing in, while it has no window. So this is asked first. */
static BOOL other_desktop(HDESK *mine)
{
    wchar_t now[64] = L"", had[64] = L"";
    HDESK d = OpenInputDesktop(0, FALSE, GENERIC_ALL);
    if (!d) return FALSE;
    GetUserObjectInformationW(d, UOI_NAME, now, sizeof now, NULL);
    GetUserObjectInformationW(GetThreadDesktop(GetCurrentThreadId()), UOI_NAME, had, sizeof had, NULL);
    if (!wcscmp(now, had)) {
        CloseDesktop(d);
        return FALSE;
    }
    if (*mine) CloseDesktop(*mine);
    *mine = d;
    return TRUE;
}

static BOOL stale;                                  /* Windows threw away what the window showed, or never showed it. Only the thread below uses it */

static LRESULT CALLBACK window_of(HWND w, UINT what, WPARAM a, LPARAM b)
{
    if (what == WM_ERASEBKGND) return 1;            /* the picture covers everything, and black in between would flicker */
    if (what == WM_PAINT) {
        ValidateRect(w, NULL);
        stale = TRUE;
        return 0;
    }
    return DefWindowProcW(w, what, a, b);
}

static HWND cover(const RECT *r)
{
    /* No click and no key ends here: whoever moves the mouse over it reaches what lies beneath. */
    HWND w = CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_LAYERED | WS_EX_TRANSPARENT, L"VirtMenuRepeat", L"Virt Menu", WS_POPUP,
                             r->left, r->top, r->right - r->left, r->bottom - r->top, NULL, NULL, GetModuleHandleW(NULL), NULL);
    if (!w) return NULL;
    SetLayeredWindowAttributes(w, 0, 255, LWA_ALPHA);
    SetWindowPos(w, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW);
    return w;
}

static DWORD WINAPI repeat_thread(void *unused)
{
    WNDCLASSW c = {.lpfnWndProc = window_of, .hInstance = GetModuleHandleW(NULL), .lpszClassName = L"VirtMenuRepeat"};
    struct copy now = {0}, last = {0};
    HDESK desk = NULL;
    HWND window = NULL;
    RECT from = {0}, to = {0};
    ULONGLONG looked = 0;
    DWORD pause = FAST;
    (void)unused;
    RegisterClassW(&c);
    for (;;) {
        for (MSG m; PeekMessageW(&m, NULL, 0, 0, PM_REMOVE);)
            DispatchMessageW(&m);
        if (!InterlockedOr(&wanted, 0)) {
            if (window) DestroyWindow(window);
            window = NULL;
            drop_copy(&now);
            drop_copy(&last);
            looked = 0;
            InterlockedExchange(&resting, 1);
            Sleep(50);
            continue;
        }
        InterlockedExchange(&resting, 0);
        if (!InterlockedOr(&wanted, 0)) continue;   /* taken back just now: the names may be about to change */
        ULONGLONG began = GetTickCount64();
        if (!window || began - looked >= LOOK) {
            RECT f, t;
            BOOL both = place_now(from_device, &f) && place_now(to_device, &t);
            BOOL left = other_desktop(&desk);
            looked = began;
            if (window && (!both || left || !EqualRect(&t, &to))) {
                DestroyWindow(window);
                window = NULL;
            }
            if (left) SetThreadDesktop(desk);
            if (!both) {                            /* a monitor sleeps or is changing */
                Sleep(LOOK);
                continue;
            }
            from = f;
            to = t;
            if (!window) {
                window = cover(&to);
                stale = TRUE;
            }
        }
        int w = from.right - from.left, h = from.bottom - from.top;
        if (!window || ((now.w != w || now.h != h) && !make_copy(&now, w, h))) {
            Sleep(LOOK);
            continue;
        }
        HDC screen = GetDC(NULL);
        BOOL got = screen && BitBlt(now.dc, 0, 0, w, h, screen, from.left, from.top, SRCCOPY | CAPTUREBLT);
        if (screen) ReleaseDC(NULL, screen);
        if (got) {
            draw_pointer(now.dc, &from);
            GdiFlush();                             /* or the pixels are not there yet */
            if (!stale && last.w == w && last.h == h && !memcmp(last.pixels, now.pixels, (size_t)w * h * 4))
                pause = pause * 5 / 4 < SLOW ? pause * 5 / 4 : SLOW;
            else {
                struct copy swap = last;
                put(window, &now, to.right - to.left, to.bottom - to.top);
                last = now;
                now = swap;
                pause = FAST;
                stale = FALSE;
            }
        } else
            pause = SLOW;
        DWORD took = (DWORD)(GetTickCount64() - began);
        Sleep(took * 2 > pause ? took : pause - took);      /* at most half of the time, however slow the copying is */
    }
    return 0;
}

void repeat_stop(void)
{
    InterlockedExchange(&wanted, 0);
    for (int i = 0; i < 100 && !InterlockedOr(&resting, 0); i++)
        Sleep(20);
}

void repeat_start(const wchar_t *from, const wchar_t *to)
{
    static BOOL running;
    repeat_stop();
    wcsncpy(from_device, from, 31);
    wcsncpy(to_device, to, 31);
    InterlockedExchange(&wanted, 1);
    if (!running) {
        HANDLE t = CreateThread(NULL, 0, repeat_thread, NULL, 0, NULL);
        running = t != NULL;
        if (t) CloseHandle(t);
    }
}
