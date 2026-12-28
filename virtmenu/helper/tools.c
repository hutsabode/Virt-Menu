/* The jobs of Red Hat's virtio-win-guest-tools, in one installation together with our helper.
 *
 * That program is a wrapper around several Windows Installer packages. Ours runs the same packages, unchanged. They are not
 * rewritten here for two reasons: Windows only loads drivers that Microsoft has signed, and the guest agent has to speak exactly
 * what libvirt expects. The packages lie in a folder "tools" next to this program, which Virt Menu fills (tools_disc.py):
 *   drivers.msi   VirtIO disk, network, memory, input, display and shared folders, with their services
 *   display.msi   the driver for a QXL display, which older VMs have
 *   agent.msi     QEMU's guest agent: Virt Menu can run commands, copy files, and freeze the disks for a backup
 *   spice.msi     SPICE's agent: copy and paste, and a screen that follows the size of the window */
#include "tools.h"
#include <msi.h>
#include <msiquery.h>
#include <stdio.h>
#include "tools_ids.h"

BOOL tools_restart;

/* In the order of installation: the agents talk over a device that needs one of the drivers. */
static const struct { unsigned part; const wchar_t *file, *name; } PACKAGES[] = {
    {PART_DRIVERS, L"drivers", L"VirtIO drivers"},
    {PART_DRIVERS, L"display", L"QXL display driver"},
    {PART_AGENT, L"agent", L"Guest agent"},
    {PART_SPICE, L"spice", L"SPICE tools"},
};
enum { PACKAGES_N = sizeof PACKAGES / sizeof *PACKAGES };

static BOOL exists(const wchar_t *path)
{
    return GetFileAttributesW(path) != INVALID_FILE_ATTRIBUTES;
}

static void package_path(wchar_t *path, const wchar_t *dir, int i)
{
    swprintf(path, MAX_PATH, L"%ls\\tools\\%ls.msi", dir, PACKAGES[i].file);
}

BOOL tools_here(const wchar_t *dir)
{
    wchar_t path[MAX_PATH];
    for (int i = 0; i < PACKAGES_N; i++) {
        package_path(path, dir, i);
        if (exists(path))
            return TRUE;
    }
    return FALSE;
}

unsigned parts_in(const wchar_t *words)
{
    static const struct { const wchar_t *word; unsigned part; } names[] = {
        {L"drivers", PART_DRIVERS}, {L"agent", PART_AGENT}, {L"spice", PART_SPICE}, {L"helper", PART_HELPER}, {L"all", PART_ALL}};
    unsigned parts = 0;
    while (*words) {
        size_t n = wcscspn(words, L",");
        unsigned found = 0;
        for (size_t i = 0; i < sizeof names / sizeof *names; i++)
            if (n == wcslen(names[i].word) && !_wcsnicmp(words, names[i].word, n))
                found = names[i].part;
        if (!found && n)
            return 0;                               /* better nothing than something else than was asked for */
        parts |= found;
        words += n + (words[n] == ',');
    }
    return parts;
}

/* One property of a package, such as its version. */
static BOOL property(MSIHANDLE db, const wchar_t *name, wchar_t *value, DWORD size)
{
    wchar_t query[120];
    MSIHANDLE view = 0, record = 0;
    BOOL ok;
    swprintf(query, 120, L"SELECT `Value` FROM `Property` WHERE `Property`='%ls'", name);
    ok = !MsiDatabaseOpenViewW(db, query, &view) && !MsiViewExecute(view, 0) && !MsiViewFetch(view, &record) &&
         !MsiRecordGetStringW(record, 1, value, &size);
    if (record) MsiCloseHandle(record);
    if (view) MsiCloseHandle(view);
    return ok;
}

/* The first three numbers of a version. Windows Installer ignores a fourth one, so this does too. */
static unsigned long long number(const wchar_t *version)
{
    unsigned a = 0, b = 0, c = 0;
    swscanf(version, L"%u.%u.%u", &a, &b, &c);
    return (unsigned long long)a << 40 | (unsigned long long)b << 20 | c;
}

/* Is this package, or a newer one of its kind, in Windows already? have: its version. Red Hat's own guest tools install the same
 * packages, so theirs are found too. Without this question, Windows Installer would call a newer one an error. */
