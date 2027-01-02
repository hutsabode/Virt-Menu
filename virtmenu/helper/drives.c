/* Lets the programs of another computer use the files of this one, so that a file manager whose window is shown here has the files of both computers.
 *
 * The program still runs on the other computer. So this part gives out the files here over a line of its own, and sshfs makes a folder of them there. What is spoken is SFTP, version 3 (the
 * document draft-ietf-secsh-filexfer-02), with a few of OpenSSH's extensions. OpenSSH's own server can't be used: most computers don't have it, and Windows' differs.
 *
 * Who may do what:
 *   - It runs as the person who is signed in here, and can do what that person could, no more. It refuses to start with the system's rights.
 *   - The line comes from far.c: encrypted, and only from the one computer that this one was connected to.
 *   - DRIVES_LOOK is kept here and not only at the other end: everything that would change something is refused, see may_change().
 *   - As long as the files can be used, a bar here says so, and its button ends it. If virtual-virtman says so, the person here is asked before, and only a yes counts.
 *
 * The folder begins with a list of places that is not on any disk: "Home", and then in Windows each drive ("C:"), and in Linux "Computer" for everything and each other disk by its name.
 * Links are the dangerous part. The other computer must see them as links: if it took one for a folder, deleting a folder there would also delete what its links lead to. But a link's text
 * counts on the computer that reads it, so "/home" would lead to the other computer's own /home. So each is given out as a way through the list of places, see link_text().
 *
 * One thread answers one question after the other. That is enough, because sshfs asks for many pieces at a time without waiting. */
#ifdef _WIN32
#include <winsock2.h>
#include <windows.h>
#include <winioctl.h>
#include <wchar.h>
typedef SOCKET sock;
#define BAD INVALID_SOCKET
#define nap(ms) Sleep(ms)
static CRITICAL_SECTION own;
#define LOCKED EnterCriticalSection(&own)
#define UNLOCKED LeaveCriticalSection(&own)
#define now_ms() ((long long)GetTickCount64())
#else
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <unistd.h>
typedef int sock;
#define BAD (-1)
#define closesocket close
#define nap(ms) usleep((ms) * 1000)
static pthread_mutex_t own = PTHREAD_MUTEX_INITIALIZER;
#define LOCKED pthread_mutex_lock(&own)
#define UNLOCKED pthread_mutex_unlock(&own)
static long long now_ms(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000LL + t.tv_nsec / 1000000;
}
#endif
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "show.h"
#include "far.h"
#include "drives.h"

#define PATIENCE 60000                              /* ms that the question stands there. No answer is a no */

/* ---- what is wanted, and what the person here says ---- */

static int can;
/* All of these under the lock */
static uint32_t wanted, number;                     /* DRIVES_*, and the number of the wish */
static int must_ask, allowed, no;                   /* allowed: up to which level the person here has agreed since they signed in. no: DRIVES_IS_* when they don't want it */
static int asking, served;                          /* the question is to be seen. The line is up */
static sock line = BAD;                             /* to the other computer, or to the part "drives", which waits for it */
static struct { struct drives_head head; uint32_t *pixels; } picture[3];        /* by DRIVES_BAR and DRIVES_QUESTION */
static uint32_t pictures;                           /* goes up with each change of them */

int drives_can(void) { return can; }

static void say(uint32_t state) { show_drives(state, number << 8 | wanted); }

/* Ends the line that there is. The thread that works with it notices, closes it, and looks what is wanted now. Call it locked. */
static void cut(void) { if (line != BAD) shutdown(line, 2); }

static int take_picture(int which, const uint8_t **from, size_t *left)
{
    struct drives_head h;
    if (*left < sizeof h) return 0;
    memcpy(&h, *from, sizeof h);
    if (h.w < 16 || h.h < 8 || h.w > DRIVES_WIDEST || h.h > DRIVES_HIGHEST || *left - sizeof h < (size_t)h.w * h.h * 4) return 0;
    for (int i = 0; i < 2; i++) if (h.button[i].x > h.w || h.button[i].w > h.w - h.button[i].x || h.button[i].y > h.h || h.button[i].h > h.h - h.button[i].y) return 0;
    if (!h.button[0].w || (which == DRIVES_QUESTION && !h.button[1].w)) return 0;       /* nothing is shown that can't be ended or refused */
    size_t size = (size_t)h.w * h.h * 4;
    uint32_t *copy = malloc(size);
    if (!copy) return 0;
    memcpy(copy, *from + sizeof h, size);
    free(picture[which].pixels);
    picture[which].pixels = copy;
    picture[which].head = h;
    pictures++;
    *from += sizeof h + size;
    *left -= sizeof h + size;
    return 1;
}

int drives_want(uint32_t level, uint32_t how, const uint8_t *data, size_t size)
{
    int ok = level <= DRIVES_CHANGE, ask = how & DRIVES_ASK;
    if (!can) return ok;
    LOCKED;
    if (ok && level) ok = take_picture(DRIVES_BAR, &data, &size) && (!ask || take_picture(DRIVES_QUESTION, &data, &size));
    if (ok) {
        number = how >> 8;
        if (how & DRIVES_ANEW) no = 0, allowed = 0;
        if (level != wanted) cut();
        wanted = level;
        must_ask = ask;
        if (!wanted) say(DRIVES_IS_OFF);
        else if (no) say((uint32_t)no);
        else if (served) say(DRIVES_IS_READY);
    }
    UNLOCKED;
    return ok && !size;
}

/* ---- what is seen ---- */

int drives_see(struct drives_seen *now)
{
    LOCKED;
    int kind = asking ? DRIVES_QUESTION : served ? DRIVES_BAR : DRIVES_NOTHING, changed = kind != now->kind || (kind && now->count != pictures);
    if (changed) {
        free(now->pixels);
        now->pixels = NULL;
        now->kind = kind;
        now->count = pictures;
        if (kind) {
            size_t size = (size_t)picture[kind].head.w * picture[kind].head.h * 4;
            now->head = picture[kind].head;
            if ((now->pixels = malloc(size))) memcpy(now->pixels, picture[kind].pixels, size);
            else now->kind = DRIVES_NOTHING;
        }
    }
    UNLOCKED;
    return changed;
}

int drives_button(const struct drives_seen *s, int x, int y)
{
    for (int i = 0; i < 2 && s->kind && x >= 0 && y >= 0; i++)
        if ((uint32_t)x - s->head.button[i].x < s->head.button[i].w && (uint32_t)y - s->head.button[i].y < s->head.button[i].h) return i;
    return -1;
}

void drives_click(const struct drives_seen *s, int x, int y)
{
    int b = drives_button(s, x, y);
    LOCKED;
    if (b == 0 && s->kind == DRIVES_BAR && served) {
        no = DRIVES_IS_STOPPED;
        allowed = 0;
        say(DRIVES_IS_STOPPED);
        cut();
        note("Files: the person here ended it.");
    } else if (b >= 0 && s->kind == DRIVES_QUESTION && asking && s->count == pictures) {       /* the question that was read, and not one that came in its place a moment ago */
        if (!b) allowed = (int)wanted; else no = DRIVES_IS_REFUSED;
        asking = 0;
    }
    UNLOCKED;
}

