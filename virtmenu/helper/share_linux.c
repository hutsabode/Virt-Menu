/* Copied text in Linux, for share.c. (The hidden pointer is in show_linux.c, with the other windows.) It belongs to the desktop of whoever is signed in. */
#define _GNU_SOURCE
#include <fcntl.h>
#include <grp.h>
#include <poll.h>
#include <pwd.h>
#include <signal.h>
#include <stdlib.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <unistd.h>
#include "helper.h"
#include "share.h"

/* Who sits at the screen: the number of the account, or 0. */
uid_t person(void)
{
    char line[256];
    unsigned uid = 0;
    FILE *f = fopen("/run/systemd/seats/seat0", "re");
    while (f && fgets(line, sizeof line, f))
        if (sscanf(line, "ACTIVE_UID=%u", &uid) == 1) break;
    if (f) fclose(f);
    return uid >= 1000 && uid < 60000 ? uid : 0;    /* not the sign-in screen's own account */
}

/* ---- the desktop's clipboard, spoken to directly in the Wayland protocol: message = object, size and number, arguments ---- */

static int way = -1;                                /* to the desktop */
static uint32_t in[1024], in_head[2];               /* the message that came last */

static int read_all(void *data, size_t n)
{
    for (char *p = data; n;) {
        ssize_t r = read(way, p, n);
        if (r <= 0) return 0;
        p += r;
        n -= (size_t)r;
    }
    return 1;
}

/* Sends numbers, and with "text" a string after the first "before" of them. A file goes along when it is not -1. */
static int ask(uint32_t object, uint32_t what, const uint32_t *numbers, int count, const char *text, int before, int file)
{
    uint32_t m[128] = {object};
    int n = 2;
    for (int i = 0; i <= count; i++) {
        if (text && i == before) {
            uint32_t len = (uint32_t)strlen(text) + 1;
            if (len > 200) return 0;
            m[n++] = len;
            memcpy(m + n, text, len);
            n += (int)(len + 3) / 4;
        }
        if (i < count) m[n++] = numbers[i];
    }
    m[1] = (uint32_t)n * 4 << 16 | what;
    char side[CMSG_SPACE(sizeof(int))] = {0};
    struct iovec v = {m, (size_t)n * 4};
    struct msghdr h = {.msg_iov = &v, .msg_iovlen = 1};
    if (file >= 0) {
        h.msg_control = side;
        h.msg_controllen = sizeof side;
        struct cmsghdr *c = CMSG_FIRSTHDR(&h);
        *c = (struct cmsghdr){.cmsg_level = SOL_SOCKET, .cmsg_type = SCM_RIGHTS, .cmsg_len = CMSG_LEN(sizeof(int))};
        memcpy(CMSG_DATA(c), &file, sizeof file);
    }
    return sendmsg(way, &h, MSG_NOSIGNAL) == n * 4;
}

/* The next message, and the file that came with it or -1. */
static int hear(int *file)
{
    char side[CMSG_SPACE(4 * sizeof(int))];
    struct iovec v = {in_head, 4};                  /* files come with the first bytes of a message */
    struct msghdr h = {.msg_iov = &v, .msg_iovlen = 1, .msg_control = side, .msg_controllen = sizeof side};
    if (recvmsg(way, &h, MSG_WAITALL | MSG_CMSG_CLOEXEC) != 4) return 0;
    for (struct cmsghdr *c = CMSG_FIRSTHDR(&h); c; c = CMSG_NXTHDR(&h, c))
        if (c->cmsg_type == SCM_RIGHTS) memcpy(file, CMSG_DATA(c), sizeof *file);
    if (!read_all(in_head + 1, 4)) return 0;
    uint32_t size = in_head[1] >> 16;
    memset(in, 0, sizeof in);
    return size >= 8 && size - 8 < sizeof in && read_all(in, size - 8);
}

static const char *text_at(int i)                   /* the string that starts at this number of the message */
{
    return in[i] && in[i] < sizeof in - 4 * (size_t)(i + 2) ? (const char *)(in + i + 1) : "";
}

static int find_desktop(uid_t uid)
{
    struct sockaddr_un at = {.sun_family = AF_UNIX};
    for (int i = 0; i < 10; i++) {
        snprintf(at.sun_path, sizeof at.sun_path, "/run/user/%u/wayland-%d", (unsigned)uid, i);
        way = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
        if (way >= 0 && !connect(way, (void *)&at, sizeof at)) return 1;
        if (way >= 0) close(way);
    }
    return 0;
}

enum { DISPLAY = 1, REGISTRY, DONE, SEAT, MANAGER, DEVICE, SOURCE, LOOKED = SOURCE, PASSED };    /* in the order of their making */
static const char plain[] = "text/plain;charset=utf-8";

/* In a process of its own, as that person. With text it copies it and stays until something else is copied. Without, it writes
 * what was copied to "out". KDE, Sway and others have this clipboard interface for programs without a window. GNOME has none. */
