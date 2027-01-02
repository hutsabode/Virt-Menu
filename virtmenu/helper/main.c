/* The helper of Virt Menu and All Shot: installs itself as a service, which keeps the picture copier running on whichever
 * session is on the screen. Started without arguments it installs. */
#include <winsock2.h>
#include <windows.h>
#include <setupapi.h>
#include <shellapi.h>
#include <wtsapi32.h>
#include <winioctl.h>
#include <stdio.h>
#include <initguid.h>
#include "helper.h"
#include "far.h"
#include "share.h"
#include "tools.h"

#define SERVICE L"VirtMenuHelper"
#define TITLE L"Virt Menu and All Shot Helper"
#define OLD_SERVICE L"AllShotHelper"                /* All Shot's own helper, which this one replaces */
#define OLD_UNINST L"Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\AllShotHelper"
#define WIDE_(x) L##x
#define WIDE(x) WIDE_(x)
#define UNINST L"Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\VirtMenuHelper"
#define OTHER L"Looking Glass (host)"               /* would write to the same memory */

/* The interface of Red Hat's ivshmem driver, which maps the shared memory. */
DEFINE_GUID(IVSHMEM, 0xdf576976, 0x569d, 0x4672, 0x95, 0xa0, 0xf5, 0x7e, 0x4e, 0xa0, 0xb2, 0x10);
#define IVSHMEM_MMAP_CALL CTL_CODE(FILE_DEVICE_UNKNOWN, 0x802, METHOD_BUFFERED, FILE_ANY_ACCESS)
#define IVSHMEM_UNMAP_CALL CTL_CODE(FILE_DEVICE_UNKNOWN, 0x803, METHOD_BUFFERED, FILE_ANY_ACCESS)
struct ivshmem_map { UINT16 peer; UINT64 size; void *ptr; UINT16 vectors; };

static BOOL quiet;
static int memory_cards;
static struct pic *window;                          /* where the log also goes */

/* The log is next to the installed program. It holds what happened before there was shared memory. */
static void log_path(wchar_t *path)
{
    if (!GetEnvironmentVariableW(L"ProgramW6432", path, MAX_PATH - 80))
        GetEnvironmentVariableW(L"ProgramFiles", path, MAX_PATH - 80);
    wcscat(path, L"\\Virt Menu Helper\\helper.log");
}

static HANDLE log_given;                            /* the log for a part that may not open it by itself */

void note(const char *format, ...)
{
    static char before[700];
    char text[700], line[780];
    wchar_t path[MAX_PATH] = L"";
    SYSTEMTIME t;
    va_list a;
    va_start(a, format);
    vsnprintf(text, sizeof text, format, a);
    va_end(a);
    if (!strcmp(text, before))                      /* say each thing once */
        return;
    strcpy(before, text);
    GetLocalTime(&t);
    snprintf(line, sizeof line, "%04u-%02u-%02u %02u:%02u:%02u %s", t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute, t.wSecond, text);
    if (window)
        pic_log(window, line);
    log_path(path);
    HANDLE f = CreateFileW(path, GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_ALWAYS, 0, NULL);
    DWORD n;
    if (f == INVALID_HANDLE_VALUE) {                /* only the system may open it. Who runs as the person was given it open, see launch_as_person() */
        if (log_given) {
            strcat(line, "\r\n");
            WriteFile(log_given, line, (DWORD)strlen(line), &n, NULL);
        }
        return;
    }
    if (GetFileSize(f, NULL) > 256 * 1024)
        SetEndOfFile(f);                            /* start over */
    SetFilePointer(f, 0, NULL, FILE_END);
    strcat(line, "\r\n");
    WriteFile(f, line, (DWORD)strlen(line), &n, NULL);
    CloseHandle(f);
}

void note_memory(struct pic *memory)
{
    static char old[6001];
    wchar_t path[MAX_PATH] = L"";
    DWORD n = 0;
    log_path(path);
    HANDLE f = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_EXISTING, 0, NULL);
    if (f != INVALID_HANDLE_VALUE) {
        if (GetFileSize(f, NULL) > sizeof old - 1)
            SetFilePointer(f, -(LONG)(sizeof old - 1), NULL, FILE_END);
        ReadFile(f, old, sizeof old - 1, &n, NULL);
        CloseHandle(f);
        old[n] = 0;
        pic_log(memory, "-- the helper's log so far --");
        pic_log(memory, old);
        pic_log(memory, "-- now --");
    }
    window = memory;
}

static const wchar_t *last_words = L"";              /* for the window of tools.c, which shows it itself. Always a constant text */

static int say(const wchar_t *text, UINT icon)
{
    last_words = text;
    if (!quiet)
        MessageBoxW(NULL, text, TITLE, icon);
    return icon == MB_ICONERROR;
}

static const wchar_t *what_was_said(void)
{
    return last_words;
}

/* ---- finding the memory ---- */