void drives_place(const struct drives_seen *s, int *x, int *y)
{
    struct place all[SHOWS];
    int n = show_places(all, SHOWS), at = 0;
    for (int i = 0; i < n; i++) if (all[i].main) at = i;
    if (!n) { *x = *y = 0; return; }
    *x = all[at].x + (all[at].w - (int)s->head.w) / 2;
    /* The bar goes below the one of far.h, which is at the very top when windows are there, too */
    *y = all[at].y + (s->kind == DRIVES_BAR ? 44 : (all[at].h - (int)s->head.h) / 3);
}

/* ---- the files: what both systems have in common ---- */

enum { OK, END, MISSING, DENIED, FAILED, BROKEN, UNKNOWN = 8 };                            /* SFTP's numbers for how it went */
enum { BY_SIZE = 1, BY_OWNER = 2, BY_MODE = 4, BY_TIME = 8 };                                /* and for what is said about a file */
enum { TO_READ = 1, TO_WRITE = 2, TO_APPEND = 4, TO_CREATE = 8, TO_EMPTY = 16, NEW_ONLY = 32 };   /* and for how it is opened */
#define FOLDER 0040000
#define FILE_ 0100000
#define LINK 0120000
#define LONGEST 4096                                /* of a path, in bytes */
#define PIECE (256 << 10)                           /* most bytes of a file in one message */
#define OPEN 1024                                   /* files and folders that are open at the same time */

struct about { uint32_t has; uint64_t size; uint32_t uid, gid, mode, seen, changed; };

/* One place in the list with which the folder begins: its name there, and where it is on this computer. */
struct spot { char name[130]; char at[LONGEST]; };
#define SPOTS 64
static struct spot spot[SPOTS];
static int spots;

static uint32_t level;                              /* of the line that is up now. Only its own thread reads it */
static int may_change(void) { return level == DRIVES_CHANGE; }

/* Where something is. kind: the list itself, a place in it, or something below a place. */
enum { NOWHERE, LIST, SPOT, BELOW };
#ifdef _WIN32
typedef wchar_t letter;
#else
typedef char letter;
#endif
struct where { int kind; letter path[LONGEST + 300]; };

#define OPEN_FILE 1
#define OPEN_FOLDER 2
struct open {
    int kind, writes, next;                         /* next: in the list of places */
#ifdef _WIN32
    HANDLE h;
    WIN32_FIND_DATAW found;
    int ready;                                      /* found has one that was not given out yet */
#else
    int fd;
    DIR *d;
    char path[LONGEST];                             /* as the other computer says it, for the links in it */
#endif
};
static struct open *opened[OPEN];

static int find(const char *path, struct where *to);          /* returns OK or what is wrong */
static int look(const struct where *w, int follow, struct about *a);
static int change(const struct where *w, struct open *o, const struct about *a);
static int open_file(const struct where *w, uint32_t how, const struct about *a, struct open *o);
static int open_folder(const struct where *w, struct open *o);
static int next_in(struct open *o, char *name, size_t room, struct about *a);      /* OK, or END after the last one */
static void shut(struct open *o);
static int get_piece(struct open *o, uint64_t at, uint8_t *to, uint32_t *n);        /* n: how many are wanted, and then how many there were */
static int put_piece(struct open *o, uint64_t at, const uint8_t *from, uint32_t n);
static int put_down(struct open *o);                /* until it is on the disk and not only on its way */
static int drop_file(const struct where *w);
static int drop_folder(const struct where *w);
static int make_folder(const struct where *w, const struct about *a);
static int rename_it(const struct where *from, const struct where *to, int over);
static int make_link(const char *text, const struct where *at);
static int link_text(const char *path, const struct where *w, char *to, size_t room);
static int room_at(const struct where *w, uint64_t all[11]);
static void list_spots(void);

/* The list itself is a folder that can't be changed. The places in it are folders, whatever is behind them: a drive can be without a disc. */
static uint32_t since;                              /* when the line came up, as the time of these folders */
static void about_spot(struct about *a, int kind) { *a = (struct about){.has = BY_SIZE | BY_OWNER | BY_MODE | BY_TIME, .mode = FOLDER | (kind == LIST ? 0555 : 0755), .seen = since, .changed = since}; }

/* Splits "/Home/Music/a.mp3" into the number of a place and what comes after it, "/Music/a.mp3" or "". Returns -1 for the list, and -2 when there is no such place, or when the path has something
 * in it that could lead out of it. sshfs never asks for that. */
static int split_path(const char *path, const char **rest)
{
    while (*path == '/') path++;
    if (!*path || !strcmp(path, ".")) return -1;
    size_t n = strcspn(path, "/");
    for (const char *p = path; *p;) {
        size_t k = strcspn(p, "/");
        if (!k || (k == 1 && *p == '.') || (k == 2 && p[0] == '.' && p[1] == '.')) return -2;
        p += k;
        if (*p && !*++p) return -2;                 /* an empty name at the end */
    }
    for (int i = 0; i < spots; i++) if (strlen(spot[i].name) == n && !memcmp(spot[i].name, path, n)) { *rest = path + n; return i; }
    return -2;
}

/* Something that is at "real" on this computer, as a way from the place "path" in the folder: "../../Computer/real". */
static int way_to(const char *path, const char *name, const char *real, char *to, size_t room)
{
    size_t n = 0;
    for (const char *p = path; *p; p++) {           /* one step up for each folder above the link */
        if (*p != '/' || p == path) continue;
        if (n + 4 > room) return FAILED;
        memcpy(to + n, "../", 3);
        n += 3;
    }
    return (size_t)snprintf(to + n, room - n, "%s%s", name, real) < room - n ? OK : FAILED;
}

#ifndef _WIN32
/* ---- the files: Linux ---- */

static int wrong(void)
{
    return errno == ENOENT || errno == ENOTDIR ? MISSING : errno == EACCES || errno == EPERM || errno == EROFS ? DENIED : FAILED;
}

static void add_spot(const char *name, const char *at)
{
    char own_name[sizeof spot->name];
    if (spots == SPOTS || strlen(at) >= sizeof spot->at) return;
    snprintf(own_name, sizeof own_name, "%.110s", *name ? name : "disk");
    for (int again = 2, i = 0; i < spots; i++) if (!strcmp(spot[i].name, own_name)) {       /* two disks with one name */
        snprintf(own_name, sizeof own_name, "%.110s (%d)", name, again++);
        i = -1;
    }
    strcpy(spot[spots].name, own_name);
    strcpy(spot[spots++].at, at);
}