static void ask_desktop(uid_t uid, const char *text, int out)
{
    static const char *const names[] = {"ext_data_control_manager_v1", "zwlr_data_control_manager_v1"};
    static const char *const kinds[] = {plain, "UTF8_STRING", "text/plain"};
    uint32_t seat = 0, manager[2] = {0, 0}, offer = 0, has[8] = {0};    /* offers that hold text, and as which kind */
    int kind[8] = {0}, next = 0;
    struct passwd *who = getpwuid(uid);
    if (!who || initgroups(who->pw_name, who->pw_gid) || setgid(who->pw_gid) || setuid(uid) || !find_desktop(uid)) return;
    ask(DISPLAY, 1, (uint32_t[]){REGISTRY}, 1, NULL, 0, -1);
    ask(DISPLAY, 0, (uint32_t[]){DONE}, 1, NULL, 0, -1);
    for (int file = -1; hear(&file);) {
        uint32_t what = in_head[1] & 0xffff;
        if (in_head[0] == DISPLAY && what == 0) return;             /* an error */
        if (in_head[0] == REGISTRY && what == 0) {
            if (!strcmp(text_at(1), "wl_seat") && !seat) seat = in[0];
            for (int i = 0; i < 2; i++)
                if (!strcmp(text_at(1), names[i])) manager[i] = in[0];
        } else if (in_head[0] == DONE) {
            int i = !manager[0];
            if (!seat || !manager[i]) return;
            ask(REGISTRY, 0, (uint32_t[]){seat, 1, SEAT}, 3, "wl_seat", 1, -1);
            ask(REGISTRY, 0, (uint32_t[]){manager[i], 1, MANAGER}, 3, names[i], 1, -1);
            ask(MANAGER, 1, (uint32_t[]){DEVICE, SEAT}, 2, NULL, 0, -1);
            if (text) {
                ask(MANAGER, 0, (uint32_t[]){SOURCE}, 1, NULL, 0, -1);
                for (int k = 0; k < 3; k++) ask(SOURCE, 0, NULL, 0, kinds[k], 0, -1);
                ask(DEVICE, 0, (uint32_t[]){SOURCE}, 1, NULL, 0, -1);
            } else
                ask(DISPLAY, 0, (uint32_t[]){LOOKED}, 1, NULL, 0, -1);
        } else if (in_head[0] == DEVICE && what == 0) {             /* something that was copied */
            next = (next + 1) % 8;
            has[next] = in[0];
            kind[next] = 3;
        } else if (in_head[0] == DEVICE && what == 1) {             /* which one counts now */
            offer = in[0];
        } else if (in_head[0] == LOOKED && !text) {
            int i = 0;
            while (i < 8 && !(offer && has[i] == offer && kind[i] < 3)) i++;
            if (i == 8) return;
            ask(offer, 0, NULL, 0, kinds[kind[i]], 0, out);
            ask(DISPLAY, 0, (uint32_t[]){PASSED}, 1, NULL, 0, -1);
        } else if (in_head[0] == PASSED) {
            return;
        } else if (in_head[0] == SOURCE && what == 0 && file >= 0) {           /* somebody pastes */
            for (size_t n = strlen(text), at = 0; at < n;) {
                ssize_t r = write(file, text + at, n - at);
                if (r <= 0) break;
                at += (size_t)r;
            }
        } else if (in_head[0] == SOURCE) {
            return;                                 /* something else was copied */
        } else if (what == 0)
            for (int i = 0; i < 8; i++)
                for (int k = 0; k < 3; k++)
                    if (has[i] == in_head[0] && k < kind[i] && !strcmp(text_at(0), kinds[k])) kind[i] = k;
        if (file >= 0) close(file);
        file = -1;
    }
}

static pid_t start_asking(const char *text, int out)
{
    uid_t uid = person();
    while (waitpid(-1, NULL, WNOHANG) > 0) { }      /* earlier ones that are done */
    pid_t child = uid ? fork() : -1;
    if (child) return child;
    signal(SIGPIPE, SIG_IGN);
    prctl(PR_SET_PDEATHSIG, SIGKILL);
    if (!text) alarm(3);
    if (out >= 0) out = dup2(out, 3);
    for (int i = out >= 0 ? 4 : 3; i < 1024; i++) close(i);     /* the connection must end when our parent closes it */
    ask_desktop(uid, text, out);
    _exit(0);
}

void copy_text(const char *text) { start_asking(text, -1); }

char *copied_text(size_t most)
{
    int ends[2];
    size_t n = 0;
    if (pipe2(ends, O_CLOEXEC)) return NULL;
    char *out = malloc(most + 1);
    pid_t child = out ? start_asking(NULL, ends[1]) : -1;
    close(ends[1]);
    for (struct pollfd p = {.fd = ends[0], .events = POLLIN}; child > 0 && n <= most && poll(&p, 1, 700) > 0;) {
        ssize_t r = read(ends[0], out + n, most + 1 - n);
        if (r <= 0) break;
        n += (size_t)r;
    }
    close(ends[0]);
    if (child > 0) {
        kill(child, SIGKILL);
        waitpid(child, NULL, 0);
    }
    if (!n || n > most) { free(out); return NULL; }
    out[n] = 0;
    return out;
}