static void *open_memory(size_t *size)
{
    HDEVINFO set = SetupDiGetClassDevsW(&IVSHMEM, NULL, NULL, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE);
    SP_DEVICE_INTERFACE_DATA di = {.cbSize = sizeof di};
    void *first = NULL;
    size_t first_size = 0;
    int count = 0;
    if (set == INVALID_HANDLE_VALUE)
        return NULL;
    for (DWORD i = 0; SetupDiEnumDeviceInterfaces(set, NULL, &IVSHMEM, i, &di); i++) {
        BYTE buf[2048];
        SP_DEVICE_INTERFACE_DETAIL_DATA_W *d = (void *)buf;
        d->cbSize = sizeof *d;
        if (!SetupDiGetDeviceInterfaceDetailW(set, &di, d, sizeof buf, NULL, NULL))
            continue;
        HANDLE h = CreateFileW(d->DevicePath, 0, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_EXISTING, 0, NULL);
        if (h == INVALID_HANDLE_VALUE)
            continue;
        UINT8 cached = 1;
        struct ivshmem_map m = {0};
        DWORD got;
        if (!DeviceIoControl(h, IVSHMEM_MMAP_CALL, &cached, sizeof cached, &m, sizeof m, &got, NULL)) {
            CloseHandle(h);
            continue;
        }
        memory_cards = ++count;                     /* the handle stays open: closing it ends the mapping */
        if (m.size > 512 && !memcmp((char *)m.ptr + 256, PIC_HOST_MAGIC, 8)) {
            SetupDiDestroyDeviceInfoList(set);
            *size = (size_t)m.size;
            return m.ptr;
        }
        if (!first) {
            first = m.ptr;
            first_size = (size_t)m.size;
        }
    }
    SetupDiDestroyDeviceInfoList(set);
    *size = first_size;
    return count == 1 ? first : NULL;               /* with several, wait until a window has marked its own */
}

static void *open_file(const wchar_t *path, size_t *size)   /* for tests */
{
    HANDLE f = CreateFileW(path, GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_EXISTING, 0, NULL);
    LARGE_INTEGER n;
    if (f == INVALID_HANDLE_VALUE || !GetFileSizeEx(f, &n))
        return NULL;
    HANDLE m = CreateFileMappingW(f, NULL, PAGE_READWRITE, 0, 0, NULL);
    *size = (size_t)n.QuadPart;
    return m ? MapViewOfFile(m, FILE_MAP_ALL_ACCESS, 0, 0, 0) : NULL;
}

static int run(const wchar_t *file)
{
    size_t size = 0;
    void *mem;
    for (;;) {
        mem = file ? open_file(file, &size) : open_memory(&size);
        if (!mem && !file && link_possible()) {
            note("No shared memory driver here, so the private network is used.");
            mem = open_link(0, &size);
        }
        if (mem || file || memory_cards)
            break;
        note("The live picture is not set up for this VM. For that, use the GPU picture page in Virt Menu.");
        Sleep(3000);
    }
    if (!mem) {
        note("The shared memory is not ready yet.");
        Sleep(2000);                                /* the service starts us again */
        return 1;
    }
    return run_capture(mem, size);
}

/* ---- the service ---- */

static void finish(SC_HANDLE m, SC_HANDLE s, const wchar_t *dir);
static BOOL finished(void);
static void add_drivers(const wchar_t *dir);
static void target_dir(wchar_t *dir);
static DWORD WINAPI add_put_tools(void *dir);
static void leave(const wchar_t *dir);
static void drop_old_helper(void);
static void drop_others(const wchar_t *folder, const wchar_t *dir);
static BOOL only_drivers(const wchar_t *dir);

static SERVICE_STATUS_HANDLE status;
static HANDLE stop;

static void report(DWORD state)
{
    SERVICE_STATUS s = {.dwServiceType = SERVICE_WIN32_OWN_PROCESS, .dwCurrentState = state,
                        .dwControlsAccepted = state == SERVICE_RUNNING ? SERVICE_ACCEPT_STOP | SERVICE_ACCEPT_SHUTDOWN : 0};
    SetServiceStatus(status, &s);
}

static DWORD WINAPI control(DWORD c, DWORD type, void *data, void *ctx)
{
    (void)type; (void)data; (void)ctx;
    if (c == SERVICE_CONTROL_STOP || c == SERVICE_CONTROL_SHUTDOWN) {
        report(SERVICE_STOP_PENDING);
        SetEvent(stop);
    }
    return NO_ERROR;
}

/* A copy of ourselves on the desktop that the monitor shows. It runs as the system, because only the system may see and
 * use the sign-in screen and password prompts, but without any of the system's special privileges. */
static HANDLE launch(DWORD session, const wchar_t *part)
{
    HANDLE mine, few = NULL, token = NULL;
    wchar_t exe[MAX_PATH], cmd[MAX_PATH + 16];
    STARTUPINFOW si = {.cb = sizeof si, .lpDesktop = L"winsta0\\default"};
    PROCESS_INFORMATION pi = {0};
    GetModuleFileNameW(NULL, exe, MAX_PATH);
    swprintf(cmd, sizeof cmd / sizeof *cmd, L"\"%ls\" %ls", exe, part);
    if (!OpenProcessToken(GetCurrentProcess(), TOKEN_DUPLICATE | TOKEN_QUERY | TOKEN_ASSIGN_PRIMARY | TOKEN_ADJUST_DEFAULT |
                          TOKEN_ADJUST_SESSIONID, &mine))
        return NULL;
    if (CreateRestrictedToken(mine, DISABLE_MAX_PRIVILEGE, 0, NULL, 0, NULL, 0, NULL, &few) &&
        DuplicateTokenEx(few, TOKEN_DUPLICATE | TOKEN_QUERY | TOKEN_ASSIGN_PRIMARY | TOKEN_ADJUST_DEFAULT | TOKEN_ADJUST_SESSIONID,
                         NULL, SecurityIdentification, TokenPrimary, &token) &&
        SetTokenInformation(token, TokenSessionId, &session, sizeof session))
        CreateProcessAsUserW(token, exe, cmd, NULL, NULL, FALSE, CREATE_NO_WINDOW, NULL, NULL, &si, &pi);
    CloseHandle(mine);
    if (few) CloseHandle(few);
    if (token) CloseHandle(token);
    if (pi.hThread) CloseHandle(pi.hThread);
    return pi.hProcess;
}