/* The kernel writes a space in a path as \040, and so on. */
static void unescape(char *s)
{
    char *to = s;
    for (; *s; s++) {
        if (s[0] == '\\' && s[1] >= '0' && s[1] <= '3' && s[2] >= '0' && s[2] <= '7' && s[3] >= '0' && s[3] <= '7') {
            *to++ = (char)((s[1] - '0') << 6 | (s[2] - '0') << 3 | (s[3] - '0'));
            s += 3;
        } else *to++ = *s;
    }
    *to = 0;
}

static void list_spots(void)
{
    static long long read_at;
    static char row[3 * LONGEST];
    if (spots && now_ms() - read_at < 3000) return;         /* a stick that was plugged in shows up a moment later */
    read_at = now_ms();
    spots = 0;
    const char *home = getenv("HOME");
    if (home && *home == '/' && home[1]) add_spot("Home", home);
    add_spot("Computer", "");
    FILE *f = fopen("/proc/self/mounts", "r");
    while (f && fgets(row, sizeof row, f)) {
        char *save = NULL, *from = strtok_r(row, " ", &save), *at = strtok_r(NULL, " ", &save), *kind = strtok_r(NULL, " ", &save);
        if (!kind || strncmp(from, "/dev/", 5) || !strncmp(from, "/dev/loop", 9) || !strcmp(kind, "squashfs") || strncmp(kind, "fuse.", 5) == 0) continue;
        unescape(at);
        /* Disks of the person's, and not the parts that the system itself is made of */
        if (strncmp(at, "/media/", 7) && strncmp(at, "/run/media/", 11) && strncmp(at, "/mnt", 4) && (strchr(at + 1, '/') || !strcmp(at, "/") || !strcmp(at, "/boot") || !strcmp(at, "/home") ||
            !strcmp(at, "/usr") || !strcmp(at, "/var") || !strcmp(at, "/tmp") || !strcmp(at, "/etc") || !strcmp(at, "/opt"))) continue;
        add_spot(strrchr(at, '/') + 1, at);
    }
    if (f) fclose(f);
}

static int find(const char *path, struct where *to)
{
    const char *rest = "";
    list_spots();
    int i = split_path(path, &rest);
    *to->path = 0;
    to->kind = i == -1 ? LIST : i < 0 ? NOWHERE : *rest ? BELOW : SPOT;
    if (i == -2) return MISSING;
    if (i >= 0 && (size_t)snprintf(to->path, sizeof to->path, "%s%s", spot[i].at, *rest || *spot[i].at ? rest : "/") >= sizeof to->path) return FAILED;
    return OK;
}

static void tell_about(const struct stat *s, struct about *a)
{
    *a = (struct about){BY_SIZE | BY_OWNER | BY_MODE | BY_TIME, (uint64_t)s->st_size, s->st_uid, s->st_gid, s->st_mode, (uint32_t)s->st_atime, (uint32_t)s->st_mtime};
}

static int look(const struct where *w, int follow, struct about *a)
{
    struct stat s;
    if (w->kind == LIST) { about_spot(a, LIST); return OK; }
    if (follow || w->kind == SPOT ? stat(w->path, &s) : lstat(w->path, &s)) return wrong();
    tell_about(&s, a);
    return OK;
}

static int change(const struct where *w, struct open *o, const struct about *a)
{
    struct timespec t[2] = {{a->seen, 0}, {a->changed, 0}};
    int r = OK;
    if (a->has & BY_SIZE && (o ? ftruncate(o->fd, (off_t)a->size) : truncate(w->path, (off_t)a->size))) r = wrong();
    if (a->has & BY_MODE && (o ? fchmod(o->fd, a->mode & 07777) : chmod(w->path, a->mode & 07777))) r = wrong();
    if (a->has & BY_TIME && (o ? futimens(o->fd, t) : utimensat(AT_FDCWD, w->path, t, AT_SYMLINK_NOFOLLOW))) r = wrong();
    return r;                                       /* the owner stays: the numbers of the other computer's people mean nothing here */
}

static int open_file(const struct where *w, uint32_t how, const struct about *a, struct open *o)
{
    struct stat s;
    /* Only files. Opening some devices does something by itself, and a pipe would hold up everything */
    if (!stat(w->path, &s) && !S_ISREG(s.st_mode)) return FAILED;
    int flags = (how & TO_WRITE ? how & TO_READ ? O_RDWR : O_WRONLY : O_RDONLY) | (how & TO_CREATE ? O_CREAT : 0) | (how & TO_EMPTY ? O_TRUNC : 0) | (how & NEW_ONLY ? O_EXCL : 0);
    o->fd = open(w->path, flags | O_CLOEXEC | O_NONBLOCK | O_NOCTTY, a->has & BY_MODE ? a->mode & 07777 : 0666);
    if (o->fd < 0) return wrong();
    if (fstat(o->fd, &s) || !S_ISREG(s.st_mode)) { close(o->fd); return FAILED; }
    return OK;
}

static int open_folder(const struct where *w, struct open *o)
{
    if (w->kind != LIST && !(o->d = opendir(w->path))) return wrong();
    return OK;
}

static int next_in(struct open *o, char *name, size_t room, struct about *a)
{
    if (!o->d) {
        if (o->next >= spots) return END;
        snprintf(name, room, "%s", spot[o->next++].name);
        about_spot(a, SPOT);
        return OK;
    }
    for (struct dirent *e; (e = readdir(o->d));) {
        struct stat s;
        if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..") || strlen(e->d_name) >= room) continue;
        strcpy(name, e->d_name);
        if (fstatat(dirfd(o->d), e->d_name, &s, AT_SYMLINK_NOFOLLOW)) *a = (struct about){0};       /* gone meanwhile, or not for this person */
        else tell_about(&s, a);
        return OK;
    }
    return END;
}

static void shut(struct open *o)
{
    if (o->d) closedir(o->d);
    else if (o->kind == OPEN_FILE) close(o->fd);
}

static int get_piece(struct open *o, uint64_t at, uint8_t *to, uint32_t *n)
{
    uint32_t got = 0;
    while (got < *n) {
        ssize_t r = pread(o->fd, to + got, *n - got, (off_t)(at + got));
        if (r < 0 && errno == EINTR) continue;
        if (r < 0 && !got) return wrong();
        if (r <= 0) break;
        got += (uint32_t)r;
    }
    *n = got;
    return got ? OK : END;
}

static int put_piece(struct open *o, uint64_t at, const uint8_t *from, uint32_t n)
{
    while (n) {
        ssize_t r = pwrite(o->fd, from, n, (off_t)at);
        if (r < 0 && errno == EINTR) continue;
        if (r <= 0) return wrong();
        from += r, at += (uint64_t)r, n -= (uint32_t)r;
    }
    return OK;
}

static int put_down(struct open *o) { return fsync(o->fd) ? wrong() : OK; }
static int drop_file(const struct where *w) { return unlink(w->path) ? wrong() : OK; }
static int drop_folder(const struct where *w) { return rmdir(w->path) ? wrong() : OK; }
static int make_folder(const struct where *w, const struct about *a) { return mkdir(w->path, a->has & BY_MODE ? a->mode & 07777 : 0777) ? wrong() : OK; }

