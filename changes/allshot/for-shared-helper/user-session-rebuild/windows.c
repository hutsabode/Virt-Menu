/* All Shot Helper for Windows: a small program with an icon next to the clock. It runs as the user who signed in,
 * without administrator rights, and takes pictures of the monitors when All Shot on the computer asks for them.
 * The .msi installs it, starts it at sign-in and removes it. This program changes nothing in Windows itself. */
#include <winsock2.h>
#include <windows.h>
#include <shellapi.h>
#include <stdio.h>
#include "link.h"
#include "resource.h"

DWORD WINAPI take_pictures(void *unused);           /* monitors.c */

#define TITLE L"All Shot Helper"
#define FROM_ICON (WM_APP + 1)
enum { MENU_LOG = 1, MENU_STOP };

static HWND window;
static NOTIFYICONDATAW icon;
static UINT taskbar_is_back;

static int log_path(wchar_t *path)
{
    DWORD n = GetEnvironmentVariableW(L"LOCALAPPDATA", path, MAX_PATH - 40);
    if (!n || n >= MAX_PATH - 40) return 0;
    wcscat(path, L"\\All Shot Helper");
    CreateDirectoryW(path, NULL);
    wcscat(path, L"\\helper.log");
    return 1;
}

void note(const char *format, ...)                  /* to the log file, once for each new message */
{
    static char before[400];
    char text[400], line[480];
    wchar_t path[MAX_PATH];
    SYSTEMTIME t;
    va_list a;
    va_start(a, format);
    vsnprintf(text, sizeof text, format, a);
    va_end(a);
    if (!strcmp(text, before) || !log_path(path))
        return;
    strcpy(before, text);
    GetLocalTime(&t);
    snprintf(line, sizeof line, "%04u-%02u-%02u %02u:%02u:%02u %s\r\n", t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute, t.wSecond, text);
    HANDLE f = CreateFileW(path, GENERIC_WRITE, FILE_SHARE_READ, NULL, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (f == INVALID_HANDLE_VALUE)
        return;
    DWORD n;
    if (GetFileSize(f, NULL) > 256 * 1024)
        SetEndOfFile(f);                            /* start over */
    SetFilePointer(f, 0, NULL, FILE_END);
    WriteFile(f, line, (DWORD)strlen(line), &n, NULL);
    CloseHandle(f);
}

/* The text at the icon says when the last pictures were taken. */
void show_taken(void)
{
    SYSTEMTIME t;
    GetLocalTime(&t);
    swprintf(icon.szTip, 128, L"All Shot Helper: last pictures at %02u:%02u", t.wHour, t.wMinute);
    icon.uFlags = NIF_TIP;
    Shell_NotifyIconW(NIM_MODIFY, &icon);
}

static void add_icon(BOOL hello)
{
    icon.cbSize = sizeof icon;
    icon.hWnd = window;
    icon.uID = 1;
    icon.uCallbackMessage = FROM_ICON;
    icon.uFlags = NIF_ICON | NIF_TIP | NIF_MESSAGE | (hello ? NIF_INFO : 0);
    icon.hIcon = LoadIconW(GetModuleHandleW(NULL), MAKEINTRESOURCEW(ICON_MAIN));
    icon.dwInfoFlags = NIIF_INFO;
    wcscpy(icon.szTip, L"All Shot Helper: ready");
    wcscpy(icon.szInfoTitle, L"All Shot Helper is running");
    wcscpy(icon.szInfo, L"All Shot on your computer can now take pictures of this VM's monitors.");
    Shell_NotifyIconW(NIM_ADD, &icon);
}

static void show_menu(void)
{
    POINT p;
    wchar_t path[MAX_PATH];
    HMENU m = CreatePopupMenu();
    GetCursorPos(&p);
    AppendMenuW(m, MF_STRING, MENU_LOG, L"Show log");
    AppendMenuW(m, MF_STRING, MENU_STOP, L"Stop until the next sign-in");
    SetForegroundWindow(window);
    int chosen = TrackPopupMenu(m, TPM_RETURNCMD | TPM_RIGHTBUTTON, p.x, p.y, 0, window, NULL);
    DestroyMenu(m);
    if (chosen == MENU_LOG && log_path(path))
        ShellExecuteW(NULL, L"open", path, NULL, NULL, SW_SHOWNORMAL);
    if (chosen == MENU_STOP)
        DestroyWindow(window);
}

static LRESULT CALLBACK on_message(HWND w, UINT what, WPARAM a, LPARAM b)
{
    if (what == FROM_ICON && (LOWORD(b) == WM_RBUTTONUP || LOWORD(b) == WM_LBUTTONUP))
        show_menu();
    else if (what == taskbar_is_back && what)
        add_icon(FALSE);
    else if (what == WM_ENDSESSION && a)            /* signing out, or the installer replaces or removes us */
        DestroyWindow(w);
    else if (what == WM_DESTROY) {
        Shell_NotifyIconW(NIM_DELETE, &icon);
        PostQuitMessage(0);
    } else
        return DefWindowProcW(w, what, a, b);
    return 0;
}

int WINAPI wWinMain(HINSTANCE me, HINSTANCE unused, wchar_t *arguments, int show)
{
    (void)unused; (void)show;
    CreateMutexW(NULL, FALSE, L"Local\\AllShotHelper");
    if (GetLastError() == ERROR_ALREADY_EXISTS) {
        MessageBoxW(NULL, L"All Shot Helper is already running. Its icon is next to the clock.", TITLE, MB_ICONINFORMATION);
        return 0;
    }
    WNDCLASSW c = {.lpfnWndProc = on_message, .hInstance = me, .lpszClassName = L"AllShotHelper"};
    RegisterClassW(&c);
    window = CreateWindowW(c.lpszClassName, TITLE, 0, 0, 0, 0, 0, NULL, NULL, me, NULL);
    taskbar_is_back = RegisterWindowMessageW(L"TaskbarCreated");
    note("All Shot Helper started.");
    add_icon(wcscmp(arguments, L"/signin") != 0);   /* greet when the user starts it, not at every sign-in */
    CloseHandle(CreateThread(NULL, 0, take_pictures, NULL, 0, NULL));
    MSG m;
    while (GetMessageW(&m, NULL, 0, 0) > 0) {
        TranslateMessage(&m);
        DispatchMessageW(&m);
    }
    note("All Shot Helper stopped.");
    return 0;
}