/* Whether somebody is signed in there, and then also who: *token has to be closed. token can be NULL. */
static BOOL person_in(DWORD session, HANDLE *token)
{
    HANDLE t = NULL;
    if (!WTSQueryUserToken(session, &t)) return FALSE;
    if (token) *token = t; else CloseHandle(t);
    return TRUE;
}

/* The same for the windows of the other computer's programs, but as the person who is signed in. Windows' taskbar runs as that person, and what a program says about its windows, such as the name by
 * which they are grouped, lies in that program's own memory. The taskbar may not look into a program of the system, so all programs shared one button. It is also safer: nobody can reach a program
 * of the system through these windows. One right of the system goes along (TokenUIAccess): this part also plays the other computer's mouse and keys here, and without it they would not reach the
 * windows of programs that run as administrator. Everything else that it loses is not needed here: it shows nothing on the sign-in screen, where the system's own copy does the work, see service_main().
 * The log is the system's. It goes along open, for adding to it only, and no other handle does. */
static HANDLE launch_as_person(DWORD session, const wchar_t *part)
{
    HANDLE person, more = NULL;
    wchar_t exe[MAX_PATH], cmd[MAX_PATH + 16], path[MAX_PATH] = L"", desktop[] = L"winsta0\\default";
    PROCESS_INFORMATION pi = {0};
    if (!person_in(session, &person)) return NULL;
    if (DuplicateTokenEx(person, MAXIMUM_ALLOWED, NULL, SecurityIdentification, TokenPrimary, &more)) {
        DWORD yes = 1;
        if (!SetTokenInformation(more, TokenUIAccess, &yes, sizeof yes)) note("The mouse and keys won't reach programs that run as administrator: error %lu.", GetLastError());
        CloseHandle(person);
        person = more;
    }
    GetModuleFileNameW(NULL, exe, MAX_PATH);
    swprintf(cmd, sizeof cmd / sizeof *cmd, L"\"%ls\" %ls", exe, part);
    log_path(path);
    SECURITY_ATTRIBUTES sa = {.nLength = sizeof sa, .bInheritHandle = TRUE};
    HANDLE log = CreateFileW(path, FILE_APPEND_DATA | SYNCHRONIZE, FILE_SHARE_READ | FILE_SHARE_WRITE, &sa, OPEN_ALWAYS, 0, NULL);
    STARTUPINFOEXW si = {.StartupInfo = {.cb = sizeof si, .lpDesktop = desktop}};
    SIZE_T size = 0;
    InitializeProcThreadAttributeList(NULL, 1, 0, &size);
    si.lpAttributeList = size ? HeapAlloc(GetProcessHeap(), 0, size) : NULL;
    BOOL lists = si.lpAttributeList && InitializeProcThreadAttributeList(si.lpAttributeList, 1, 0, &size);
    BOOL gives = lists && log != INVALID_HANDLE_VALUE && UpdateProcThreadAttribute(si.lpAttributeList, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST, &log, sizeof log, NULL, NULL);
    if (gives) {
        si.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
        si.StartupInfo.hStdError = log;
    }
    if (!CreateProcessAsUserW(person, exe, cmd, NULL, NULL, gives, CREATE_NO_WINDOW | (lists ? EXTENDED_STARTUPINFO_PRESENT : 0), NULL, NULL, &si.StartupInfo, &pi))
        note("Starting %ls as the person who is signed in: error %lu.", part, GetLastError());
    if (lists) DeleteProcThreadAttributeList(si.lpAttributeList);
    if (si.lpAttributeList) HeapFree(GetProcessHeap(), 0, si.lpAttributeList);
    if (log != INVALID_HANDLE_VALUE) CloseHandle(log);
    CloseHandle(person);
    if (pi.hThread) CloseHandle(pi.hThread);
    return pi.hProcess;
}