static int rename_it(const struct where *from, const struct where *to, int over)
{
    struct stat s;
    if (!over && !lstat(to->path, &s)) return FAILED;
    if (!rename(from->path, to->path)) return OK;
    return errno == EXDEV ? FAILED : wrong();       /* to another disk: FAILED makes the program there copy it, see far_drives.py */
}

static int make_link(const char *text, const struct where *at) { return symlink(text, at->path) ? wrong() : OK; }

static int link_text(const char *path, const struct where *w, char *to, size_t room)
{
    static char text[LONGEST], real[2 * LONGEST + 400];
    if (w->kind != BELOW) return FAILED;
    ssize_t n = readlink(w->path, text, sizeof text - 1);
    if (n < 0) return wrong();
    text[n] = 0;
    if (*text == '/') return way_to(path, "Computer", text, to, room);
    if (!strstr(text, "..")) return (size_t)snprintf(to, room, "%s", text) < room ? OK : FAILED;       /* it stays in its folder */
    /* It can lead out of its place, where the folders above are other ones than here */
    int folder = (int)(strrchr(w->path, '/') - w->path);
    snprintf(real, sizeof real, "%.*s/%s", folder, w->path, text);
    return way_to(path, "Computer", real, to, room);
}

static int room_at(const struct where *w, uint64_t all[11])
{
    struct statvfs s;
    if (statvfs(w->kind == LIST ? spot[0].at : w->path, &s)) return wrong();
    uint64_t is[11] = {s.f_bsize, s.f_frsize, s.f_blocks, s.f_bfree, s.f_bavail, s.f_files, s.f_ffree, s.f_favail, s.f_fsid, 0, s.f_namemax};
    memcpy(all, is, sizeof is);
    return OK;
}

#else
/* ---- the files: Windows ---- */

static int wrong(void)
{
    switch (GetLastError()) {
    case ERROR_FILE_NOT_FOUND: case ERROR_PATH_NOT_FOUND: case ERROR_INVALID_NAME: case ERROR_BAD_NETPATH: case ERROR_INVALID_DRIVE: return MISSING;
    case ERROR_ACCESS_DENIED: case ERROR_WRITE_PROTECT: case ERROR_SHARING_VIOLATION: case ERROR_PRIVILEGE_NOT_HELD: return DENIED;
    }
    return FAILED;
}

static void list_spots(void)
{
    wchar_t home[MAX_PATH * 2];
    DWORD n = GetEnvironmentVariableW(L"USERPROFILE", home, MAX_PATH * 2), drives = GetLogicalDrives();
    spots = 0;
    if (n && n < MAX_PATH * 2 && WideCharToMultiByte(CP_UTF8, 0, home, -1, spot[0].at, sizeof spot[0].at, NULL, NULL)) strcpy(spot[spots++].name, "Home");
    for (int i = 0; i < 26; i++) {
        if (!(drives >> i & 1)) continue;
        snprintf(spot[spots].name, sizeof spot->name, "%c:", 'A' + i);
        snprintf(spot[spots++].at, sizeof spot->at, "%c:", 'A' + i);
    }
}

/* To Windows' letters. Fails for a name that can't be one in Windows. A colon would open a hidden second part of a file, and a backslash would be one more folder. */
static int find(const char *path, struct where *to)
{
    const char *rest = "";
    static char all[2 * LONGEST];
    list_spots();
    int i = split_path(path, &rest);
    *to->path = 0;
    to->kind = i == -1 ? LIST : i < 0 ? NOWHERE : *rest ? BELOW : SPOT;
    if (i == -2) return MISSING;
    if (i < 0) return OK;
    for (const char *p = rest; *p; p++) if ((unsigned char)*p < 32 || strchr("\\:*?\"<>|", *p)) return MISSING;
    /* With this beginning, a path can be longer than 260 letters, and Windows takes every name as it is */
    if ((size_t)snprintf(all, sizeof all, "\\\\?\\%s%s", spot[i].at, *rest ? rest : "/") >= sizeof all) return FAILED;
    for (char *p = all; *p; p++) if (*p == '/') *p = '\\';
    return MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, all, -1, to->path, LONGEST + 300) ? OK : MISSING;
}

/* Is this a name that Windows' own programs could open and delete again? As we write paths, Windows would also make "aux", or a name with a dot at its end. */
static int good_name(const struct where *w)
{
    static const wchar_t *const never[] = {L"CON", L"PRN", L"AUX", L"NUL"};
    const wchar_t *name = wcsrchr(w->path, L'\\') + 1;
    size_t n = wcslen(name), stem = wcscspn(name, L".");
    if (!n || name[n - 1] == L'.' || name[n - 1] == L' ') return 0;
    for (int i = 0; i < 4; i++) if (stem == 3 && !_wcsnicmp(name, never[i], 3)) return 0;
    return !(stem == 4 && (!_wcsnicmp(name, L"COM", 3) || !_wcsnicmp(name, L"LPT", 3)) && name[3] >= L'1' && name[3] <= L'9');
}

/* Windows counts tenths of microseconds since 1601. */
static uint32_t from_time(FILETIME t)
{
    uint64_t v = (uint64_t)t.dwHighDateTime << 32 | t.dwLowDateTime;
    return v < 116444736000000000ull ? 0 : (uint32_t)((v - 116444736000000000ull) / 10000000);
}

static FILETIME to_time(uint32_t t)
{
    uint64_t v = t * 10000000ull + 116444736000000000ull;
    return (FILETIME){(DWORD)v, (DWORD)(v >> 32)};
}

/* tag: what kind of detour this is. A link, or a folder that stands for another one, is a link for the other computer, too. OneDrive's files are detours as well, but they are the files themselves. */
static void tell_about(DWORD marks, DWORD tag, uint64_t size, FILETIME seen, FILETIME changed, struct about *a)
{
    uint32_t mode = marks & FILE_ATTRIBUTE_REPARSE_POINT && IsReparseTagNameSurrogate(tag) ? LINK | 0777 : marks & FILE_ATTRIBUTE_DIRECTORY ? FOLDER | 0755 : FILE_ | (marks & FILE_ATTRIBUTE_READONLY ? 0444 : 0644);
    *a = (struct about){BY_SIZE | BY_OWNER | BY_MODE | BY_TIME, size, 0, 0, mode, from_time(seen), from_time(changed)};
}