static BOOL present(const wchar_t *msi, wchar_t *have, DWORD size)
{
    MSIHANDLE db;
    wchar_t family[40] = L"", version[40] = L"", product[40];
    BOOL enough = FALSE;
    if (MsiOpenDatabaseW(msi, MSIDBOPEN_READONLY, &db))
        return FALSE;                               /* a damaged file: the installation itself says what is wrong */
    if (property(db, L"UpgradeCode", family, 40) && property(db, L"ProductVersion", version, 40))
        for (DWORD i = 0; !enough && !MsiEnumRelatedProductsW(family, 0, i, product); i++) {
            DWORD n = size;
            enough = !MsiGetProductInfoW(product, L"VersionString", have, &n) && number(have) >= number(version);
        }
    MsiCloseHandle(db);
    return enough;
}

/* Run Windows Installer without its own windows. It never restarts Windows by itself: that is the person's decision. */
static DWORD msiexec(const wchar_t *msi, const wchar_t *log)
{
    wchar_t exe[MAX_PATH], cmd[MAX_PATH * 4];
    STARTUPINFOW si = {.cb = sizeof si};
    PROCESS_INFORMATION pi;
    DWORD code;
    GetSystemDirectoryW(exe, MAX_PATH - 20);
    wcscat(exe, L"\\msiexec.exe");
    swprintf(cmd, MAX_PATH * 4, L"\"%ls\" /i \"%ls\" /qn /norestart /liwe \"%ls\"", exe, msi, log);
    if (!CreateProcessW(exe, cmd, NULL, NULL, FALSE, CREATE_NO_WINDOW, NULL, NULL, &si, &pi))
        return GetLastError();
    WaitForSingleObject(pi.hProcess, INFINITE);
    GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hProcess);
    CloseHandle(pi.hThread);
    return code;
}

/* Install the chosen parts from dir\tools. One that fails does not stop the others. logs: the folder for Windows Installer's reports. */
unsigned add_tools(const wchar_t *dir, unsigned parts, const wchar_t *logs, tell_fn tell)
{
    wchar_t path[MAX_PATH], log[MAX_PATH], line[MAX_PATH + 200], have[40];
    unsigned failed = 0;
    for (int i = 0; i < PACKAGES_N; i++) {
        if (!(parts & PACKAGES[i].part))
            continue;
        package_path(path, dir, i);
        if (!exists(path)) {
            if (!wcscmp(PACKAGES[i].file, L"display"))
                continue;                           /* an extra. The part itself is reported by its main package */
            swprintf(line, MAX_PATH + 200, L"%ls: not on this CD. Install virtmenu-drivers on the computer that runs this VM, then insert the CD again.", PACKAGES[i].name);
            tell(line);
            failed |= PACKAGES[i].part;
            continue;
        }
        if (present(path, have, 40)) {
            swprintf(line, MAX_PATH + 200, L"%ls: there already, version %ls.", PACKAGES[i].name, have);
            tell(line);
            continue;
        }
        swprintf(line, MAX_PATH + 200, L"%ls: installing\x2026", PACKAGES[i].name);
        tell(line);
        swprintf(log, MAX_PATH, L"%ls\\tools-%ls.log", logs, PACKAGES[i].file);
        DWORD code = msiexec(path, log);
        /* Only one installation can run at a time, and Windows Update may be at it right after a start. Wait for up to five minutes. */
        for (int tries = 0; code == ERROR_INSTALL_ALREADY_RUNNING && tries < 30; tries++) {
            if (!tries) tell(L"Another installation is running in Windows. Waiting for it\x2026");
            Sleep(10000);
            code = msiexec(path, log);
        }
        if (code == ERROR_SUCCESS_REBOOT_REQUIRED || code == ERROR_SUCCESS_REBOOT_INITIATED)
            tools_restart = TRUE;
        else if (code) {
            failed |= PACKAGES[i].part;
            swprintf(line, MAX_PATH + 200, L"%ls: failed, error %lu. Details: %ls", PACKAGES[i].name, code, log);
            tell(line);
            continue;
        }
        swprintf(line, MAX_PATH + 200, L"%ls: installed.", PACKAGES[i].name);
        tell(line);
    }
    return failed;
}

/* ---- the window with the choice ---- */

static struct { HWND box; unsigned parts; int (*helper)(void); const wchar_t *(*why)(void); const wchar_t *dir, *logs; BOOL busy; int result; } w;

