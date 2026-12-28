/* Copied text and the hidden pointer in Windows, for share.c. */
#include <windows.h>
#include <stdlib.h>
#include "helper.h"
#include "share.h"

static BOOL open_clipboard(void)
{
    static HWND owner;                              /* Windows takes text only from a program that has a window */
    if (!owner) owner = CreateWindowExW(0, L"STATIC", L"", 0, 0, 0, 0, 0, HWND_MESSAGE, NULL, NULL, NULL);
    for (int i = 0; i < 10; i++) {                  /* another program may have it open */
        if (OpenClipboard(owner)) return TRUE;
        Sleep(10);
    }
    return FALSE;
}

char *copied_text(size_t most)
{
    char *out = NULL;
    if (!IsClipboardFormatAvailable(CF_UNICODETEXT) || !open_clipboard()) return NULL;
    HANDLE h = GetClipboardData(CF_UNICODETEXT);
    const wchar_t *w = h ? GlobalLock(h) : NULL;
    if (w) {
        size_t chars = wcsnlen(w, GlobalSize(h) / sizeof *w), at = 0;
        int n = chars && chars <= most ? WideCharToMultiByte(CP_UTF8, 0, w, (int)chars, NULL, 0, NULL, NULL) : 0;
        if (n > 0 && (size_t)n <= most && (out = malloc((size_t)n + 1))) {
            WideCharToMultiByte(CP_UTF8, 0, w, (int)chars, out, n, NULL, NULL);
            for (int i = 0; i < n; i++)             /* Windows ends lines with two characters */
                if (out[i] != '\r' || i + 1 == n || out[i + 1] != '\n') out[at++] = out[i];
            out[at] = 0;
        }
        GlobalUnlock(h);
    }
    CloseClipboard();
    return out;
}

void copy_text(const char *text)
{
    size_t bytes = strlen(text), lines = 0;
    for (const char *p = text; *p; p++) lines += *p == '\n' && (p == text || p[-1] != '\r');
    char *full = malloc(bytes + lines + 1), *to = full;
    if (!full) return;
    for (const char *p = text; *p; *to++ = *p++)
        if (*p == '\n' && (p == text || p[-1] != '\r')) *to++ = '\r';
    *to = 0;
    int n = MultiByteToWideChar(CP_UTF8, 0, full, -1, NULL, 0);
    HGLOBAL h = n > 0 ? GlobalAlloc(GMEM_MOVEABLE, (size_t)n * sizeof(wchar_t)) : NULL;
    if (h) {
        MultiByteToWideChar(CP_UTF8, 0, full, -1, GlobalLock(h), n);
        GlobalUnlock(h);
        if (open_clipboard()) {
            EmptyClipboard();
            if (SetClipboardData(CF_UNICODETEXT, h)) h = NULL;      /* it is Windows' now */
            CloseClipboard();
        }
        if (h) GlobalFree(h);
    }
    free(full);
}

/* ---- the pointer while the mouse is on another screen ----
 *
 * Windows shows the pointer always, and in the shape that the window under it wants. So a tiny window under it wants none. The mouse does not
 * have to move for that. The system's own pointers are left alone: if this program were to fail, they would be gone until the next sign-in. */

static volatile LONG turns;                         /* goes up with every wish, so that the window of an older one ends */

static LRESULT CALLBACK no_pointer(HWND w, UINT m, WPARAM a, LPARAM b)
{
    if (m == WM_SETCURSOR) {
        SetCursor(NULL);
        return TRUE;
    }
    if (m == WM_MOUSEACTIVATE) return MA_NOACTIVATE;    /* a click there must not take the keyboard away from the program in front */
    return DefWindowProcW(w, m, a, b);
}

/* Shows the window until the mouse is back or something moves the pointer. */
static void cover_pointer(LONG turn)
{
    WNDCLASSW c = {.lpfnWndProc = no_pointer, .hInstance = GetModuleHandleW(NULL), .lpszClassName = L"VirtMenuNoPointer"};
    CURSORINFO now = {.cbSize = sizeof now};
    RegisterClassW(&c);                             /* the second time it is there already, which is fine */
    if (InterlockedOr(&turns, 0) != turn || !GetCursorInfo(&now)) return;       /* the mouse may be back already */
    POINT at = now.ptScreenPos;
    HWND cover = CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_LAYERED, c.lpszClassName, L"", WS_POPUP,
                                 at.x - 1, at.y - 1, 3, 3, NULL, NULL, c.hInstance, NULL);
    if (!cover) return;
    SetLayeredWindowAttributes(cover, 0, 1, LWA_ALPHA);     /* nobody can see 1 of 255. With 0 the mouse would not notice the window either */
    SetWindowPos(cover, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW);
    SetCursor(NULL);
    if (InterlockedOr(&turns, 0) == turn) {         /* one pixel aside and back, because Windows asks for the shape when the mouse moves */
        SetCursorPos(at.x > GetSystemMetrics(SM_XVIRTUALSCREEN) ? at.x - 1 : at.x + 1, at.y);
        SetCursorPos(at.x, at.y);
    }
    while (InterlockedOr(&turns, 0) == turn && GetCursorInfo(&now) && now.ptScreenPos.x == at.x && now.ptScreenPos.y == at.y) {
        MSG m;
        while (PeekMessageW(&m, NULL, 0, 0, PM_REMOVE)) DispatchMessageW(&m);
        Sleep(15);
    }
    DestroyWindow(cover);
}

/* One window for one absence, in a thread of its own: a window needs somebody who answers its messages, and share.c waits for the network. A new
 * thread can also go to the desktop that is in front now, such as the lock screen. It leaves that again at the end, so that nothing stays open. */
static DWORD WINAPI hide_pointer(void *which)
{
    HDESK before = GetThreadDesktop(GetCurrentThreadId()), front = OpenInputDesktop(0, FALSE, GENERIC_ALL);
    if (front) SetThreadDesktop(front);
    cover_pointer((LONG)(LONG_PTR)which);
    if (front) {
        SetThreadDesktop(before);
        CloseDesktop(front);
    }
    return 0;
}

void pointer_away(int away, int x, int y)
{
    (void)x; (void)y;                               /* Windows knows where it is */
    LONG turn = InterlockedIncrement(&turns);
    HANDLE t = away ? CreateThread(NULL, 0, hide_pointer, (void *)(LONG_PTR)turn, 0, NULL) : NULL;
    if (t) CloseHandle(t);
}