static int look(const struct where *w, int follow, struct about *a)
{
    WIN32_FIND_DATAW f;
    BY_HANDLE_FILE_INFORMATION i;
    if (w->kind != BELOW) { about_spot(a, w->kind); return OK; }    /* also for a drive without a disc in it */
    if (!follow) {
        HANDLE h = wcspbrk(w->path + 4, L"*?") ? INVALID_HANDLE_VALUE : FindFirstFileW(w->path, &f);       /* it also answers for files that others have locked */
        if (h == INVALID_HANDLE_VALUE) return wrong();
        FindClose(h);
        tell_about(f.dwFileAttributes, f.dwReserved0, (uint64_t)f.nFileSizeHigh << 32 | f.nFileSizeLow, f.ftLastAccessTime, f.ftLastWriteTime, a);
        if ((a->mode & 0170000) != FILE_) return OK;
    }
    /* For a file that is being written, the folder still has an old size, so the file itself is asked */
    HANDLE h = CreateFileW(w->path, FILE_READ_ATTRIBUTES, 7, NULL, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS, NULL);
    if (h == INVALID_HANDLE_VALUE) return follow ? wrong() : OK;
    if (GetFileInformationByHandle(h, &i)) tell_about(i.dwFileAttributes, 0, (uint64_t)i.nFileSizeHigh << 32 | i.nFileSizeLow, i.ftLastAccessTime, i.ftLastWriteTime, a);
    CloseHandle(h);
    return OK;
}

static int change(const struct where *w, struct open *o, const struct about *a)
{
    int r = OK;
    HANDLE h = o ? o->h : CreateFileW(w->path, a->has & BY_SIZE ? GENERIC_WRITE : FILE_WRITE_ATTRIBUTES | FILE_READ_ATTRIBUTES, 7, NULL, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS | (a->has & BY_SIZE ? 0 : FILE_FLAG_OPEN_REPARSE_POINT), NULL);
    if (h == INVALID_HANDLE_VALUE) return wrong();
    if (a->has & BY_SIZE) {
        FILE_END_OF_FILE_INFO end = {.EndOfFile.QuadPart = (LONGLONG)a->size};
        if (!SetFileInformationByHandle(h, FileEndOfFileInfo, &end, sizeof end)) r = wrong();
    }
    if (a->has & BY_TIME) {
        FILETIME seen = to_time(a->seen), changed = to_time(a->changed);
        if (!SetFileTime(h, NULL, &seen, &changed)) r = wrong();
    }
    if (a->has & BY_MODE) {                         /* of all that, Windows only knows whether a file may be written */
        BY_HANDLE_FILE_INFORMATION i;
        FILE_BASIC_INFO b = {0};                    /* zeros leave the times as they are */
        if (GetFileInformationByHandle(h, &i) && !(i.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY)) {
            b.FileAttributes = a->mode & 0200 ? i.dwFileAttributes & ~(DWORD)FILE_ATTRIBUTE_READONLY : i.dwFileAttributes | FILE_ATTRIBUTE_READONLY;
            if (!b.FileAttributes) b.FileAttributes = FILE_ATTRIBUTE_NORMAL;
            if (b.FileAttributes != i.dwFileAttributes && !SetFileInformationByHandle(h, FileBasicInfo, &b, sizeof b)) r = wrong();
        }
    }
    if (!o) CloseHandle(h);
    return r;
}

static int open_file(const struct where *w, uint32_t how, const struct about *a, struct open *o)
{
    (void)a;
    if (how & TO_CREATE && !good_name(w)) return FAILED;
    DWORD way = how & TO_CREATE ? how & NEW_ONLY ? CREATE_NEW : how & TO_EMPTY ? CREATE_ALWAYS : OPEN_ALWAYS : how & TO_EMPTY ? TRUNCATE_EXISTING : OPEN_EXISTING;
    if (way == CREATE_ALWAYS && GetFileAttributesW(w->path) != INVALID_FILE_ATTRIBUTES) way = TRUNCATE_EXISTING;      /* a hidden file would refuse the first, and lose its marks */
    o->h = CreateFileW(w->path, (how & TO_READ ? GENERIC_READ : 0) | (how & TO_WRITE ? GENERIC_WRITE : 0), 7, NULL, way, 0, NULL);
    if (o->h == INVALID_HANDLE_VALUE) return wrong();
    if (GetFileType(o->h) != FILE_TYPE_DISK) { CloseHandle(o->h); return FAILED; }
    return OK;
}

static int open_folder(const struct where *w, struct open *o)
{
    static wchar_t all[LONGEST + 310];
    o->h = INVALID_HANDLE_VALUE;
    if (w->kind == LIST) return OK;
    size_t n = wcslen(w->path);
    swprintf(all, LONGEST + 310, L"%ls%ls*", w->path, w->path[n - 1] == L'\\' ? L"" : L"\\");
    o->h = FindFirstFileExW(all, FindExInfoBasic, &o->found, FindExSearchNameMatch, NULL, FIND_FIRST_EX_LARGE_FETCH);
    o->ready = o->h != INVALID_HANDLE_VALUE;
    o->next = -1;                                   /* not the list */
    return o->ready || GetLastError() == ERROR_FILE_NOT_FOUND ? OK : wrong();      /* an empty drive has not even "." */
}

static int next_in(struct open *o, char *name, size_t room, struct about *a)
{
    if (o->next >= 0) {
        if (o->next >= spots) return END;
        snprintf(name, room, "%s", spot[o->next++].name);
        about_spot(a, SPOT);
        return OK;
    }
    for (; o->ready; o->ready = FindNextFileW(o->h, &o->found)) {
        const WIN32_FIND_DATAW *f = &o->found;
        if (!wcscmp(f->cFileName, L".") || !wcscmp(f->cFileName, L"..") || !WideCharToMultiByte(CP_UTF8, 0, f->cFileName, -1, name, (int)room, NULL, NULL)) continue;
        tell_about(f->dwFileAttributes, f->dwReserved0, (uint64_t)f->nFileSizeHigh << 32 | f->nFileSizeLow, f->ftLastAccessTime, f->ftLastWriteTime, a);
        o->ready = FindNextFileW(o->h, &o->found);
        return OK;
    }
    return END;
}

static void shut(struct open *o)
{
    if (o->h == INVALID_HANDLE_VALUE) return;
    if (o->kind == OPEN_FILE) CloseHandle(o->h); else FindClose(o->h);
}

static OVERLAPPED at_byte(uint64_t at) { return (OVERLAPPED){.Offset = (DWORD)at, .OffsetHigh = (DWORD)(at >> 32)}; }

static int get_piece(struct open *o, uint64_t at, uint8_t *to, uint32_t *n)
{
    OVERLAPPED from = at_byte(at);
    DWORD got = 0;
    if (!ReadFile(o->h, to, *n, &got, &from) && GetLastError() != ERROR_HANDLE_EOF) return wrong();
    *n = got;
    return got ? OK : END;
}

static int put_piece(struct open *o, uint64_t at, const uint8_t *from, uint32_t n)
{
    OVERLAPPED to = at_byte(at);
    DWORD put = 0;
    return WriteFile(o->h, from, n, &put, &to) && put == n ? OK : wrong();
}

static int put_down(struct open *o) { return FlushFileBuffers(o->h) ? OK : wrong(); }