static void WINAPI service_main(DWORD argc, wchar_t **argv)
{
    (void)argc; (void)argv;
    status = RegisterServiceCtrlHandlerExW(SERVICE, control, NULL);
    stop = CreateEventW(NULL, TRUE, FALSE, NULL);
    report(SERVICE_RUNNING);
    wchar_t dir[MAX_PATH];
    target_dir(dir);
    if (only_drivers(dir)) {
        add_drivers(dir);
        add_put_tools(dir);
        leave(dir);
        report(SERVICE_STOPPED);
        return;
    }
    drop_old_helper();
    if (!finished()) {                              /* put in place while Windows was off: the rest is done now */
        SC_HANDLE m = OpenSCManagerW(NULL, NULL, SC_MANAGER_ALL_ACCESS), s = m ? OpenServiceW(m, SERVICE, SERVICE_ALL_ACCESS) : NULL;
        quiet = TRUE;
        if (s) {
            finish(m, s, dir);
            CloseServiceHandle(s);
        }
        if (m) CloseServiceHandle(m);
    }
    add_drivers(dir);
    /* On the side, because this can wait minutes for Windows Update, and the picture should not. */
    HANDLE tools = CreateThread(NULL, 0, add_put_tools, dir, 0, NULL);
    if (tools)
        CloseHandle(tools);
    static const wchar_t *parts[] = {L"run", L"stills", L"share", L"line", L"drives", L"show"};    /* the live picture, pictures of all monitors, mouse and keyboard, the line to another computer and the one for its use of the files here, monitors that are lent */
    enum { PARTS = sizeof parts / sizeof *parts, SHOW = PARTS - 1, DRIVES = PARTS - 2, LINE = PARTS - 3 };
    BOOL line = far_ready() && far_secret(), alone = far_alone();      /* see far.h. On a computer that is no VM, nothing but these three has any work */
    BOOL persons = FALSE;                           /* whether somebody was signed in when SHOW was started last */
    HANDLE child[PARTS] = {NULL};
    DWORD on = 0xffffffff;
    while (WaitForSingleObject(stop, 1000) == WAIT_TIMEOUT) {
        DWORD now = WTSGetActiveConsoleSessionId();
        BOOL person = now != 0xffffffff && person_in(now, NULL);
        for (int i = alone ? LINE : 0; i < PARTS; i++) {
            if ((i == LINE || i == DRIVES) && !line) continue;
            /* When somebody signs in or out, the part that belongs to that person starts again */
            if (child[i] && (now != on || (i == SHOW && person != persons) || WaitForSingleObject(child[i], 0) == WAIT_OBJECT_0)) {
                TerminateProcess(child[i], 0);
                CloseHandle(child[i]);
                child[i] = NULL;
            }
            if (!child[i] && now != 0xffffffff) {
                if (i == SHOW) persons = person;
                BOOL as_person = i == SHOW && person && (child[i] = launch_as_person(now, parts[i]));
                if (!child[i]) child[i] = launch(now, parts[i]);        /* everything works this way, too, only not the separate buttons */
                note("Starting %ls on session %lu%s: %s.", parts[i], now, as_person ? " as the person there" : "", child[i] ? "ok" : "failed");
            }
        }
        on = now;
    }
    for (int i = 0; i < PARTS; i++)
        if (child[i])
            TerminateProcess(child[i], 0);
    report(SERVICE_STOPPED);
}

/* ---- installing ---- */

static BOOL elevated(void)
{
    HANDLE t;
    TOKEN_ELEVATION e = {0};
    DWORD n;
    if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &t))
        return FALSE;
    GetTokenInformation(t, TokenElevation, &e, sizeof e, &n);
    CloseHandle(t);
    return e.TokenIsElevated;
}

/* Run Windows' own driver tool and add what it says to drivers.log. */
static DWORD pnputil(const wchar_t *dir, const wchar_t *args)
{
    wchar_t exe[MAX_PATH], cmd[MAX_PATH * 3], path[MAX_PATH];
    SECURITY_ATTRIBUTES sa = {.nLength = sizeof sa, .bInheritHandle = TRUE};
    PROCESS_INFORMATION pi;
    DWORD code = 1;
    GetSystemDirectoryW(exe, MAX_PATH - 20);
    wcscat(exe, L"\\pnputil.exe");
    swprintf(cmd, MAX_PATH * 3, L"\"%ls\" %ls", exe, args);
    swprintf(path, MAX_PATH, L"%ls\\drivers.log", dir);
    HANDLE log = CreateFileW(path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE, &sa, OPEN_ALWAYS, 0, NULL);
    STARTUPINFOW si = {.cb = sizeof si, .dwFlags = STARTF_USESTDHANDLES, .hStdOutput = log, .hStdError = log};
    if (CreateProcessW(exe, cmd, NULL, NULL, TRUE, CREATE_NO_WINDOW, NULL, NULL, &si, &pi)) {
        WaitForSingleObject(pi.hProcess, INFINITE);
        GetExitCodeProcess(pi.hProcess, &code);
        CloseHandle(pi.hProcess);
        CloseHandle(pi.hThread);
    } else
        code = GetLastError();
    if (log != INVALID_HANDLE_VALUE)
        CloseHandle(log);
    return code;
}

/* Delete a folder of folders of files, which is what the drivers come in. */
static void drop_folder(const wchar_t *folder, int depth)
{
    wchar_t path[MAX_PATH];
    WIN32_FIND_DATAW f;
    swprintf(path, MAX_PATH, L"%ls\\*", folder);
    HANDLE h = FindFirstFileW(path, &f);
    if (h != INVALID_HANDLE_VALUE) {
        do {
            if (!wcscmp(f.cFileName, L".") || !wcscmp(f.cFileName, L".."))
                continue;
            swprintf(path, MAX_PATH, L"%ls\\%ls", folder, f.cFileName);
            if (f.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT)
                continue;                           /* never follow a link out of here */
            if (!(f.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY))
                DeleteFileW(path);
            else if (depth)
                drop_folder(path, depth - 1);
        } while (FindNextFileW(h, &f));
        FindClose(h);
    }
    RemoveDirectoryW(folder);
}

static void halt(SC_HANDLE s)
{
    SERVICE_STATUS st;
    ControlService(s, SERVICE_CONTROL_STOP, &st);
    for (int i = 0; i < 50 && QueryServiceStatus(s, &st) && st.dwCurrentState != SERVICE_STOPPED; i++)
        Sleep(200);
}

