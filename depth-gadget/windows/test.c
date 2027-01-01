/* Tries Depth Gadget.exe with real windows of other processes and real mouse clicks: test.exe "path to Depth Gadget.exe". Says ok or BAD for each step, and returns how many were bad. */
#define UNICODE
#define _UNICODE
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <stdio.h>
#include <wchar.h>
static WCHAR self[MAX_PATH];
static int bad;
static LRESULT CALLBACK proc(HWND w, UINT m, WPARAM a, LPARAM b) { if (m == WM_DESTROY) PostQuitMessage(0); return DefWindowProcW(w, m, a, b); }
static int window(WCHAR **v) {          /* win TITLE X Y WIDTH HEIGHT how */
    WNDCLASSW c = {.lpfnWndProc = proc, .lpszClassName = L"TestWindow", .hInstance = GetModuleHandleW(NULL), .hbrBackground = CreateSolidBrush(RGB(v[2][0] * 37 % 200 + 40, v[2][0] * 91 % 200 + 40, 120))};
    RegisterClassW(&c);
    int full = !wcscmp(v[7], L"full");
    HWND w = CreateWindowExW(0, c.lpszClassName, v[2], full ? WS_POPUP : WS_OVERLAPPEDWINDOW, full ? 0 : _wtoi(v[3]), full ? 0 : _wtoi(v[4]),
        full ? GetSystemMetrics(SM_CXSCREEN) : _wtoi(v[5]), full ? GetSystemMetrics(SM_CYSCREEN) : _wtoi(v[6]), NULL, NULL, c.hInstance, NULL);
    ShowWindow(w, !wcscmp(v[7], L"max") ? SW_MAXIMIZE : SW_SHOWNORMAL);
    SetForegroundWindow(w);
    if (!wcscmp(v[7], L"dialog")) ShowWindow(CreateWindowExW(0, c.lpszClassName, L"dialog", WS_OVERLAPPEDWINDOW, 300, 300, 200, 150, w, NULL, c.hInstance, NULL), SW_SHOW);
    MSG m;
    while (GetMessageW(&m, NULL, 0, 0) > 0) { TranslateMessage(&m); DispatchMessageW(&m); }
    return 0;
}
static void start(const WCHAR *line) {
    WCHAR copy[600]; STARTUPINFOW s = {sizeof s}; PROCESS_INFORMATION p;
    wcscpy(copy, line);
    if (!CreateProcessW(NULL, copy, NULL, NULL, FALSE, 0, NULL, NULL, &s, &p)) wprintf(L"BAD  can't start %ls: %lu\n", line, GetLastError()), bad++;
}
static void order(WCHAR *out) {         /* our windows, the one in front first, then the one with the keyboard */
    WCHAR class[64], t[8];
    for (HWND w = GetTopWindow(NULL); w; w = GetWindow(w, GW_HWNDNEXT)) if (GetClassNameW(w, class, 64) && !wcscmp(class, L"TestWindow") && GetWindowTextW(w, t, 8) == 1) { *out++ = t[0]; }
    *out++ = ' ';
    GetWindowTextW(GetForegroundWindow(), t, 8); *out++ = t[0]; *out = 0;
}
static void click(int x, int y) {
    SetCursorPos(x, y); Sleep(400);
    INPUT i[2] = {{.type = INPUT_MOUSE}, {.type = INPUT_MOUSE}};
    i[0].mi.dwFlags = MOUSEEVENTF_LEFTDOWN; i[1].mi.dwFlags = MOUSEEVENTF_LEFTUP;
    SendInput(1, i, sizeof *i); Sleep(40); SendInput(1, i + 1, sizeof *i); Sleep(350);
}
static void rounds(const WCHAR *title, int times) {
    HWND b = FindWindowW(L"DepthGadgetButton", title);
    WCHAR was[80], now[80], want[80];
    RECT r;
    if (!b || !GetWindowRect(b, &r)) { wprintf(L"BAD  no button %ls\n", title); bad++; return; }
    wprintf(L"%ls: at %ld,%ld to %ld,%ld\n", title, r.left, r.top, r.right, r.bottom);
    order(was);
    int n = (int)(wcschr(was, ' ') - was);
    for (int i = 1; i <= times; i++) {
        click((r.left + r.right) / 2, r.top + 3);
        order(now);
        if (now[wcslen(now) - 1] == 'd') now[wcslen(now) - 1] = 'D';                     /* the dialog of D has the keyboard, as it should */
        int k = i % n, at = 0;
        for (int j = 0; j < n; j++) want[at++] = was[(j + k) % n];
        want[at++] = ' '; want[at++] = was[k]; want[at] = 0;
        int ok = !wcscmp(now, want); bad += !ok;
        wprintf(L"%ls %2d %ls%ls%ls\n", ok ? L"ok  " : L"BAD ", i, now, ok ? L"" : L" wanted ", ok ? L"" : want);
    }
}
int wmain(int c, WCHAR **v) {
    SetProcessDPIAware();
    if (c > 7 && !wcscmp(v[1], L"win")) return window(v);
    WCHAR line[600];
    GetModuleFileNameW(NULL, self, MAX_PATH);
    const WCHAR *how[] = {L"normal", L"max", L"full", L"dialog", L"max", L"normal"};
    _snwprintf(line, 599, L"\"%ls\" /quiet", v[1]); start(line); Sleep(1500);
    HWND p = FindWindowW(L"DepthGadgetSettings", NULL); ShowWindow(p, SW_HIDE);         /* the first start shows it */
    for (HWND w = GetTopWindow(NULL), next; w; w = next) {                              /* what else is open here would count as well */
        next = GetWindow(w, GW_HWNDNEXT);
        if (IsWindowVisible(w) && (GetWindowLongW(w, GWL_STYLE) & WS_CAPTION) == WS_CAPTION) ShowWindowAsync(w, SW_FORCEMINIMIZE);
    }
    Sleep(800);
    for (int i = 0; i < 6; i++) { _snwprintf(line, 599, L"\"%ls\" win %c %d %d 500 300 %ls", self, 'A' + i, 60 + 40 * i, 90 + 30 * i, how[i]); start(line); Sleep(900); }
    rounds(L"Front and back (corner)", 13);
    if (FindWindowW(L"Front and back (taskbar)", NULL) || FindWindowW(L"DepthGadgetButton", L"Front and back (taskbar)")) {
        WCHAR o[80];                    /* a full-screen program hides the taskbar, so they start with another one in front, and one that fills the screen is minimized */
        HWND full = FindWindowW(L"TestWindow", L"C"); ShowWindow(full, SW_MINIMIZE); Sleep(800); order(o);
        PostMessageW(full, WM_CLOSE, 0, 0); Sleep(500);
        rounds(L"Front and back (taskbar)", 11);
    } else wprintf(L"no taskbar here\n");
    SendMessageW(p, WM_COMMAND, 121, 0);                                                /* Debug report */
    static WCHAR text[60000];
    HWND box = NULL; for (HWND w = GetWindow(p, GW_CHILD); w; w = GetWindow(w, GW_HWNDNEXT)) if (GetWindowLongW(w, GWL_STYLE) & ES_MULTILINE && SendMessageW(w, WM_GETTEXTLENGTH, 0, 0) > 200) box = w;
    SendMessageW(box, WM_GETTEXT, 60000, (LPARAM)text); wprintf(L"%ls\nBAD: %d\n", text, bad);
    fflush(stdout);
    return bad;
}