/* Linux deletes a file that may not be written, and Windows first wants that mark gone. */
static int writable_first(const struct where *w)
{
    DWORD marks = GetFileAttributesW(w->path), was = GetLastError();
    if (marks == INVALID_FILE_ATTRIBUTES || !(marks & FILE_ATTRIBUTE_READONLY)) { SetLastError(was); return 0; }
    return SetFileAttributesW(w->path, marks & ~(DWORD)FILE_ATTRIBUTE_READONLY);
}

static int drop_file(const struct where *w)
{
    struct about a;
    DWORD marks = GetFileAttributesW(w->path);
    if (marks != INVALID_FILE_ATTRIBUTES && marks & FILE_ATTRIBUTE_DIRECTORY) {        /* a link to a folder is a folder for Windows. This takes only the link */
        if (look(w, 0, &a) || (a.mode & 0170000) != LINK) return FAILED;
        return RemoveDirectoryW(w->path) ? OK : wrong();
    }
    if (DeleteFileW(w->path)) return OK;
    int r = wrong();
    return r == DENIED && writable_first(w) && DeleteFileW(w->path) ? OK : r;
}

static int drop_folder(const struct where *w)
{
    struct about a;
    if (look(w, 0, &a) || (a.mode & 0170000) != FOLDER) return FAILED;
    if (RemoveDirectoryW(w->path)) return OK;
    int r = wrong();
    return r == DENIED && writable_first(w) && RemoveDirectoryW(w->path) ? OK : r;
}

static int make_folder(const struct where *w, const struct about *a)
{
    (void)a;
    return !good_name(w) ? FAILED : CreateDirectoryW(w->path, NULL) ? OK : wrong();
}

static int rename_it(const struct where *from, const struct where *to, int over)
{
    if (!good_name(to)) return FAILED;
    return MoveFileExW(from->path, to->path, over ? MOVEFILE_REPLACE_EXISTING : 0) ? OK : GetLastError() == ERROR_NOT_SAME_DEVICE ? FAILED : wrong();
}

static int make_link(const char *text, const struct where *at) { (void)text; (void)at; return UNKNOWN; }       /* only administrators may make one in Windows */

static int link_text(const char *path, const struct where *w, char *to, size_t room)
{
    static wchar_t real[LONGEST];
    static char text[3 * LONGEST];
    HANDLE h = w->kind != BELOW ? INVALID_HANDLE_VALUE : CreateFileW(w->path, 0, 7, NULL, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS, NULL);
    if (h == INVALID_HANDLE_VALUE) return w->kind != BELOW ? FAILED : wrong();
    DWORD n = GetFinalPathNameByHandleW(h, real, LONGEST, VOLUME_NAME_DOS);
    CloseHandle(h);
    /* "\\?\C:\Users". Anything else is on another computer, and has no place in the list */
    if (!n || n >= LONGEST || wcsncmp(real, L"\\\\?\\", 4) || real[5] != L':' || !WideCharToMultiByte(CP_UTF8, 0, real + 4, -1, text, sizeof text, NULL, NULL)) return FAILED;
    for (char *p = text; *p; p++) if (*p == '\\') *p = '/';
    return way_to(path, "", text, to, room);
}

static int room_at(const struct where *w, uint64_t all[11])
{
    static wchar_t dir[LONGEST + 300];
    ULARGE_INTEGER mine, size, left;
    if (w->kind == LIST) MultiByteToWideChar(CP_UTF8, 0, spot[0].at, -1, dir, LONGEST); else wcscpy(dir, w->path);
    DWORD marks = GetFileAttributesW(dir);
    if (marks != INVALID_FILE_ATTRIBUTES && !(marks & FILE_ATTRIBUTE_DIRECTORY)) *wcsrchr(dir, L'\\') = 0;      /* it only answers for folders */
    if (!GetDiskFreeSpaceExW(dir, &mine, &size, &left)) return wrong();
    uint64_t is[11] = {4096, 4096, size.QuadPart / 4096, left.QuadPart / 4096, mine.QuadPart / 4096, 0, 0, 0, 0, 0, 255};
    memcpy(all, is, sizeof is);
    return OK;
}
#endif

/* ---- SFTP ---- */

enum { INIT = 1, VERSION, OPEN_IT, CLOSE_IT, READ_IT, WRITE_IT, LSTAT, FSTAT, SETSTAT, FSETSTAT, OPENDIR, READDIR, REMOVE, MKDIR, RMDIR, REALPATH, STAT, RENAME, READLINK, SYMLINK,
       STATUS = 101, HANDLE_IS, DATA, NAMES, ATTRS, EXTENDED = 200, EXTENDED_REPLY };

static uint8_t in[PIECE + 4 * LONGEST], out[PIECE + 4 * LONGEST];
static size_t in_at, in_end, out_end;
static int broken;                                  /* the message ended too early. Nothing of it may be done then */

static void put32(uint32_t v) { for (int i = 24; i >= 0; i -= 8) out[out_end++] = (uint8_t)(v >> i); }
static void put64(uint64_t v) { put32((uint32_t)(v >> 32)); put32((uint32_t)v); }
static void put_text(const char *s) { size_t n = strlen(s); put32((uint32_t)n); memcpy(out + out_end, s, n); out_end += n; }

static uint32_t get32(void)
{
    uint32_t v = 0;
    if (in_end - in_at < 4) { broken = 1; return 0; }
    for (int i = 0; i < 4; i++) v = v << 8 | in[in_at++];
    return v;
}
static uint64_t get64(void) { uint64_t high = get32(); return high << 32 | get32(); }

static const uint8_t *get_bytes(uint32_t *n)
{
    const uint8_t *p = in + in_at;
    *n = get32();
    if (broken || *n > in_end - in_at) { broken = 1; *n = 0; return in; }
    p = in + in_at;
    in_at += *n;
    return p;
}

static void get_text(char to[LONGEST])
{
    uint32_t n;
    const uint8_t *p = get_bytes(&n);
    if (n >= LONGEST || memchr(p, 0, n)) broken = 1, n = 0;
    memcpy(to, p, n);
    to[n] = 0;
}

static struct about get_about(void)
{
    struct about a = {.has = get32()};
    if (a.has & BY_SIZE) a.size = get64();
    if (a.has & BY_OWNER) a.uid = get32(), a.gid = get32();
    if (a.has & BY_MODE) a.mode = get32();
    if (a.has & BY_TIME) a.seen = get32(), a.changed = get32();
    if (a.has & 0x80000000u) for (uint32_t n = get32(), k; n-- && !broken;) get_bytes(&k), get_bytes(&k);
    return a;
}

static void put_about(const struct about *a)
{
    put32(a->has);
    if (a->has & BY_SIZE) put64(a->size);
    if (a->has & BY_OWNER) put32(a->uid), put32(a->gid);
    if (a->has & BY_MODE) put32(a->mode);
    if (a->has & BY_TIME) put32(a->seen), put32(a->changed);
}