static void set_text(const wchar_t *name, const wchar_t *v)
{
    RegSetKeyValueW(HKEY_LOCAL_MACHINE, UNINST, name, REG_SZ, v, (DWORD)((wcslen(v) + 1) * sizeof *v));
}

static void target_dir(wchar_t *dir)
{
    if (!GetEnvironmentVariableW(L"ProgramW6432", dir, MAX_PATH - 80))
        GetEnvironmentVariableW(L"ProgramFiles", dir, MAX_PATH - 80);
    wcscat(dir, L"\\Virt Menu Helper");
}

static BOOL finished(void)
{
    wchar_t v[40];
    DWORD n = sizeof v;
    return RegGetValueW(HKEY_LOCAL_MACHINE, UNINST, L"DisplayVersion", RRF_RT_REG_SZ, NULL, v, &n) == ERROR_SUCCESS &&
           !wcscmp(v, WIDE(HELPER_VERSION));
}

/* All Shot had a helper of its own before 1.2.0. Two would only be in each other's way. */
static void drop_old_helper(void)
{
    wchar_t dir[MAX_PATH], path[MAX_PATH];
    static const wchar_t *files[] = {L"allshot-helper.exe", L"helper.log"};
    SC_HANDLE m = OpenSCManagerW(NULL, NULL, SC_MANAGER_ALL_ACCESS), s = m ? OpenServiceW(m, OLD_SERVICE, SERVICE_ALL_ACCESS) : NULL;
    target_dir(dir);
    wcscpy(wcsrchr(dir, L'\\'), L"\\All Shot Helper");
    if (s) {
        halt(s);
        DeleteService(s);
        CloseServiceHandle(s);
    }
    if (s || GetFileAttributesW(dir) != INVALID_FILE_ATTRIBUTES) {     /* an antivirus may have taken only the program */
        for (int i = 0; i < 2; i++) {
            swprintf(path, MAX_PATH, L"%ls\\%ls", dir, files[i]);
            for (int tries = 0; tries < 10 && !DeleteFileW(path) && GetLastError() == ERROR_ACCESS_DENIED; tries++)
                Sleep(200);                         /* it takes a moment to end */
        }
        RemoveDirectoryW(dir);
        RegDeleteTreeW(HKEY_LOCAL_MACHINE, OLD_UNINST);
        note("Replaced the separate All Shot Helper.");
    }
    if (m) CloseServiceHandle(m);
}

/* Drivers that Virt Menu put next to us, such as Fedora's virtio drivers. Windows checks their signatures. */
static void add_drivers(const wchar_t *dir)
{
    wchar_t cmd[MAX_PATH * 2], folder[MAX_PATH];
    swprintf(folder, MAX_PATH, L"%ls\\drivers", dir);
    if (GetFileAttributesW(folder) == INVALID_FILE_ATTRIBUTES)
        return;
    note("Installing the drivers from Virt Menu.");
    swprintf(cmd, MAX_PATH, L"%ls\\replace", folder);
    if (GetFileAttributesW(cmd) != INVALID_FILE_ATTRIBUTES) {
        /* The older ones go in first, so that no device is ever without one. */
        swprintf(cmd, MAX_PATH * 2, L"/add-driver \"%ls\\*.inf\" /subdirs", folder);
        DWORD code = pnputil(dir, cmd);
        note("Adding the chosen version: result %lu.", code);
        if (!code || code == ERROR_SUCCESS_REBOOT_REQUIRED || code == ERROR_NO_MORE_ITEMS)
            drop_others(folder, dir);
    }
    swprintf(cmd, MAX_PATH * 2, L"/add-driver \"%ls\\*.inf\" /subdirs /install", folder);
    DWORD code = pnputil(dir, cmd);
    note("Installing the drivers: result %lu%s", code, code == ERROR_SUCCESS_REBOOT_REQUIRED ? ". Restart Windows to finish." :
         code && code != ERROR_NO_MORE_ITEMS ? ". See drivers.log in the helper's folder." : ".");
    drop_folder(folder, 1);                         /* Windows keeps its own copy */
}

static void note_line(const wchar_t *line)
{
    char text[600];
    if (WideCharToMultiByte(CP_UTF8, 0, line, -1, text, sizeof text, NULL, NULL))
        note("%s", text);
}

/* The guest agent and the SPICE tools, when Virt Menu put their installers next to us. This is for a disk that Virt Menu wrote to while
 * the VM was off, and for a running VM. The person who starts this program from the CD gets the window of tools.c instead. */
static DWORD WINAPI add_put_tools(void *dir)
{
    wchar_t folder[MAX_PATH];
    unsigned there = 0;
    static const struct { const wchar_t *file; unsigned part; } files[] = {{L"drivers", PART_DRIVERS}, {L"agent", PART_AGENT}, {L"spice", PART_SPICE}};
    for (int i = 0; i < 3; i++) {                   /* only what was put here. What is missing was left out on purpose */
        swprintf(folder, MAX_PATH, L"%ls\\tools\\%ls.msi", (wchar_t *)dir, files[i].file);
        if (GetFileAttributesW(folder) != INVALID_FILE_ATTRIBUTES)
            there |= files[i].part;
    }
    if (!there)
        return 0;
    add_tools(dir, there, dir, note_line);
    if (tools_restart)
        note("Restart Windows to finish.");
    swprintf(folder, MAX_PATH, L"%ls\\tools", (wchar_t *)dir);
    drop_folder(folder, 0);                         /* also after a failure, or it would be tried again at every start */
    return 0;
}

