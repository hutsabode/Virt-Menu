/* The bar on a Windows desktop that says whose windows are shown here, and ends it. far.h explains the whole.
 *
 * A small window without a frame that stays above the others, in a thread of its own. It never takes the keyboard away from what the person is doing. It can be dragged aside, and never closed
 * while windows are there. */
#include <winsock2.h>
#include <windows.h>
#include "helper.h"
#include "far.h"

static const struct far_bar *bar;
static int shown, moved, pressed;

static LRESULT CALLBACK bar_window(HWND h, UINT m, WPARAM a, LPARAM b)
{
    int x, y, w;
    if (m == WM_TIMER) {
        int wanted = far_shows(&x, &y, &w);
        /* Put on top again and again: a program that is on top itself and came later would cover it */
        if (wanted) SetWindowPos(h, HWND_TOPMOST, x + (w - (int)bar->w) / 2, y, (int)bar->w, (int)bar->h, SWP_NOACTIVATE | SWP_SHOWWINDOW | (shown || moved ? SWP_NOMOVE : 0));
        else if (shown) { ShowWindow(h, SW_HIDE); moved = 0; }
        shown = wanted;
        return 0;
    }
    if (m == WM_PAINT) {
        PAINTSTRUCT p;
        HDC dc = BeginPaint(h, &p);
        BITMAPINFO i = {.bmiHeader = {.biSize = sizeof i.bmiHeader, .biWidth = (LONG)bar->w, .biHeight = -(LONG)bar->h, .biPlanes = 1, .biBitCount = 32, .biCompression = BI_RGB}};
        StretchDIBits(dc, 0, 0, (int)bar->w, (int)bar->h, 0, 0, (int)bar->w, (int)bar->h, bar->pixels, &i, DIB_RGB_COLORS, SRCCOPY);
        EndPaint(h, &p);
        return 0;
    }
    x = (short)LOWORD(b);
    y = (short)HIWORD(b);
    if (m == WM_MOUSEACTIVATE) return MA_NOACTIVATE;
    if (m == WM_LBUTTONDOWN) {
        if ((pressed = x >= (int)bar->button)) SetCapture(h);
        else {                                      /* Windows drags it itself, as if this were a title bar */
            moved = 1;
            ReleaseCapture();
            SendMessageW(h, WM_NCLBUTTONDOWN, HTCAPTION, 0);
        }
        return 0;
    }
    if (m == WM_LBUTTONUP) {
        if (pressed && x >= (int)bar->button && x < (int)bar->w && y >= 0 && y < (int)bar->h) far_end();
        pressed = 0;
        ReleaseCapture();
        return 0;
    }
    if (m == WM_CLOSE) return 0;                    /* Alt+F4 */
    return DefWindowProcW(h, m, a, b);
}

static DWORD WINAPI bar_thread(void *none)
{
    HINSTANCE me = GetModuleHandleW(NULL);
    WNDCLASSW c = {.lpfnWndProc = bar_window, .hInstance = me, .lpszClassName = L"VirtMenuFarBar", .hCursor = LoadCursorW(NULL, IDC_ARROW)};
    (void)none;
    RegisterClassW(&c);
    HWND h = CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, L"VirtMenuFarBar", L"virtual-virtman", WS_POPUP, 0, 0, (int)bar->w, (int)bar->h, NULL, NULL, me, NULL);
    if (!h) return 1;
    SetTimer(h, 1, 250, NULL);
    for (MSG m; GetMessageW(&m, NULL, 0, 0) > 0;) {
        TranslateMessage(&m);
        DispatchMessageW(&m);
    }
    return 0;
}

void far_bar_start(void)
{
    if ((bar = far_bar())) CloseHandle(CreateThread(NULL, 0, bar_thread, NULL, 0, NULL));
}