/* An open file or folder is known to the other side by its number here. */
static struct open *get_open(int kind, uint32_t *which)
{
    uint32_t n;
    const uint8_t *p = get_bytes(&n);
    *which = OPEN;
    if (n != 4) { broken = 1; return NULL; }
    memcpy(which, p, 4);
    return *which < OPEN && opened[*which] && (!kind || opened[*which]->kind == kind) ? opened[*which] : NULL;
}

static void begin(int kind, uint32_t id) { out_end = 4; out[out_end++] = (uint8_t)kind; put32(id); }

static void status(uint32_t id, int how)
{
    static const char *const words[] = {"Done", "The end", "It isn't there", "Not allowed", "It did not work", "Not understood", "", "", "Not possible here"};
    begin(STATUS, id);
    put32((uint32_t)how);
    put_text(words[how]);
    put_text("");
}

/* For what makes, changes or deletes something: the path, which must be below a place, or what is wrong. */
static int find_to_change(const char *path, struct where *w)
{
    if (!may_change()) return DENIED;
    int r = find(path, w);
    return w->kind != BELOW ? DENIED : r;          /* the list of places can't be changed */
}

static void open_one(uint32_t id, int kind)
{
    static char path[LONGEST];
    static struct where w;
    struct about a = {0};
    uint32_t how = TO_READ;
    int n = 0, r;
    get_text(path);
    if (kind == OPEN_FILE) how = get32(), a = get_about();
    if (broken) return;
    int writes = (how & ~(uint32_t)TO_READ) != 0;
    while (n < OPEN && opened[n]) n++;
    struct open *o = n < OPEN ? calloc(1, sizeof *o) : NULL;
    if (!o) { status(id, FAILED); return; }
    o->kind = kind;
    o->writes = how & TO_WRITE && may_change();
#ifndef _WIN32
    snprintf(o->path, sizeof o->path, "%s", path);
#endif
    r = writes ? find_to_change(path, &w) : find(path, &w);
    if (!r && kind == OPEN_FILE && w.kind != BELOW) r = FAILED;
    if (!r) r = kind == OPEN_FILE ? open_file(&w, how, &a, o) : open_folder(&w, o);
    if (r) { free(o); status(id, r); return; }
    opened[n] = o;
    begin(HANDLE_IS, id);
    put32(4);
    memcpy(out + out_end, &n, 4);
    out_end += 4;
}

static void read_folder(uint32_t id)
{
    static char name[1100], shown[1200];
    struct about a;
    uint32_t n = 0, which;
    struct open *o = get_open(OPEN_FOLDER, &which);
    if (broken) return;
    if (!o) { status(id, FAILED); return; }
    begin(NAMES, id);
    size_t count_at = out_end;
    put32(0);
    while (n < 200 && out_end < PIECE && !next_in(o, name, sizeof name, &a)) {
        put_text(name);
        snprintf(shown, sizeof shown, "%s", name);  /* a line as of "ls -l" is meant for people, and sshfs leaves it */
        put_text(shown);
        put_about(&a);
        n++;
    }
    if (!n) { status(id, END); return; }
    for (int i = 0; i < 4; i++) out[count_at + (size_t)i] = (uint8_t)(n >> (24 - 8 * i));
}

static void one_name(uint32_t id, const char *text)
{
    begin(NAMES, id);
    put32(1);
    put_text(text);
    put_text(text);
    put32(0);
}

/* One message, which lies in "in". Its answer is put into "out". Returns 0 when it makes no sense at all. */
static int answer(void)
{
    static char path[LONGEST], other[LONGEST];
    static struct where w, to;
    struct about a;
    struct open *o;
    uint32_t n, which;
    int kind = in[in_at++], r;
    uint32_t id = get32();
    broken = broken || in_at > in_end;
    if (broken) return 0;
    switch (kind) {
    case INIT:                                      /* has no number. What was read as one is the version, and every client knows 3 */
        out_end = 4;
        out[out_end++] = VERSION;
        put32(3);
        static const char *const more[][2] = {{"posix-rename@openssh.com", "1"}, {"statvfs@openssh.com", "2"}, {"fsync@openssh.com", "1"}};
        for (int i = 0; i < 3; i++) put_text(more[i][0]), put_text(more[i][1]);
        return 1;
    case OPEN_IT: open_one(id, OPEN_FILE); break;
    case OPENDIR: open_one(id, OPEN_FOLDER); break;
    case READDIR: read_folder(id); break;
    case CLOSE_IT:
        o = get_open(0, &which);
        if (broken) break;
        if (o) { shut(o); free(o); opened[which] = NULL; }
        status(id, o ? OK : FAILED);
        break;
    case READ_IT: {
        o = get_open(OPEN_FILE, &which);
        uint64_t at = get64();
        n = get32();
        if (broken) break;
        if (n > PIECE) n = PIECE;
        begin(DATA, id);
        r = o ? get_piece(o, at, out + out_end + 4, &n) : FAILED;
        if (r) { status(id, r); break; }
        put32(n);
        out_end += n;
        break;
    }
    case WRITE_IT: {
        o = get_open(OPEN_FILE, &which);
        uint64_t at = get64();
        const uint8_t *data = get_bytes(&n);
        if (!broken) status(id, !o ? FAILED : !o->writes ? DENIED : put_piece(o, at, data, n));
        break;
    }
    case LSTAT: case STAT: case FSTAT:
        if (kind == FSTAT) {
            o = get_open(OPEN_FILE, &which);
            if (broken) break;
#ifdef _WIN32
            BY_HANDLE_FILE_INFORMATION i;
            r = !o ? FAILED : GetFileInformationByHandle(o->h, &i) ? OK : wrong();
            if (!r) tell_about(i.dwFileAttributes, 0, (uint64_t)i.nFileSizeHigh << 32 | i.nFileSizeLow, i.ftLastAccessTime, i.ftLastWriteTime, &a);
#else
            struct stat s;
            r = !o ? FAILED : fstat(o->fd, &s) ? wrong() : OK;
            if (!r) tell_about(&s, &a);
#endif
        } else {
            get_text(path);
            if (broken) break;
            r = find(path, &w);
            if (!r) r = look(&w, kind == STAT, &a);
        }
        if (r) { status(id, r); break; }
        begin(ATTRS, id);
        put_about(&a);
        break;
    case SETSTAT:
        get_text(path);
        a = get_about();
        if (broken) break;
        r = find_to_change(path, &w);
        status(id, r ? r : change(&w, NULL, &a));
        break;
    case FSETSTAT:
        o = get_open(OPEN_FILE, &which);
        a = get_about();
        if (!broken) status(id, !o ? FAILED : !o->writes ? DENIED : change(NULL, o, &a));
        break;
    case REMOVE: case RMDIR:
        get_text(path);
        if (broken) break;
        r = find_to_change(path, &w);
        status(id, r ? r : kind == REMOVE ? drop_file(&w) : drop_folder(&w));
        break;
    case MKDIR:
        get_text(path);
        a = get_about();
        if (broken) break;
        r = find_to_change(path, &w);
        status(id, r ? r : make_folder(&w, &a));
        break;
    case RENAME:
        get_text(path);
        get_text(other);
        if (broken) break;
        r = find_to_change(path, &w);
        if (!r) r = find_to_change(other, &to);
        status(id, r ? r : rename_it(&w, &to, 0));
        break;
    case SYMLINK:                                   /* OpenSSH has the two in the other order than the document, and all others follow it: first the text, then where the link is */
        get_text(path);
        get_text(other);
        if (broken) break;
        r = find_to_change(other, &w);
        status(id, r ? r : make_link(path, &w));
        break;
    case READLINK:
        get_text(path);
        if (broken) break;
        r = find(path, &w);
        if (!r) r = link_text(path, &w, other, sizeof other);
        if (r) status(id, r); else one_name(id, other);
        break;
    case REALPATH:
        get_text(path);
        if (!broken) one_name(id, *path == '/' ? path : "/");
        break;
    case EXTENDED:
        get_text(path);
        if (broken) break;
        if (!strcmp(path, "posix-rename@openssh.com")) {
            get_text(path);
            get_text(other);
            if (broken) break;
            r = find_to_change(path, &w);
            if (!r) r = find_to_change(other, &to);
            status(id, r ? r : rename_it(&w, &to, 1));
        } else if (!strcmp(path, "statvfs@openssh.com")) {
            uint64_t all[11];
            get_text(path);
            if (broken) break;
            r = find(path, &w);
            if (!r) r = room_at(&w, all);
            if (r) { status(id, r); break; }
            if (!may_change()) all[9] |= 1;         /* it can only be read */
            begin(EXTENDED_REPLY, id);
            for (int i = 0; i < 11; i++) put64(all[i]);
        } else if (!strcmp(path, "fsync@openssh.com")) {
            o = get_open(OPEN_FILE, &which);
            if (!broken) status(id, !o ? FAILED : !o->writes ? OK : put_down(o));
        } else status(id, UNKNOWN);
        break;
    default: status(id, UNKNOWN);
    }
    if (broken) status(id, BROKEN);
    return 1;
}