/* The number of a driver file's package, as in "07/22/2026,100.103.104.30200", and the name of its signature file. */
static BOOL about(const wchar_t *inf, wchar_t *cat, wchar_t *version)
{
    return GetPrivateProfileStringW(L"Version", L"CatalogFile", L"", cat, 80, inf) &&
           GetPrivateProfileStringW(L"Version", L"DriverVer", L"", version, 80, inf);
}

/* Windows prefers the newest driver it has. To go back, take out the other versions of the drivers in this folder. */
static void drop_others(const wchar_t *folder, const wchar_t *dir)
{
    wchar_t look[MAX_PATH], win[MAX_PATH], cat[80], version[80], cat2[80], version2[80], cmd[MAX_PATH * 2];
    WIN32_FIND_DATAW sub, inf, oem;
    GetWindowsDirectoryW(win, MAX_PATH - 40);
    swprintf(look, MAX_PATH, L"%ls\\*", folder);
    HANDLE a = FindFirstFileW(look, &sub);
    if (a == INVALID_HANDLE_VALUE)
        return;
    do {
        if (!(sub.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) || sub.cFileName[0] == '.')
            continue;
        swprintf(look, MAX_PATH, L"%ls\\%ls\\*.inf", folder, sub.cFileName);
        HANDLE b = FindFirstFileW(look, &inf);
        if (b == INVALID_HANDLE_VALUE)
            continue;
        FindClose(b);
        swprintf(look, MAX_PATH, L"%ls\\%ls\\%ls", folder, sub.cFileName, inf.cFileName);
        if (!about(look, cat, version))
            continue;
        swprintf(look, MAX_PATH, L"%ls\\INF\\oem*.inf", win);
        HANDLE c = FindFirstFileW(look, &oem);
        if (c == INVALID_HANDLE_VALUE)
            continue;
        do {
            swprintf(look, MAX_PATH, L"%ls\\INF\\%ls", win, oem.cFileName);
            if (!about(look, cat2, version2) || _wcsicmp(cat, cat2) || !_wcsicmp(version, version2))
                continue;
            swprintf(cmd, MAX_PATH * 2, L"/delete-driver %ls /uninstall /force", oem.cFileName);
            DWORD code = pnputil(dir, cmd);
            note("Taking out %ls %ls (%ls): result %lu.", cat, version2, oem.cFileName, code);
        } while (FindNextFileW(c, &oem));
        FindClose(c);
    } while (FindNextFileW(a, &sub));
    FindClose(a);
}

/* Did Virt Menu put us here only to bring drivers? */
static BOOL only_drivers(const wchar_t *dir)
{
    wchar_t path[MAX_PATH];
    swprintf(path, MAX_PATH, L"%ls\\once", dir);
    return GetFileAttributesW(path) != INVALID_FILE_ATTRIBUTES;
}

/* Then go again. drivers.log stays. */
static void leave(const wchar_t *dir)
{
    wchar_t path[MAX_PATH];
    static const wchar_t *files[] = {L"virtmenu-helper.exe", L"once"};
    SC_HANDLE m = OpenSCManagerW(NULL, NULL, SC_MANAGER_ALL_ACCESS), s = m ? OpenServiceW(m, SERVICE, SERVICE_ALL_ACCESS) : NULL;
    if (s) {
        DeleteService(s);
        CloseServiceHandle(s);
    }
    if (m) CloseServiceHandle(m);
    RegDeleteTreeW(HKEY_LOCAL_MACHINE, UNINST);
    for (int i = 0; i < 2; i++) {
        swprintf(path, MAX_PATH, L"%ls\\%ls", dir, files[i]);
        if (!DeleteFileW(path))
            MoveFileExW(path, NULL, MOVEFILE_DELAY_UNTIL_REBOOT);
    }
}

/* Everything besides the files and the service itself. */
static void finish(SC_HANDLE m, SC_HANDLE s, const wchar_t *dir)
{
    wchar_t cmd[MAX_PATH * 2];
    SC_HANDLE o = OpenServiceW(m, OTHER, SERVICE_ALL_ACCESS);
    if (o) {
        halt(o);
        if (ChangeServiceConfigW(o, SERVICE_NO_CHANGE, SERVICE_DEMAND_START, SERVICE_NO_CHANGE, NULL, NULL, NULL, NULL, NULL,
                                 NULL, NULL))
            set_text(L"OtherService", L"1");            /* put back on uninstall */
        CloseServiceHandle(o);
    }
    SC_ACTION again[] = {{SC_ACTION_RESTART, 2000}, {SC_ACTION_RESTART, 2000}, {SC_ACTION_RESTART, 10000}};
    SERVICE_FAILURE_ACTIONSW fa = {.dwResetPeriod = 60, .cActions = 3, .lpsaActions = again};
    ChangeServiceConfig2W(s, SERVICE_CONFIG_FAILURE_ACTIONS, &fa);
    set_text(L"DisplayIcon", L"imageres.dll,-109");
    set_text(L"InstallLocation", dir);
    swprintf(cmd, MAX_PATH * 2, L"\"%ls\\virtmenu-helper.exe\" uninstall", dir);
    set_text(L"UninstallString", cmd);
    set_text(L"DisplayName", TITLE);
    set_text(L"DisplayVersion", WIDE(HELPER_VERSION));
    set_text(L"Publisher", L"Virt Menu");
    ChangeServiceConfigW(s, SERVICE_NO_CHANGE, SERVICE_NO_CHANGE, SERVICE_NO_CHANGE, NULL, NULL, NULL, NULL, NULL, NULL, TITLE);
    SERVICE_DESCRIPTIONW about_us = {L"Shows this VM in the Virt Menu window of the computer that runs it and passes the mouse and keyboard "
                                     L"on, and takes pictures of its monitors when All Shot asks. Remove it under Installed apps."};
    ChangeServiceConfig2W(s, SERVICE_CONFIG_DESCRIPTION, &about_us);
}