/* Called by the thread that installs. Only the window's own thread may change it, and SendMessage goes there. */
static void show_line(const wchar_t *line)
{
    HWND text = GetDlgItem(w.box, ID_TEXT);
    int end = (int)SendMessageW(text, WM_GETTEXTLENGTH, 0, 0);
    SendMessageW(text, EM_SETSEL, end, end);
    SendMessageW(text, EM_REPLACESEL, FALSE, (LPARAM)line);
    SendMessageW(text, EM_REPLACESEL, FALSE, (LPARAM)L"\r\n");
}

static DWORD WINAPI work(void *unused)
{
    unsigned failed = add_tools(w.dir, w.parts & ~PART_HELPER, w.logs, show_line);
    (void)unused;
    /* Our helper comes last. It works without the others, and with the network driver in place it finds its private network at once. */
    if (w.parts & PART_HELPER) {
        show_line(L"Virt Menu's helper: installing\x2026");
        if (w.helper()) {
            failed |= PART_HELPER;
            show_line(w.why());
        } else
            show_line(L"Virt Menu's helper: installed.");
    }
    show_line(failed ? L"\r\nFinished, but not everything worked. See above." : L"\r\nFinished.");
    if (tools_restart)
        show_line(L"Restart Windows when it suits you. Some of it only works after that.");
    w.result = failed != 0;
    PostMessageW(w.box, WM_APP, 0, 0);
    return 0;
}

static const struct { int id; unsigned part; } BOXES[] = {
    {ID_DRIVERS, PART_DRIVERS}, {ID_AGENT, PART_AGENT}, {ID_SPICE, PART_SPICE}, {ID_HELPER, PART_HELPER}};

static INT_PTR CALLBACK dialog(HWND box, UINT message, WPARAM wp, LPARAM lp)
{
    (void)lp;
    switch (message) {
    case WM_INITDIALOG:
        w.box = box;
        for (int i = 0; i < 4; i++)
            CheckDlgButton(box, BOXES[i].id, BST_CHECKED);
        SendMessageW(box, WM_SETICON, ICON_BIG, (LPARAM)LoadIconW(GetModuleHandleW(NULL), MAKEINTRESOURCEW(1)));
        return TRUE;
    case WM_APP:                                    /* finished. The person may choose something else and go again */
        w.busy = FALSE;
        SetDlgItemTextW(box, IDCANCEL, L"Close");
        SendMessageW(box, WM_NEXTDLGCTL, (WPARAM)GetDlgItem(box, IDCANCEL), TRUE);
        return TRUE;
    case WM_COMMAND:
        if (LOWORD(wp) == IDOK && !w.busy) {
            w.parts = 0;
            for (int i = 0; i < 4; i++)
                if (IsDlgButtonChecked(box, BOXES[i].id) == BST_CHECKED)
                    w.parts |= BOXES[i].part;
            SetDlgItemTextW(box, ID_TEXT, L"");
            if (!w.parts) {
                show_line(L"Nothing is ticked, so nothing was installed.");
                return TRUE;
            }
            w.busy = TRUE;
            HANDLE t = CreateThread(NULL, 0, work, NULL, 0, NULL);
            if (t)
                CloseHandle(t);
            else {
                w.busy = FALSE;
                show_line(L"Windows could not start the installation.");
            }
            return TRUE;
        }
        if (LOWORD(wp) == IDCANCEL) {
            /* Leaving in the middle is allowed. Windows Installer finishes the package that it is at, and the rest is not begun. */
            if (w.busy && MessageBoxW(box, L"The installation is still running. If you close this window now, the part that is being installed is finished, and the parts after it are left out.\n\nClose it?",
                                      L"Virt Menu", MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2) != IDYES)
                return TRUE;
            EndDialog(box, w.result);
            return TRUE;
        }
    }
    return FALSE;
}

/* helper: installs our own service, why: what it said when that failed. dir: where the folder "tools" is. */
int ask_parts(int (*helper)(void), const wchar_t *(*why)(void), const wchar_t *dir, const wchar_t *logs)
{
    w.helper = helper;
    w.why = why;
    w.dir = dir;
    w.logs = logs;
    w.result = 1;                                   /* closed without installing anything */
    return (int)DialogBoxParamW(GetModuleHandleW(NULL), MAKEINTRESOURCEW(ID_WINDOW), NULL, dialog, 0);
}