static int read_all(sock s, uint8_t *to, size_t n)
{
    while (n) {
        int r = (int)recv(s, (char *)to, (int)n, 0);
        if (r <= 0) return 0;
        to += r;
        n -= (size_t)r;
    }
    return 1;
}

static int send_all(sock s, const uint8_t *from, size_t n)
{
    while (n) {
        int r = (int)send(s, (const char *)from, (int)n, 0);
        if (r <= 0) return 0;
        from += r;
        n -= (size_t)r;
    }
    return 1;
}

/* Everything from the first word to the end of the line. */
static void serve(sock s)
{
    uint8_t hello[8];
    memcpy(hello, DRIVES_HELLO, 7);
    hello[7] = (uint8_t)('0' + level);
    spots = 0;
    since = (uint32_t)time(NULL);
    if (send_all(s, hello, sizeof hello))
        while (read_all(s, in, 4)) {
            in_at = broken = 0;
            in_end = 4;
            uint32_t size = get32();
            if (size < 5 || size > sizeof in) break;
            if (!read_all(s, in, size)) break;
            in_at = 0;
            in_end = size;
            if (!answer()) break;
            uint32_t n = (uint32_t)(out_end - 4);
            for (int i = 0; i < 4; i++) out[i] = (uint8_t)(n >> (24 - 8 * i));
            if (!send_all(s, out, out_end)) break;
        }
    for (int i = 0; i < OPEN; i++) if (opened[i]) { shut(opened[i]); free(opened[i]); opened[i] = NULL; }
}

/* ---- the thread ---- */

/* Waits for the person's answer. Call it locked, and it is locked again when it returns. */
static void ask(void)
{
    uint32_t what = wanted, wish = number;
    asking = 1;
    say(DRIVES_IS_ASKING);
    for (long long until = now_ms() + PATIENCE; asking && wanted == what && number == wish && now_ms() < until;) {
        UNLOCKED;
        nap(100);
        LOCKED;
    }
    if (asking && wanted == what && number == wish) no = DRIVES_IS_UNANSWERED;
    asking = 0;
    if (wanted == what && no) say((uint32_t)no);
}

static void work(void)
{
    for (;; nap(250)) {
        LOCKED;
        if (wanted && !no && must_ask && allowed < (int)wanted) ask();
        if (!wanted || no || (must_ask && allowed < (int)wanted)) { UNLOCKED; continue; }
        uint32_t what = wanted;
        say(DRIVES_IS_READY);
        UNLOCKED;
        sock s = (sock)far_call(1);
        if (s == BAD) { nap(1000); continue; }
        LOCKED;
        int still = wanted == what && !no;
        if (still) line = s;
        UNLOCKED;
        if (still && far_answered((intptr_t)s)) {
            LOCKED;
            still = wanted == what && !no;
            served = still;
            level = what;
            UNLOCKED;
            if (still) {
                note("Files: the other computer can %s the files here now.", what == DRIVES_CHANGE ? "see and change" : "only see");
                serve(s);
                note("Files: the other computer can't use the files here any more.");
            }
        }
        LOCKED;
        served = 0;
        line = BAD;
        UNLOCKED;
        closesocket(s);
        nap(500);
    }
}

#ifdef _WIN32
static DWORD WINAPI worker(void *none)
{
    (void)none;
    /* This process goes before others, for the films in its windows. Copying files must not */
    SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_LOWEST);
    SetThreadErrorMode(SEM_FAILCRITICALERRORS | SEM_NOOPENFILEERRORBOX, NULL);     /* an empty CD drive must not open a window that asks for a disc */
    work();
    return 0;
}

/* Is this process the system itself? That is so when nobody is signed in, and when starting as the person didn't work. */
static int as_system(void)
{
    HANDLE t;
    union { TOKEN_USER user; char room[256]; } u;
    DWORD n;
    int is = 1;
    if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &t)) return 1;
    if (GetTokenInformation(t, TokenUser, &u, sizeof u, &n)) is = IsWellKnownSid(u.user.User.Sid, WinLocalSystemSid);
    CloseHandle(t);
    return is;
}

void drives_start(void)
{
    InitializeCriticalSection(&own);
    if (as_system()) { note("Files: nobody's rights are known here, so they are not given out."); return; }
    HANDLE t = CreateThread(NULL, 0, worker, NULL, 0, NULL);
    if (!t) return;
    CloseHandle(t);
    drives_window_start();
    can = 1;
}
#else
static void *worker(void *none) { (void)none; work(); return NULL; }

void drives_start(void)
{
    pthread_t t;
    if (!geteuid() || !getuid()) { note("Files: nobody's rights are known here, so they are not given out."); return; }
    if (pthread_create(&t, NULL, worker, NULL)) return;
    pthread_detach(t);
    drives_window_start();
    can = 1;
}
#endif