static int install(void)
{
    wchar_t me[MAX_PATH], dir[MAX_PATH], exe[MAX_PATH], cmd[MAX_PATH * 2];
    GetModuleFileNameW(NULL, me, MAX_PATH);
    target_dir(dir);
    swprintf(exe, MAX_PATH, L"%ls\\virtmenu-helper.exe", dir);

    SC_HANDLE m = OpenSCManagerW(NULL, NULL, SC_MANAGER_ALL_ACCESS);
    if (!m)
        return say(L"Windows did not allow installing a service.", MB_ICONERROR);
    SC_HANDLE s = OpenServiceW(m, SERVICE, SERVICE_ALL_ACCESS);
    if (s)
        halt(s);
    drop_old_helper();
    CreateDirectoryW(dir, NULL);
    FILE *there = _wfopen(exe, L"rb");
    BOOL keep = s && newer_than_us(there);          /* the other program brought a newer one */
    if (there) fclose(there);
    BOOL copied = keep || !_wcsicmp(me, exe);
    for (int i = 0; i < 20 && !copied && !(copied = CopyFileW(me, exe, FALSE)); i++)
        Sleep(200);                                 /* the old one takes a moment to end */
    if (!copied)
        return say(L"The program could not be copied to Program Files.", MB_ICONERROR);
    SetFileAttributesW(exe, FILE_ATTRIBUTE_NORMAL);     /* discs mark everything read-only */
    swprintf(cmd, MAX_PATH * 2, L"\"%ls\" service", exe);
    if (!s)
        s = CreateServiceW(m, SERVICE, TITLE, SERVICE_ALL_ACCESS, SERVICE_WIN32_OWN_PROCESS, SERVICE_AUTO_START,
                           SERVICE_ERROR_NORMAL, cmd, NULL, NULL, NULL, NULL, NULL);
    if (!s)
        return say(L"The service could not be created.", MB_ICONERROR);
    if (!keep && !only_drivers(dir))
        finish(m, s, dir);
    if (!StartServiceW(s, 0, NULL) && GetLastError() != ERROR_SERVICE_ALREADY_RUNNING)
        return say(L"The service did not start.", MB_ICONERROR);
    say(L"Done. Virt Menu can now show this computer, and All Shot can take pictures of it.", MB_ICONINFORMATION);
    return 0;
}

static int uninstall(void)
{
    wchar_t dir[MAX_PATH], path[MAX_PATH];
    static const wchar_t *files[] = {L"virtmenu-helper.exe", L"helper.log", L"drivers.log", L"tools-drivers.log", L"tools-display.log",
                                     L"tools-agent.log", L"tools-spice.log", L"tools-usbshare.log"};
    SC_HANDLE m = OpenSCManagerW(NULL, NULL, SC_MANAGER_ALL_ACCESS), s = m ? OpenServiceW(m, SERVICE, SERVICE_ALL_ACCESS) : NULL;
    if (s) {
        halt(s);
        DeleteService(s);
    }
    if (RegGetValueW(HKEY_LOCAL_MACHINE, UNINST, L"OtherService", RRF_RT_REG_SZ, NULL, NULL, NULL) == ERROR_SUCCESS &&
        (s = OpenServiceW(m, OTHER, SERVICE_ALL_ACCESS)))
        ChangeServiceConfigW(s, SERVICE_NO_CHANGE, SERVICE_AUTO_START, SERVICE_NO_CHANGE, NULL, NULL, NULL, NULL, NULL, NULL, NULL);
    RegDeleteTreeW(HKEY_LOCAL_MACHINE, UNINST);
    target_dir(dir);
    for (size_t i = 0; i < sizeof files / sizeof *files; i++) {
        swprintf(path, MAX_PATH, L"%ls\\%ls", dir, files[i]);
        if (!DeleteFileW(path) && GetLastError() != ERROR_FILE_NOT_FOUND)     /* this very program is still running */
            MoveFileExW(path, NULL, MOVEFILE_DELAY_UNTIL_REBOOT);
    }
    if (!RemoveDirectoryW(dir))
        MoveFileExW(dir, NULL, MOVEFILE_DELAY_UNTIL_REBOOT);
    say(L"The helper is removed. Virt Menu cannot show this computer's graphics card now, and All Shot cannot take pictures of it.", MB_ICONINFORMATION);
    return 0;
}

/* For "far on": the helper as a service, or started anew so that it reads the new settings. */
static int far_put_in(void)
{
    SC_HANDLE m = OpenSCManagerW(NULL, NULL, SC_MANAGER_CONNECT), s = m ? OpenServiceW(m, SERVICE, SERVICE_QUERY_STATUS) : NULL;
    if (!s) far_mark_alone(1);
    else CloseServiceHandle(s);
    if (m) CloseServiceHandle(m);
    return install();
}

