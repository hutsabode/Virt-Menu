/* The bar on a Windows desktop that says that another computer uses the files here, and the question before that. drives.c decides which of them is to be seen.
 *
 * It is a small window like the one of far_windows.c, in a thread of its own. It never takes the keyboard: whoever is typing when the question appears can't answer it by accident. Only the mouse can. */
#include <winsock2.h>
#include <windows.h>
#include "helper.h"
#include "drives.h"

static struct drives_seen seen;
static int pressed = -1;
static ULONGLONG since;

static LRESULT CALLBACK window(HWND h, UINT m, WPARAM a, LPARAM b)
{
    int x, y;
    if (m == WM_TIMER) {
        int kind = seen.kind;
        if (drives_see(&seen)) {
            pressed = -1;
            if (GetCapture() == h) ReleaseCapture();
            if (!seen.kind) { ShowWindow(h, SW_HIDE); return 0; }
            drives_place(&seen, &x, &y);
            if (kind != seen.kind) since = GetTickCount64();
            SetWindowPos(h, HWND_TOPMOST, x, y, (int)seen.head.w, (int)seen.head.h, SWP_NOACTIVATE | SWP_SHOWWINDOW | (kind == seen.kind ? SWP_NOMOVE : 0));
            InvalidateRect(h, NULL, FALSE);
        } else if (seen.kind) SetWindowPos(h, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE);      /* again and again: a program that is on top itself and came later would cover it */
        return 0;
    }
    if (m == WM_PAINT) {
        PAINTSTRUCT p;
        HDC dc = BeginPaint(h, &p);
        int w = (int)seen.head.w, high = (int)seen.head.h;
        BITMAPINFO i = {.bmiHeader = {.biSize = sizeof i.bmiHeader, .biWidth = w, .biHeight = -high, .biPlanes = 1, .biBitCount = 32, .biCompression = BI_RGB}};
        if (seen.pixels) StretchDIBits(dc, 0, 0, w, high, 0, 0, w, high, seen.pixels, &i, DIB_RGB_COLORS, SRCCOPY);
        EndPaint(h, &p);
        return 0;
    }
    x = (short)LOWORD(b);
    y = (short)HIWORD(b);
    if (m == WM_MOUSEACTIVATE) return MA_NOACTIVATE;
    if (m == WM_LBUTTONDOWN) {
        int on = drives_button(&seen, x, y);
        if (on >= 0) {
            pressed = GetTickCount64() - since > 700 ? on : -1;        /* a click that was meant for what had been there a moment before doesn't count */
            SetCapture(h);
        } else {                                    /* Windows drags it itself, as if this were a title bar */
            ReleaseCapture();
            SendMessageW(h, WM_NCLBUTTONDOWN, HTCAPTION, 0);
        }
        return 0;
    }
    if (m == WM_LBUTTONUP) {
        if (pressed >= 0 && drives_button(&seen, x, y) == pressed) drives_click(&seen, x, y);
        pressed = -1;
        ReleaseCapture();
        return 0;
    }
    if (m == WM_CLOSE) return 0;                    /* Alt+F4 */
    return DefWindowProcW(h, m, a, b);
}

static DWORD WINAPI window_thread(void *none)
{
    HINSTANCE me = GetModuleHandleW(NULL);
    WNDCLASSW c = {.lpfnWndProc = window, .hInstance = me, .lpszClassName = L"VirtMenuDrives", .hCursor = LoadCursorW(NULL, IDC_ARROW)};
    (void)none;
    RegisterClassW(&c);
    HWND h = CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, L"VirtMenuDrives", L"virtual-virtman: files", WS_POPUP, 0, 0, 16, 16, NULL, NULL, me, NULL);
    if (!h) return 1;
    SetTimer(h, 1, 200, NULL);
    for (MSG m; GetMessageW(&m, NULL, 0, 0) > 0;) {
        TranslateMessage(&m);
        DispatchMessageW(&m);
    }
    return 0;
}

void drives_window_start(void) { CloseHandle(CreateThread(NULL, 0, window_thread, NULL, 0, NULL)); }