/* Installing what a person or a script chose. dir: the folder of this program, with "tools" in it on Virt Menu's CD. */
static int install_parts(const wchar_t *dir, unsigned parts)
{
    wchar_t logs[MAX_PATH];
    target_dir(logs);
    CreateDirectoryW(logs, NULL);                   /* only administrators may write there, unlike in a folder for temporary files */
    if (!parts) {                                   /* nothing named on the command line: ask */
        quiet = TRUE;                               /* one window is enough, so the message of install() goes into it */
        return ask_parts(install, what_was_said, dir, logs);
    }
    unsigned failed = add_tools(dir, parts & ~PART_HELPER, logs, note_line);
    if (parts & PART_HELPER && install())
        failed |= PART_HELPER;
    return failed ? 1 : tools_restart ? ERROR_SUCCESS_REBOOT_REQUIRED : 0;
}

int wmain(int argc, wchar_t **argv)
{
    const wchar_t *what = argc > 1 ? argv[1] : L"install";
    unsigned parts = 0;                             /* what "/parts:" names. Without it, a quiet installation is only the helper, as ever */
    BOOL wrong = FALSE;
    for (int i = 2; i < argc; i++)
        if (!_wcsicmp(argv[i], L"/quiet"))
            quiet = TRUE;
        else if (!_wcsnicmp(argv[i], L"/parts:", 7))
            wrong = !(parts = parts_in(argv[i] + 7));
    if (!wcscmp(what, L"service")) {
        SERVICE_TABLE_ENTRYW t[] = {{SERVICE, service_main}, {NULL, NULL}};
        return !StartServiceCtrlDispatcherW(t);
    }
    if (!wcscmp(what, L"run"))
        return run(argc > 2 ? argv[2] : NULL);
    if (!wcscmp(what, L"stills"))
        return run_stills();
    if (!wcscmp(what, L"show")) {
        STARTUPINFOW si = {.cb = sizeof si};
        GetStartupInfoW(&si);
        if (si.dwFlags & STARTF_USESTDHANDLES && si.hStdError && si.hStdError != INVALID_HANDLE_VALUE) log_given = si.hStdError;
        return run_show();
    }
    if (!wcscmp(what, L"share"))
        return run_share();
    if (!wcscmp(what, L"line") || !wcscmp(what, L"drives"))
        return run_line(*what == L'd');
    if (!wcscmp(what, L"far")) {                    /* only virtual-virtman calls it like this, through MeshCentral's agent, which has the system's rights */
        static char words[3][MAX_PATH * 2];
        const char *args[3];
        quiet = TRUE;
        for (int i = 0; i < 3; i++) args[i] = words[i];
        for (int i = 2; i < argc && i < 5; i++) WideCharToMultiByte(CP_ACP, 0, argv[i], -1, words[i - 2], sizeof words[0], NULL, NULL);
        return far_command(argc - 2, args, far_put_in, uninstall);
    }
    if (wrong || (wcscmp(what, L"install") && wcscmp(what, L"uninstall")))
        return say(L"Use: virtmenu-helper.exe [install | uninstall] [/quiet] [/parts:drivers,agent,spice,helper,usbshare]\n\n"
                   L"/parts:all installs everything. Without /parts, /quiet installs only Virt Menu's helper.", MB_ICONERROR);
    if (!elevated()) {
        wchar_t me[MAX_PATH], args[200] = L"";
        GetModuleFileNameW(NULL, me, MAX_PATH);
        swprintf(args, 200, L"%ls%ls", what, quiet ? L" /quiet" : L"");
        if (parts)                                  /* the bits again as words */
            swprintf(args + wcslen(args), 200 - wcslen(args), L" /parts:%ls%ls%ls%ls%ls", parts & PART_DRIVERS ? L"drivers," : L"",
                     parts & PART_AGENT ? L"agent," : L"", parts & PART_SPICE ? L"spice," : L"", parts & PART_HELPER ? L"helper," : L"",
                     parts & PART_USBSHARE ? L"usbshare" : L"");
        SHELLEXECUTEINFOW x = {.cbSize = sizeof x, .lpVerb = L"runas", .lpFile = me, .lpParameters = args, .nShow = SW_SHOW,
                               .fMask = SEE_MASK_NOCLOSEPROCESS};
        DWORD code = 1;
        if (!ShellExecuteExW(&x))
            return 1;                               /* the question about changes was answered with no */
        if (x.hProcess) {                           /* a script gets the result of the real installation */
            WaitForSingleObject(x.hProcess, INFINITE);
            GetExitCodeProcess(x.hProcess, &code);
            CloseHandle(x.hProcess);
        }
        return code;
    }
    if (!wcscmp(what, L"uninstall"))
        return uninstall();                         /* the drivers and agents stay. They have their own entries in Installed apps */
    far_mark_alone(0);                              /* somebody wants all of it */
    wchar_t here[MAX_PATH];
    GetModuleFileNameW(NULL, here, MAX_PATH);
    *wcsrchr(here, L'\\') = 0;
    if (parts || (!quiet && tools_here(here)))
        return install_parts(here, parts);
    return install();                               /* as it was before 2.12.0. All Shot's copy has no tools next to it, either */
}
