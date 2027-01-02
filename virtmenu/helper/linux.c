/* The helper of Virt Menu and All Shot for Linux VMs. Runs as a root service and needs nothing from the desktop: it reads the
 * finished screen from the kernel's display driver, so X11, Wayland and the login screen all work. The shared
 * memory is a PCI device that is mapped directly, and keyboard and mouse go in through uinput. */
#define _GNU_SOURCE
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <pwd.h>
#include <math.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdarg.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/prctl.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>
#include <drm/drm.h>
#include <drm/drm_fourcc.h>
#include <drm/drm_mode.h>
#include <drm/virtgpu_drm.h>
#include <linux/dma-buf.h>
#include <linux/uinput.h>
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES3/gl3.h>
#include <GLES2/gl2ext.h>
#include "far.h"
#include "plain.h"
#include "stills.h"
#include "share.h"
#include "desk.h"

#define EXE "/usr/local/sbin/virtmenu-helper"
#define UNIT "/etc/systemd/system/virtmenu-helper.service"
#define GRUB "/etc/default/grub.d/90-virtmenu-boot.cfg"     /* the kernel's own messages on the serial port, see bootlog() */
#define PORT "/dev/ttyS0"
#define OLD_EXE "/usr/local/sbin/allshot-helper"    /* All Shot's own helper, which this one replaces */
#define OLD_UNIT "/etc/systemd/system/allshot-helper.service"
#define LOAD(x) __atomic_load_n(&(x), __ATOMIC_ACQUIRE)
#define STORE(x, v) __atomic_store_n(&(x), (v), __ATOMIC_RELEASE)
#define PTR(x) ((__u64)(uintptr_t)(x))

static struct pic *pic;                             /* of the monitor that this process copies */
static struct pic *said_in;                         /* the one with the log */
static uint8_t *frames;                             /* the same memory from PIC_FRAMES_AT on, mapped for fast writing */
static size_t pic_size;

/* The desktop spreads the tablet over all of its monitors. This is the whole desktop measured in one monitor's pixels, and where that
 * monitor sits in it. All zero: not known, or there is only this one. */
struct desk { double w, h, x, y; };

/* One process copies the first monitor and plays keys and mouse. When the window wants all monitors, each further one has a process of
 * its own, because a graphics library serves one at a time. They share this. */
static struct common {
    atomic_int active;                              /* is a window looking? */
    atomic_int all;                                 /* does it want every monitor? */
    atomic_uint chosen;                             /* if not, the one that it asked for */
    atomic_int there, real;                         /* how many monitors there are, and whether the first is on a real card */
    atomic_int cards;                               /* how many of them are on real cards. Those come first */
    atomic_int hold, idle;                          /* the memory is being shared out again, and the first process waits for that */
    atomic_int told;                                /* the desktop said where its monitors are, so nothing has to be measured */
    atomic_uint main, make_main;                    /* the desktop's main monitor, and the one that shall become it, both from 1 */
    atomic_int only;                                /* one of ONLY_: shall the desktop use the virtual screen besides the card's? */
    atomic_int again;                               /* a person asked for the card's screens only, also if that was done before */
    atomic_int shown_at[PIC_HEADS][2];              /* where the window has the monitors that show this VM's, as IN_PLACE brings it */
    atomic_int place;                               /* the desktop shall stand like those now */
    atomic_uint arranged;                           /* goes up when another desktop may have placed the monitors anew */
    atomic_size_t first;                            /* how much of the memory is for the first monitor. 0: all */
    struct spot {
        atomic_int sent_x, sent_y;                  /* where the window last put the pointer on this monitor, or -1 */
        atomic_llong sent_at;
        atomic_int lost;                            /* where is it on the desktop? 1: look before the mouse is used,
                                                     * 2: the pointer was in the wrong place */
        atomic_uint w, h;                           /* its picture */
        atomic_int drawn;                           /* the desktop draws the pointer into the picture, so its driver cannot say where it is */
        atomic_llong changed;                       /* when its picture last did */
        atomic_int look, looked;                    /* for that: which picture to keep, see keep_look(), and the last one that was */
        atomic_int box[4];                          /* left, top, right and bottom of what was only in the second of three pictures */
        struct desk desk;
    } spot[16];
} alone, *common = &alone;
static struct spot *mine = alone.spot;              /* the monitor that this process copies */
static int further;                                 /* this process is one of those for a further monitor, see run_head() */

static long long ms(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000LL + t.tv_nsec / 1000000;
}

static long long us(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000000LL + t.tv_nsec / 1000;
}

static void nap(int msec) { usleep((useconds_t)msec * 1000); }

static int retrying;                                /* the same thing fails again and again, which needs to be said only once */

void note(const char *fmt, ...)              /* to the journal, once for each new message */
{
    static char before[256], said[12][256];
    static int next;
    char now[256];
    va_list a;
    va_start(a, fmt);
    vsnprintf(now, sizeof now, fmt, a);
    va_end(a);
    int old = 0;
    for (int i = 0; i < 12 && retrying; i++) old |= !strcmp(now, said[i]);
    if (strcmp(now, before) && !old) {
        char line[300];
        strcpy(said[next++ % 12], now);
        fprintf(stderr, "%s\n", now);
        snprintf(line, sizeof line, "%.1f %s", ms() / 1000.0, now);
        if (said_in) pic_log(said_in, line);
        strcpy(before, now);
    }
}

static int slurp(const char *path, char *buf, size_t n)
{
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    ssize_t r = fd < 0 ? -1 : read(fd, buf, n - 1);
    if (fd >= 0) close(fd);
    buf[r > 0 ? r : 0] = 0;
    return r > 0;
}

/* ---- the shared memory ---- */

static int map_card(const char *dir)
{
    char path[400], text[4096];
    unsigned long long from = 0, to = 0;
    snprintf(path, sizeof path, "%s/resource", dir);
    if (!slurp(path, text, sizeof text))
        return 0;
    char *line = text;
    for (int i = 0; i < 2 && line; i++)
        line = strchr(line, '\n') ? strchr(line, '\n') + 1 : NULL;
    if (!line || sscanf(line, "%llx %llx", &from, &to) != 2 || to <= from)
        return 0;
    snprintf(path, sizeof path, "%s/enable", dir);
    int fd = open(path, O_WRONLY | O_CLOEXEC);
    if (fd >= 0) {
        if (write(fd, "1", 1) != 1) { /* the mapping below says if it matters */ }
        close(fd);
    }
    size_t size = to - from + 1;
    snprintf(path, sizeof path, "%s/resource2", dir);
    fd = open(path, O_RDWR | O_CLOEXEC);
    void *all = fd < 0 ? MAP_FAILED : mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    if (all == MAP_FAILED) {
        note("The shared memory cannot be opened: %s.%s", strerror(errno),
             errno == EPERM ? " Secure Boot in the VM blocks this, so the private network is used." : "");
        if (fd >= 0) close(fd);
        return 0;
    }
    close(fd);
    snprintf(path, sizeof path, "%s/resource2_wc", dir);
    fd = open(path, O_RDWR | O_CLOEXEC);
    void *fast = fd < 0 ? MAP_FAILED : mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    if (fd >= 0) close(fd);
    pic = all;
    frames = (uint8_t *)(fast == MAP_FAILED ? all : fast) + PIC_FRAMES_AT;
    pic_size = size;
    return 1;
}

static int find_memory(void)
{
    DIR *d = opendir("/sys/bus/pci/devices");
    char path[300], v[16], dev[16], found[8][300];
    int n = 0;
    for (struct dirent *e; d && (e = readdir(d));) {
        snprintf(path, sizeof path, "/sys/bus/pci/devices/%.60s/vendor", e->d_name);
        if (e->d_name[0] == '.' || !slurp(path, v, sizeof v))
            continue;
        snprintf(path, sizeof path, "/sys/bus/pci/devices/%.60s/device", e->d_name);
        slurp(path, dev, sizeof dev);
        if (!strncmp(v, "0x1af4", 6) && !strncmp(dev, "0x1110", 6) && n < 8)
            snprintf(found[n++], sizeof found[0], "/sys/bus/pci/devices/%.60s", e->d_name);
    }
    if (d) closedir(d);
    if (!n)
        note("This VM has no shared memory yet. Set up the GPU picture in Virt Menu, then shut the VM down and start it.");
    for (int i = 0; i < n; i++) {
        if (!map_card(found[i]))
            continue;
        if (n == 1 || !memcmp(pic->host_magic, PIC_HOST_MAGIC, 8))
            return 1;
        munmap(pic, pic_size);
        if ((uint8_t *)pic + PIC_FRAMES_AT != frames)
            munmap(frames - PIC_FRAMES_AT, pic_size);
    }
    return 0;
}

static int open_file(const char *path)              /* for tests */
{
    struct stat st;
    int fd = open(path, O_RDWR | O_CLOEXEC);
    if (fd < 0 || fstat(fd, &st))
        return 0;
    pic_size = (size_t)st.st_size;
    pic = mmap(NULL, pic_size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    frames = (uint8_t *)pic + PIC_FRAMES_AT;
    return pic != MAP_FAILED;
}

/* ---- the display driver ---- */

static int ctl(int fd, unsigned long req, void *arg)
{
    int r;
    do r = ioctl(fd, req, arg); while (r < 0 && (errno == EINTR || errno == EAGAIN));
    return r;
}

struct plane { uint32_t id, crtc, fb; int cursor, primary; int64_t x, y, sx, sy, sw, sh; uint32_t nth, count; int light; };
enum { AS_SHOWN, LINEAR, PQ };                      /* light: how the numbers in the picture stand for brightness */
struct screen { int fd, real, lead; uint32_t nth, index, there, wanted, here; char node[64], driver[32], name[128]; };
struct monitor { char node[64]; int real; uint32_t nth, here, w, h, crtc; char by[24]; };    /* nth: among the "here" ones of this card. by: whose picture it is */

static int read_plane(int fd, uint32_t id, struct plane *p)
{
    struct drm_mode_get_plane g = {.plane_id = id};
    if (ctl(fd, DRM_IOCTL_MODE_GETPLANE, &g))
        return 0;
    *p = (struct plane){.id = id, .crtc = g.crtc_id, .fb = g.fb_id};
    if (!g.fb_id || !g.crtc_id)
        return 0;
    uint32_t ids[64];
    uint64_t vals[64];
    struct drm_mode_obj_get_properties o = {.props_ptr = PTR(ids), .prop_values_ptr = PTR(vals), .count_props = 64, .obj_id = id,
                                            .obj_type = DRM_MODE_OBJECT_PLANE};
    if (ctl(fd, DRM_IOCTL_MODE_OBJ_GETPROPERTIES, &o))
        return 0;
    for (uint32_t i = 0; i < o.count_props && i < 64; i++) {
        struct drm_mode_get_property q = {.prop_id = ids[i]};
        if (ctl(fd, DRM_IOCTL_MODE_GETPROPERTY, &q))
            continue;
        int64_t v = (int64_t)vals[i];
        if (!strcmp(q.name, "type")) { p->primary = v == 1; p->cursor = v == 2; }
        else if (!strcmp(q.name, "CRTC_X")) p->x = v;
        else if (!strcmp(q.name, "CRTC_Y")) p->y = v;
        else if (!strcmp(q.name, "SRC_X")) p->sx = v >> 16;
        else if (!strcmp(q.name, "SRC_Y")) p->sy = v >> 16;
        else if (!strcmp(q.name, "SRC_W")) p->sw = v >> 16;
        else if (!strcmp(q.name, "SRC_H")) p->sh = v >> 16;
        else if (!strcmp(q.name, "NV_INPUT_COLORSPACE")) p->light = v == 1 ? LINEAR : v == 2 ? PQ : AS_SHOWN;
    }
    return 1;
}

/* The planes that show the main picture and the pointer of one of this card's monitors, or of the first one if that is off. */
static int read_planes(int fd, uint32_t want, struct plane *main, struct plane *cursor)
{
    uint32_t ids[128];
    struct drm_mode_get_plane_res r = {.plane_id_ptr = PTR(ids), .count_planes = 128};
    struct plane p;
    main->fb = cursor->fb = 0;
    if (ctl(fd, DRM_IOCTL_MODE_GETPLANERESOURCES, &r))
        return 0;
    if (r.count_planes > 128) r.count_planes = 128;
    main->nth = main->count = 0;
    for (uint32_t i = 0; i < r.count_planes; i++)
        if (read_plane(fd, ids[i], &p) && p.primary) {
            uint32_t n = main->count;
            if (!n || n == want) { *main = p; main->nth = n; }
            main->count = n + 1;
        }
    for (uint32_t i = 0; main->fb && i < r.count_planes && !cursor->fb; i++)
        if (read_plane(fd, ids[i], &p) && p.cursor && p.crtc == main->crtc)
            *cursor = p;
    return main->fb != 0;
}

static int is_virtual(const char *driver)
{
    static const char *names[] = {"qxl", "virtio_gpu", "bochs-drm", "cirrus", "cirrus-qemu", "vboxvideo", "vmwgfx",
                                  "simpledrm", "efidrm", "vesadrm", "hyperv_drm", "vkms", "evdi"};
    for (size_t i = 0; i < sizeof names / sizeof *names; i++)
        if (!strcmp(driver, names[i])) return 1;
    return 0;
}

/* Can this card draw by itself? For a virtual one without 3D the graphics library lets the processor do it, and opens the card for that. It
 * can own it then, and a desktop that starts afterwards leaves the monitor off. The pictures are plain there and need no library. */
static int has_3d(int fd)
{
    char driver[32] = "";
    int yes = 0;
    struct drm_version v = {.name = driver, .name_len = sizeof driver - 1};
    struct drm_virtgpu_getparam p = {.param = VIRTGPU_PARAM_3D_FEATURES, .value = PTR(&yes)};
    if (getenv("VIRTMENU_SOFTWARE_GL") || ctl(fd, DRM_IOCTL_VERSION, &v)) return 1;
    if (!strcmp(driver, "virtio_gpu")) return !ctl(fd, DRM_IOCTL_VIRTGPU_GETPARAM, &p) && yes;
    return !is_virtual(driver) || !strcmp(driver, "vmwgfx");
}

static int open_card(int i, struct screen *s)
{
    *s = (struct screen){0};
    snprintf(s->node, sizeof s->node, "/dev/dri/card%d", i);
    s->fd = open(s->node, O_RDWR | O_CLOEXEC);
    if (s->fd < 0) return 0;
    ctl(s->fd, DRM_IOCTL_DROP_MASTER, NULL);        /* the first to open a card would own it */
    struct drm_version v = {.name = s->driver, .name_len = sizeof s->driver - 1};
    struct drm_set_client_cap planes = {DRM_CLIENT_CAP_UNIVERSAL_PLANES, 1}, atomic = {DRM_CLIENT_CAP_ATOMIC, 1},
                              hotspot = {DRM_CLIENT_CAP_CURSOR_PLANE_HOTSPOT, 1};
    ctl(s->fd, DRM_IOCTL_VERSION, &v);
    ctl(s->fd, DRM_IOCTL_SET_CLIENT_CAP, &planes);
    ctl(s->fd, DRM_IOCTL_SET_CLIENT_CAP, &atomic);
    ctl(s->fd, DRM_IOCTL_SET_CLIENT_CAP, &hotspot);     /* or a virtual card hides its pointer from us */
    s->real = !is_virtual(s->driver);
    snprintf(s->name, sizeof s->name, "%s", s->driver);
    return 1;
}

static uint32_t shown_w(const struct plane *p, uint32_t all) { return p->sw > 0 && p->sx + p->sw <= all ? (uint32_t)p->sw : all; }
static uint32_t shown_h(const struct plane *p, uint32_t all) { return p->sh > 0 && p->sy + p->sh <= all ? (uint32_t)p->sh : all; }

/* The cards stay open while a window looks. Opening one again and again could get in the way of a desktop that starts just then.
 * Each thread has its own. */
static __thread struct card { struct screen s; int open; dev_t dev; ino_t node; } cards[16];

static struct screen *card(int i)
{
    struct card *c = &cards[i];
    struct stat st;
    char path[64];
    snprintf(path, sizeof path, "/dev/dri/card%d", i);
    int there = !stat(path, &st);
    if (c->open && (!there || st.st_rdev != c->dev || st.st_ino != c->node)) {
        close(c->s.fd);
        c->open = 0;
    }
    if (there && !c->open && (c->open = open_card(i, &c->s))) {
        c->dev = st.st_rdev;
        c->node = st.st_ino;
    }
    return c->open ? &c->s : NULL;
}

static void close_cards(void)
{
    for (int i = 0; i < 16; i++) {
        if (cards[i].open) close(cards[i].s.fd);
        cards[i].open = 0;
    }
}

/* Which program made this picture, if the kernel says so. */
static void find_maker(const char *node, uint32_t fb, char *by, size_t size)
{
    static __thread char text[16384];
    char path[80], want[40];
    snprintf(path, sizeof path, "/sys/kernel/debug/dri/%d/framebuffer", atoi(node + strlen("/dev/dri/card")));
    by[0] = 0;
    if (!slurp(path, text, sizeof text)) return;
    snprintf(want, sizeof want, "framebuffer[%u]:", fb);
    char *at = strstr(text, want), *name = at ? strstr(at, "allocated by = ") : NULL;
    if (!name) return;
    name += strlen("allocated by = ");
    snprintf(by, size, "%.*s", (int)strcspn(name, "\n"), name);
}

/* A stand-in for the card until its own driver starts. It can stay behind and shows nothing new then. */
static int is_stand_in(const char *driver)
{
    return !strcmp(driver, "simpledrm") || !strcmp(driver, "efidrm") || !strcmp(driver, "vesadrm");
}

/* All monitors that show something: first those on real cards, then the VM's virtual screen, if the desktop uses that one, too. */
static int find_monitors(struct monitor *list, int most)
{
    int n = 0, on_real = 0;
    for (int real = 1; real >= 0; on_real = n, real--)
        for (int i = 0; i < 16; i++) {
            struct screen *s = card(i);
            uint32_t ids[128];
            struct drm_mode_get_plane_res r = {.plane_id_ptr = PTR(ids), .count_planes = 128};
            struct plane p;
            int before = n;
            uint32_t on = 0;
            if (!s || (on_real && is_stand_in(s->driver))) continue;
            if (s->real == real && !ctl(s->fd, DRM_IOCTL_MODE_GETPLANERESOURCES, &r))
                for (uint32_t j = 0; j < r.count_planes && j < 128 && n < most; j++) {
                    if (!read_plane(s->fd, ids[j], &p) || !p.primary) continue;
                    on++;
                    char by[24];
                    find_maker(s->node, p.fb, by, sizeof by);
                    if (on_real && !strcmp(by, "[fbcon]")) continue;    /* only the kernel's text console: no desktop uses this monitor */
                    struct drm_mode_fb_cmd f = {.fb_id = p.fb};
                    struct monitor *m = &list[n++];
                    *m = (struct monitor){.real = real, .nth = on - 1, .crtc = p.crtc};
                    memcpy(m->node, s->node, sizeof m->node);
                    memcpy(m->by, by, sizeof m->by);
                    if (p.sw > 0 && p.sh > 0) { m->w = (uint32_t)p.sw; m->h = (uint32_t)p.sh; }
                    else if (!ctl(s->fd, DRM_IOCTL_MODE_GETFB, &f)) {
                        m->w = f.width; m->h = f.height;
                        struct drm_gem_close c = {.handle = f.handle};
                        if (f.handle) ctl(s->fd, DRM_IOCTL_GEM_CLOSE, &c);
                    }
                }
            for (int j = before; j < n; j++) list[j].here = on;
        }
    return n;
}

/* Opens the card with this monitor. If that is off, the first one that shows something, unless it must be this one. */
static int find_screen(struct screen *best, uint32_t want, int only)
{
    struct monitor list[16];
    int n = find_monitors(list, 16), i = want < (uint32_t)n ? (int)want : 0;
    best->fd = -1;
    if (!n || (only && want >= (uint32_t)n) || !open_card(atoi(list[i].node + strlen("/dev/dri/card")), best)) return 0;
    best->nth = list[i].nth;
    best->here = list[i].here;
    best->index = (uint32_t)i;
    best->there = (uint32_t)n;
    best->lead = list[0].real;
    best->wanted = want;
    return 1;
}

struct buffer { int light; uint32_t w, h, format, pitch[4], offset[4]; uint64_t modifier; int fd[4], n; };

static void drop_buffer(struct buffer *b)
{
    for (int i = 0; i < b->n; i++) close(b->fd[i]);
    b->n = 0;
}

static int get_buffer(int card, uint32_t fb, struct buffer *b)
{
    struct drm_mode_fb_cmd2 f = {.fb_id = fb};
    b->n = 0;
    b->light = AS_SHOWN;
    if (ctl(card, DRM_IOCTL_MODE_GETFB2, &f)) {
        note("The screen cannot be read: %s.", strerror(errno));
        return 0;
    }
    b->w = f.width; b->h = f.height; b->format = f.pixel_format;
    b->modifier = f.flags & DRM_MODE_FB_MODIFIERS ? f.modifier[0] : DRM_FORMAT_MOD_INVALID;
    int ok = f.handles[0] != 0;                     /* zero without the right to see it */
    for (int i = 0; i < 4 && f.handles[i] && ok; i++) {
        struct drm_prime_handle p = {.handle = f.handles[i], .flags = DRM_CLOEXEC | DRM_RDWR, .fd = -1};
        if (ctl(card, DRM_IOCTL_PRIME_HANDLE_TO_FD, &p)) {
            p.flags = DRM_CLOEXEC;
            ok = !ctl(card, DRM_IOCTL_PRIME_HANDLE_TO_FD, &p);
        }
        if (ok) {
            b->fd[b->n] = p.fd;
            b->pitch[b->n] = f.pitches[i];
            b->offset[b->n++] = f.offsets[i];
        }
    }
    for (int i = 0; i < 4; i++) {
        int seen = 0;
        for (int j = 0; j < i; j++) seen |= f.handles[j] == f.handles[i];
        struct drm_gem_close c = {.handle = f.handles[i]};
        if (f.handles[i] && !seen) ctl(card, DRM_IOCTL_GEM_CLOSE, &c);
    }
    if (!ok) drop_buffer(b);
    return ok;
}

/* ---- reading a buffer with the graphics card ---- */

#define EGL_FNS(X) X(eglGetProcAddress) X(eglInitialize) X(eglBindAPI) X(eglChooseConfig) X(eglCreateContext) \
    X(eglMakeCurrent) X(eglTerminate) X(eglQueryString)
#define GL_FNS(X) X(glGenTextures) X(glBindTexture) X(glTexParameteri) X(glTexStorage2D) X(glGenFramebuffers) \
    X(glBindFramebuffer) X(glFramebufferTexture2D) X(glCheckFramebufferStatus) X(glCreateShader) X(glShaderSource) \
    X(glCompileShader) X(glGetShaderiv) X(glCreateProgram) X(glAttachShader) X(glLinkProgram) X(glUseProgram) \
    X(glGetUniformLocation) X(glUniform4f) X(glUniform1i) X(glViewport) X(glDrawArrays) X(glReadPixels) X(glDeleteTextures) \
    X(glGetError) X(glGenVertexArrays) X(glBindVertexArray) X(glDeleteFramebuffers) X(glPixelStorei) X(glGetString)
#define DECL(f) static __typeof__(&f) p_##f;
EGL_FNS(DECL)
GL_FNS(DECL)
static PFNEGLCREATEIMAGEKHRPROC make_image;
static PFNEGLDESTROYIMAGEKHRPROC drop_image;
static PFNGLEGLIMAGETARGETTEXTURE2DOESPROC image_to_texture;
static EGLDisplay egl;
static GLuint target, fbo;
static GLint crop_at, light_at;
static uint32_t target_w, target_h;
static int use_gl, gl_proven;                       /* the library in use, counted from 1, and whether it has read a picture yet */

/* Which library and card did it, and what went wrong. */
static int no_gl(int nth, const char *why)
{
    const char *(*text)(EGLDisplay, EGLint) = (void *)p_eglQueryString;
    const char *who = egl && text ? text(egl, EGL_VENDOR) : NULL;
    note("Graphics library %d (%s) does not work for this card: %s.", nth, who ? who : "no name", why);
    return 0;
}

/* The nth graphics library that says it can use this card. With NVIDIA's own driver there are two: NVIDIA's and Mesa's, and Mesa's cannot.
 * Returns -1 when there are no more. */
static int start_nth_gl(const char *node, int nth)
{
    void *l = dlopen("libEGL.so.1", RTLD_NOW | RTLD_GLOBAL), *g = dlopen("libGLESv2.so.2", RTLD_NOW | RTLD_GLOBAL);
    if (egl) { p_eglTerminate(egl); egl = NULL; }
    target_w = target_h = 0;
    if (!l || !g) { note("No EGL library: the picture is read without the graphics card."); return -1; }
#define FIND_EGL(f) if (!(p_##f = (__typeof__(p_##f))dlsym(l, #f))) return -1;
#define FIND_GL(f) if (!(p_##f = (__typeof__(p_##f))dlsym(g, #f))) return -1;
    EGL_FNS(FIND_EGL)
    GL_FNS(FIND_GL)
    PFNEGLQUERYDEVICESEXTPROC devices = (void *)p_eglGetProcAddress("eglQueryDevicesEXT");
    PFNEGLQUERYDEVICESTRINGEXTPROC device_text = (void *)p_eglGetProcAddress("eglQueryDeviceStringEXT");
    PFNEGLGETPLATFORMDISPLAYEXTPROC display = (void *)p_eglGetProcAddress("eglGetPlatformDisplayEXT");
    make_image = (void *)p_eglGetProcAddress("eglCreateImageKHR");
    drop_image = (void *)p_eglGetProcAddress("eglDestroyImageKHR");
    image_to_texture = (void *)p_eglGetProcAddress("glEGLImageTargetTexture2DOES");
    if (!devices || !device_text || !display || !make_image || !drop_image || !image_to_texture) return -1;
    EGLDeviceEXT list[16], pick = NULL;
    EGLint n = 0, count = 0;
    int seen = 0;
    devices(16, list, &n);
    for (int i = 0; i < n; i++) {
        const char *path = device_text(list[i], EGL_DRM_DEVICE_FILE_EXT);
        if (path && !strcmp(path, node) && ++seen == nth) pick = list[i];
    }
    if (getenv("VIRTMENU_SOFTWARE_GL"))             /* for tests: the processor stands in for the card */
        for (int i = 0; i < n; i++)
            if (!device_text(list[i], EGL_DRM_DEVICE_FILE_EXT) && nth == 1) pick = list[i];
    if (!pick) return -1;
    egl = display(EGL_PLATFORM_DEVICE_EXT, pick, NULL);
    static const EGLint cfg_want[] = {EGL_SURFACE_TYPE, 0, EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT, EGL_NONE};
    static const EGLint ctx_want[] = {EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE};
    EGLConfig cfg;
    if (!egl) return no_gl(nth, "no display");
    if (!p_eglInitialize(egl, NULL, NULL)) return no_gl(nth, "it does not start");
    if (!p_eglBindAPI(EGL_OPENGL_ES_API) || !p_eglChooseConfig(egl, cfg_want, &cfg, 1, &count) || !count)
        return no_gl(nth, "no OpenGL ES 3");
    EGLContext ctx = p_eglCreateContext(egl, cfg, EGL_NO_CONTEXT, ctx_want);
    if (!ctx || !p_eglMakeCurrent(egl, EGL_NO_SURFACE, EGL_NO_SURFACE, ctx)) return no_gl(nth, "no context");
    static const char *vs = "#version 300 es\nout vec2 at;uniform vec4 crop;void main(){vec2 p=vec2(gl_VertexID&1,gl_VertexID>>1);"
        "at=crop.xy+p*crop.zw;gl_Position=vec4(p*2.0-1.0,0,1);}";
    static const char *fs = "#version 300 es\n#extension GL_OES_EGL_image_external_essl3 : require\nprecision highp float;"
        "in vec2 at;out vec4 c;uniform samplerExternalOES t;uniform int light;"
        "vec3 shown(vec3 v){v=clamp(v,0.0,1.0);return mix(v*12.92,1.055*pow(v,vec3(1.0/2.4))-0.055,step(0.0031308,v));}"
        /* A brightness of 203 nits becomes white, as is usual for ordinary windows on an HDR screen. */
        "vec3 pq(vec3 v){v=pow(clamp(v,0.0,1.0),vec3(1.0/78.84375));"
        "v=pow(max(v-0.8359375,0.0)/(18.8515625-18.6875*v),vec3(1.0/0.1593017578125))*10000.0/203.0;"
        "return mat3(1.6605,-0.1246,-0.0182,-0.5876,1.1329,-0.1006,-0.0728,-0.0083,1.1187)*v;}"
        "void main(){vec4 v=texture(t,at);if(light==1)v.rgb=shown(v.rgb*80.0/203.0);else if(light==2)v.rgb=shown(pq(v.rgb));"
        "c=v.bgra;}";                               /* BGRA in memory */
    GLuint prog = p_glCreateProgram(), vao;
    for (int i = 0; i < 2; i++) {
        GLuint s = p_glCreateShader(i ? GL_FRAGMENT_SHADER : GL_VERTEX_SHADER);
        GLint ok = 0;
        p_glShaderSource(s, 1, i ? &fs : &vs, NULL);
        p_glCompileShader(s);
        p_glGetShaderiv(s, GL_COMPILE_STATUS, &ok);
        if (!ok) return no_gl(nth, i ? "the picture program" : "the corner program");
        p_glAttachShader(prog, s);
    }
    p_glLinkProgram(prog);
    p_glUseProgram(prog);
    crop_at = p_glGetUniformLocation(prog, "crop");
    light_at = p_glGetUniformLocation(prog, "light");
    p_glGenVertexArrays(1, &vao);
    p_glBindVertexArray(vao);
    p_glPixelStorei(GL_PACK_ALIGNMENT, 4);
    note("Reading the screen with %s.", (const char *)p_glGetString(GL_RENDERER));
    return p_glGetError() == GL_NO_ERROR ? 1 : no_gl(nth, "an error at the start");
}

/* The first library after this one that starts. Returns its number, or 0. */
static int start_gl(const char *node, int after)
{
    gl_proven = 0;
    for (int nth = after + 1;; nth++) {
        int ok = start_nth_gl(node, nth);
        if (ok > 0) return nth;
        if (ok < 0) return 0;
    }
}

static int read_with_gl(const struct buffer *b, uint32_t x, uint32_t y, uint32_t w, uint32_t h, uint8_t *out)
{
    static const EGLint fd_at[] = {EGL_DMA_BUF_PLANE0_FD_EXT, EGL_DMA_BUF_PLANE1_FD_EXT, EGL_DMA_BUF_PLANE2_FD_EXT, EGL_DMA_BUF_PLANE3_FD_EXT};
    static const EGLint off_at[] = {EGL_DMA_BUF_PLANE0_OFFSET_EXT, EGL_DMA_BUF_PLANE1_OFFSET_EXT, EGL_DMA_BUF_PLANE2_OFFSET_EXT, EGL_DMA_BUF_PLANE3_OFFSET_EXT};
    static const EGLint pitch_at[] = {EGL_DMA_BUF_PLANE0_PITCH_EXT, EGL_DMA_BUF_PLANE1_PITCH_EXT, EGL_DMA_BUF_PLANE2_PITCH_EXT, EGL_DMA_BUF_PLANE3_PITCH_EXT};
    static const EGLint lo_at[] = {EGL_DMA_BUF_PLANE0_MODIFIER_LO_EXT, EGL_DMA_BUF_PLANE1_MODIFIER_LO_EXT, EGL_DMA_BUF_PLANE2_MODIFIER_LO_EXT, EGL_DMA_BUF_PLANE3_MODIFIER_LO_EXT};
    static const EGLint hi_at[] = {EGL_DMA_BUF_PLANE0_MODIFIER_HI_EXT, EGL_DMA_BUF_PLANE1_MODIFIER_HI_EXT, EGL_DMA_BUF_PLANE2_MODIFIER_HI_EXT, EGL_DMA_BUF_PLANE3_MODIFIER_HI_EXT};
    EGLint a[64], n = 0;
    a[n++] = EGL_WIDTH; a[n++] = (EGLint)b->w;
    a[n++] = EGL_HEIGHT; a[n++] = (EGLint)b->h;
    a[n++] = EGL_LINUX_DRM_FOURCC_EXT; a[n++] = (EGLint)b->format;
    for (int i = 0; i < b->n; i++) {
        a[n++] = fd_at[i]; a[n++] = b->fd[i];
        a[n++] = off_at[i]; a[n++] = (EGLint)b->offset[i];
        a[n++] = pitch_at[i]; a[n++] = (EGLint)b->pitch[i];
        if (b->modifier != DRM_FORMAT_MOD_INVALID) {
            a[n++] = lo_at[i]; a[n++] = (EGLint)(b->modifier & 0xffffffff);
            a[n++] = hi_at[i]; a[n++] = (EGLint)(b->modifier >> 32);
        }
    }
    a[n] = EGL_NONE;
    EGLImageKHR img = make_image(egl, EGL_NO_CONTEXT, EGL_LINUX_DMA_BUF_EXT, NULL, a);
    if (!img) return 0;
    GLuint tex;
    p_glGenTextures(1, &tex);
    if (target_w != w || target_h != h) {
        if (target_w) { p_glDeleteTextures(1, &target); p_glDeleteFramebuffers(1, &fbo); }
        p_glGenTextures(1, &target);
        p_glBindTexture(GL_TEXTURE_2D, target);
        p_glTexStorage2D(GL_TEXTURE_2D, 1, GL_RGBA8, (GLsizei)w, (GLsizei)h);
        p_glGenFramebuffers(1, &fbo);
        p_glBindFramebuffer(GL_FRAMEBUFFER, fbo);
        p_glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, target, 0);
        target_w = w; target_h = h;
    }
    p_glBindTexture(GL_TEXTURE_EXTERNAL_OES, tex);
    p_glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
    p_glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
    image_to_texture(GL_TEXTURE_EXTERNAL_OES, img);
    p_glViewport(0, 0, (GLsizei)w, (GLsizei)h);
    p_glUniform4f(crop_at, (float)x / b->w, (float)y / b->h, (float)w / b->w, (float)h / b->h);
    p_glUniform1i(light_at, b->light);
    p_glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
    p_glReadPixels(0, 0, (GLsizei)w, (GLsizei)h, GL_RGBA, GL_UNSIGNED_BYTE, out);
    GLenum err = p_glGetError();
    p_glDeleteTextures(1, &tex);
    drop_image(egl, img);
    return err == GL_NO_ERROR;
}

static const char *plain_why = "";                 /* what stood in the way the last time, for the log. Without it "cannot be read" could mean anything */

/* Works for plain buffers only, which is what virtual and very simple cards use, and desktops that are drawn by the processor. See plain.h. */
static int read_plain(const struct buffer *b, uint32_t x, uint32_t y, uint32_t w, uint32_t h, uint8_t *out)
{
    int kind = plain_kind(b->format), fast = __builtin_cpu_supports("sse4.1");
    plain_why = !kind ? "unknown colours" : "not a plain layout";
    if ((b->modifier != DRM_FORMAT_MOD_LINEAR && b->modifier != DRM_FORMAT_MOD_INVALID) || !kind) return 0;
    size_t size = b->offset[0] + (size_t)b->pitch[0] * b->h;
    uint8_t *m = mmap(NULL, size, PROT_READ, MAP_SHARED, b->fd[0], 0);
    if (m == MAP_FAILED) { plain_why = strerror(errno); return 0; }
    struct dma_buf_sync s = {DMA_BUF_SYNC_START | DMA_BUF_SYNC_READ};
    ctl(b->fd[0], DMA_BUF_IOCTL_SYNC, &s);
    for (uint32_t i = 0; i < h; i++) {
        uint8_t *to = out + (size_t)i * w * 4;
        const uint8_t *from = m + b->offset[0] + (size_t)(y + i) * b->pitch[0] + (size_t)x * 4;
        if (fast) stream_row(to, from, (size_t)w * 4); else memcpy(to, from, (size_t)w * 4);
        plain_row((uint32_t *)(void *)to, w, kind);
    }
    s.flags = DMA_BUF_SYNC_END | DMA_BUF_SYNC_READ;
    ctl(b->fd[0], DMA_BUF_IOCTL_SYNC, &s);
    munmap(m, size);
    return 1;
}

static int read_buffer(const char *node, const struct buffer *b, uint32_t x, uint32_t y, uint32_t w, uint32_t h, uint8_t *out)
{
    while (use_gl > 0) {
        if (read_with_gl(b, x, y, w, h, out)) { gl_proven = 1; return 1; }
        if (gl_proven) break;                       /* only this picture is odd */
        no_gl(use_gl, "it cannot read the picture");
        use_gl = start_gl(node, use_gl);
    }
    return read_plain(b, x, y, w, h, out);
}

/* ---- writing ---- */

static size_t slot_bytes(uint32_t w, uint32_t h) { return ((size_t)w * h * 4 + 4095) & ~(size_t)4095; }

static void monitor_name(int fd, uint32_t crtc, char name[32]);

/* crtc: the card's output that is copied, for the monitor's name. */
static int start_picture(const struct screen *s, uint32_t crtc, uint32_t w, uint32_t h)
{
    char monitor[32];
    size_t part = pic_size, room;
    if (!further && atomic_load(&common->first)) part = atomic_load(&common->first);
    room = (part - PIC_FRAMES_AT) / slot_bytes(w, h);
    STORE(pic->slots, 0);
    STORE(pic->since, pic->seq);
    monitor_name(s->fd, crtc, monitor);
    pic_names(pic->adapter, s->name, monitor);
    pic->width = w;
    pic->height = h;
    pic->method = use_gl ? PIC_BY_GPU : PIC_BY_GDI;
    pic->latest = 0;
    STORE(pic->fault, room < 2 ? 1 : 0);
    if (room < 2) { note("%ux%u needs more than the %zu MiB of shared memory.", w, h, part >> 20); return 0; }
    STORE(pic->slots, room > PIC_SLOTS ? PIC_SLOTS : (uint32_t)room);
    if (s->there > 1) note("Copying monitor %u of %u, %ux%u, from %s (%s).", s->index + 1, s->there, w, h, s->name, s->node);
    else note("Copying %ux%u from %s (%s).", w, h, s->name, s->node);
    return 1;
}

static void write_picture(const uint8_t *from)
{
    uint32_t n = pic->slots, latest = pic->latest, reading = LOAD(pic->reading), slot = latest;
    for (uint32_t i = 0; i < n; i++) {
        slot = (slot + 1) % n;
        if (slot != latest && slot + 1 != reading) break;
    }
    if (slot == latest || slot + 1 == reading) slot = (latest + 1) % n;
    memcpy(frames + slot * slot_bytes(pic->width, pic->height), from, (size_t)pic->width * pic->height * 4);
    atomic_thread_fence(memory_order_seq_cst);
    __builtin_ia32_sfence();                        /* the fast mapping writes late unless told */
    STORE(pic->latest, slot);
    STORE(pic->seq, pic->seq + 1);
}

static void copy_pointer(int card, const char *node, const struct plane *p, int real)
{
    static uint32_t shown;
    static uint32_t px[256 * 256], small[PIC_CURSOR_MAX * PIC_CURSOR_MAX];
    static long long checked, judged;
    static int wrong;
    int ax = atomic_load(&mine->sent_x), ay = atomic_load(&mine->sent_y);
    long long at = atomic_load(&mine->sent_at), rest = ms() - at;
    int resting = ax >= 0 && rest > 60 && rest < 1000;      /* later, a mouse in the VM may have moved it */
    int right = p->fb && ax - p->x >= -3 && ay - p->y >= -3 && ax - p->x < 64 && ay - p->y < 64;
    if (resting && right)
        wrong = 0;
    else if (resting && at != judged && rest > 500 && !atomic_load(&mine->drawn)) {       /* a busy desktop is late */
        judged = at;
        wrong++;
        if (wrong == 3 && (p->fb || (real && pic->monitors > 1))) {     /* a program may hide it, too. On a virtual screen the desktop often draws it itself */
            if (p->fb) note("The pointer should be at %d, %d but is at %lld, %lld.", ax, ay, (long long)p->x, (long long)p->y);
            else note("The pointer should be at %d, %d but is not shown.", ax, ay);
            atomic_store(&mine->lost, 2);
        }
    }
    if (!p->fb) {
        STORE(pic->cur_visible, 0);
        return;
    }
    /* The kernel does not say which point of the pointer image points. When the pointer rests, it is where the
       window put it. */
    if (resting && right && ax >= p->x && ay >= p->y && (pic->cur_hot_x != (uint32_t)(ax - p->x) || pic->cur_hot_y != (uint32_t)(ay - p->y))) {
        pic->cur_hot_x = (uint32_t)(ax - p->x);
        pic->cur_hot_y = (uint32_t)(ay - p->y);
        STORE(pic->cur_seq, pic->cur_seq + 2);
    }
    pic->cur_x = (int32_t)(p->x + pic->cur_hot_x);
    pic->cur_y = (int32_t)(p->y + pic->cur_hot_y);
    STORE(pic->cur_visible, 1);
    if (p->fb == shown && ms() - checked < 200)     /* a driver may draw a new pointer into the same buffer */
        return;
    struct buffer b;
    if (!get_buffer(card, p->fb, &b)) return;
    if (b.w <= 256 && b.h <= 256 && read_buffer(node, &b, 0, 0, b.w, b.h, (uint8_t *)px)) {
        uint32_t w = b.w < PIC_CURSOR_MAX ? b.w : PIC_CURSOR_MAX, h = b.h < PIC_CURSOR_MAX ? b.h : PIC_CURSOR_MAX;
        static uint32_t before[PIC_CURSOR_MAX * PIC_CURSOR_MAX];
        for (uint32_t y = 0; y < h; y++) memcpy(small + y * w, px + y * b.w, w * 4);
        if (memcmp(before, small, w * h * 4) || pic->cur_w != w) {
            memcpy(before, small, w * h * 4);
            STORE(pic->cur_seq, pic->cur_seq | 1);
            memcpy((uint8_t *)pic + PIC_CURSOR_AT, small, w * h * 4);
            pic->cur_w = w;
            pic->cur_h = h;
            STORE(pic->cur_seq, pic->cur_seq + 1);
        }
        shown = p->fb;
        checked = ms();
    }
    drop_buffer(&b);
}

static void wait_for_refresh(int card)
{
    static long long bad_until;
    if (ms() < bad_until) { nap(16); return; }
    union drm_wait_vblank v = {.request = {.type = _DRM_VBLANK_RELATIVE, .sequence = 1}};
    long long t = ms();
    if (ctl(card, DRM_IOCTL_WAIT_VBLANK, &v) || ms() == t) bad_until = ms() + 10000;     /* not every driver can */
}

/* X11 has one buffer for all monitors, which says where ours is. "found" by the pointer is better, because it counts for the mouse. */
static void tell_place(const struct desk *found, const struct buffer *b, uint32_t x, uint32_t y, uint32_t w, uint32_t h)
{
    struct desk d = *found;
    if (d.w < 1 && (b->w != w || b->h != h)) d = (struct desk){b->w, b->h, x, y};
    if (d.w >= 65536 || d.h >= 65536 || d.x < 0 || d.y < 0) d = (struct desk){0};
    pic->desk_x = (uint16_t)(d.x + 0.5);
    pic->desk_y = (uint16_t)(d.y + 0.5);
    pic->desk_w = (uint16_t)(d.w + 0.5);
    pic->desk_h = (uint16_t)(d.h + 0.5);
}

/* The pointer goes away, to a place, and away again to another one. Where only the second picture differs is the pointer. */
static void keep_look(struct spot *spot, const uint8_t *picture, uint32_t w, uint32_t h)
{
    static uint32_t *before, *with;
    static size_t had;
    int look = atomic_load(&spot->look), step = look % 3;
    size_t size = (size_t)w * h * 4;
    if (look == atomic_load(&spot->looked)) return;
    if (had != size) {
        free(before); free(with);
        before = calloc(1, size);
        with = calloc(1, size);
        had = before && with ? size : 0;
    }
    if (had && step) memcpy(step == 1 ? before : with, picture, size);
    if (!step) {
        const uint32_t *after = (const uint32_t *)picture;
        int left = (int)w, top = (int)h, right = -1, bottom = -1;
        for (int y = 0; had && y < (int)h; y++)
            for (int x = 0; x < (int)w; x++) {
                size_t i = (size_t)y * w + (size_t)x;
                if (with[i] == before[i] || after[i] != before[i]) continue;
                if (x < left) left = x;
                if (x > right) right = x;
                if (y < top) top = y;
                bottom = y;
            }
        int box[4] = {left, top, right, bottom};
        for (int i = 0; i < 4; i++) atomic_store(&spot->box[i], box[i]);
    }
    atomic_store(&spot->looked, look);
}

static int still_wanted(const struct screen *s)
{
    if (!atomic_load(&common->active)) return 0;
    /* A further monitor: its process is ended when that changes. "mine" does not tell that: the first process copies any monitor that was
     * asked for alone, and it once held on to such a one for good. */
    if (further) return 1;
    int there = atomic_load(&common->there);
    return !atomic_load(&common->hold) && atomic_load(&common->chosen) == s->wanted &&
           (!there || ((uint32_t)there == s->there && atomic_load(&common->real) == s->lead));
}

static void copy_screen(struct screen *s)
{
    uint8_t *now = NULL, *last = NULL;
    uint32_t w = 0, h = 0, crtc = 0;
    int fails = 0, fresh = 1, unread = 0;
    struct spot *spot = mine = &common->spot[s->index];
    use_gl = has_3d(s->fd) ? start_gl(s->node, 0) : 0;
    while (still_wanted(s) && fails < 50) {
        struct plane m, c;
        struct buffer b;
        STORE(pic->beat, pic->beat + 1);
        wait_for_refresh(s->fd);
        if (!read_planes(s->fd, s->nth, &m, &c) || !get_buffer(s->fd, m.fb, &b)) {
            fails++;
            nap(20);
            continue;
        }
        b.light = m.light;
        if (m.count != s->here && m.nth != s->nth) {        /* some were switched on or off. The list of them is a second late */
            drop_buffer(&b);
            fails++;
            nap(100);
            continue;
        }
        pic->monitor = s->index;
        pic->cards = (uint32_t)atomic_load(&common->cards);
        pic->main = atomic_load(&common->main);
        STORE(pic->monitors, s->there);
        uint32_t bw = shown_w(&m, b.w), bh = shown_h(&m, b.h);
        uint32_t x = bw == b.w ? 0 : (uint32_t)m.sx, y = bh == b.h ? 0 : (uint32_t)m.sy;
        if (bw != w || bh != h || m.crtc != crtc) {
            w = bw; h = bh; crtc = m.crtc;
            free(now); free(last);
            now = malloc(slot_bytes(w, h));
            last = calloc(1, slot_bytes(w, h));
            if (!now || !last || !start_picture(s, crtc, w, h)) { drop_buffer(&b); nap(1000); break; }
            fresh = 1;
            if (atomic_load(&spot->w) != w || atomic_load(&spot->h) != h) {
                /* What was measured counts for the old size only. What the desktop itself said stays: it was mostly asked just before
                 * this first picture, and without it the mouse would go astray until the desktop is asked the next time. */
                if (!atomic_load(&common->told)) spot->desk = (struct desk){0};
                atomic_store(&spot->lost, 1);
                atomic_store(&spot->w, w);
                atomic_store(&spot->h, h);
            }
        }
        tell_place(&spot->desk, &b, x, y, w, h);
        long long began = us();
        if (read_buffer(s->node, &b, x, y, w, h, now)) {
            fails = unread = 0;
            if (retrying) { retrying = 0; note("The picture can be read again."); }
            if (fresh) note("The picture is %.4s, layout %llx, light %d.", (char *)&b.format, (unsigned long long)b.modifier, b.light);
            if (fresh || memcmp(now, last, (size_t)w * h * 4)) {
                write_picture(now);
                fresh = 0;
                pic->copy_us = (uint32_t)(us() - began);
                uint8_t *t = last; last = now; now = t;
                atomic_store(&spot->changed, ms());
            }
            keep_look(spot, last, w, h);
        } else {
            note("This card's picture format (%.4s, layout %llx) cannot be read: %s.", (char *)&b.format, (unsigned long long)b.modifier, plain_why);
            fails++;
            unread++;
        }
        drop_buffer(&b);
        copy_pointer(s->fd, s->node, &c, s->real);
    }
    if (unread && !strncmp(s->driver, "nvidia", 6) && access("/usr/share/glvnd/egl_vendor.d/10_nvidia.json", F_OK))
        note("NVIDIA's graphics library is missing in this VM. The package is libnvidia-gl, in the version of the driver.");
    if (unread) {                                   /* perhaps a driver was just installed, so look again, but not all the time */
        retrying = 1;
        STORE(pic->fault, 3);
        for (int i = 0; i < 50 && still_wanted(s); i++) { STORE(pic->beat, pic->beat + 1); nap(100); }
    } else if (fails) nap(500);
    free(now);
    free(last);
}

/* ---- keyboard and mouse ---- */

static int keys = -1, tablet = -1;
static uint8_t held[KEY_MAX + 1], held_button[6];
static const int buttons[] = {0, BTN_LEFT, BTN_MIDDLE, BTN_RIGHT, BTN_SIDE, BTN_EXTRA};

static int make_device(const char *name, int is_tablet)
{
    int fd = open("/dev/uinput", O_WRONLY | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0) { note("Keyboard and mouse cannot be passed on: /dev/uinput: %s.", strerror(errno)); return -1; }
    ioctl(fd, UI_SET_EVBIT, EV_KEY);
    for (int i = 1; i <= 5; i++) ioctl(fd, UI_SET_KEYBIT, buttons[i]);
    if (is_tablet) {
        ioctl(fd, UI_SET_EVBIT, EV_ABS);
        for (int axis = ABS_X; axis <= ABS_Y; axis++) {
            struct uinput_abs_setup a = {.code = (uint16_t)axis, .absinfo = {.maximum = 65535}};
            ioctl(fd, UI_ABS_SETUP, &a);
        }
    } else {
        for (int i = 1; i < 248; i++) ioctl(fd, UI_SET_KEYBIT, i);
        ioctl(fd, UI_SET_EVBIT, EV_REL);
        ioctl(fd, UI_SET_RELBIT, REL_X);
        ioctl(fd, UI_SET_RELBIT, REL_Y);
    }
    ioctl(fd, UI_SET_EVBIT, EV_REL);
    ioctl(fd, UI_SET_RELBIT, REL_WHEEL);
    ioctl(fd, UI_SET_RELBIT, REL_HWHEEL);
    ioctl(fd, UI_SET_RELBIT, REL_WHEEL_HI_RES);
    ioctl(fd, UI_SET_RELBIT, REL_HWHEEL_HI_RES);
    struct uinput_setup u = {.id = {BUS_VIRTUAL, 0x1af4, (uint16_t)(is_tablet ? 2 : 1), 1}};
    snprintf(u.name, sizeof u.name, "%s", name);
    if (ioctl(fd, UI_DEV_SETUP, &u) || ioctl(fd, UI_DEV_CREATE)) { close(fd); return -1; }
    return fd;
}

static void emit(int fd, int type, int code, int value)
{
    struct input_event e = {.type = (uint16_t)type, .code = (uint16_t)code, .value = value};
    if (fd >= 0 && write(fd, &e, sizeof e) < 0) note("The VM did not take a key: %s.", strerror(errno));
}

static void tablet_to(double u, double v)           /* 0 to 1, across the whole desktop */
{
    emit(tablet, EV_ABS, ABS_X, (int)(u * 65535 + 0.5));
    emit(tablet, EV_ABS, ABS_Y, (int)(v * 65535 + 0.5));
    emit(tablet, EV_SYN, SYN_REPORT, 0);
}

/* The monitor that a place is on, from 0. */
static uint32_t aimed_at(const struct pic_input *e)
{
    return e->c > 0 && e->c <= 16 ? (uint32_t)e->c - 1 : pic ? pic->monitor & 15 : 0;
}

void play(const struct pic_input *e)
{
    static int wheel[2];
    static int last = -1;                           /* clicks belong to the device that moved */
    if (last < 0) last = tablet;
    switch (e->type & 0xffff) {
    case IN_MOVE_TO: {
        struct spot *to = &common->spot[aimed_at(e)];
        uint32_t w = atomic_load(&to->w), h = atomic_load(&to->h);
        struct desk d = to->desk;
        if (!w || !h) return;
        if (d.w < 0) return;                        /* the desktop does not use this monitor, so the pointer cannot go there */
        tablet_to((e->a + 0.5 + d.x) / (d.w ? d.w : w), (e->b + 0.5 + d.y) / (d.h ? d.h : h));
        for (int i = 0; i < 16; i++)
            if (&common->spot[i] != to) atomic_store(&common->spot[i].sent_x, -1);
        atomic_store(&to->sent_x, e->a);
        atomic_store(&to->sent_y, e->b);
        atomic_store(&to->sent_at, ms());
        last = tablet;
        break;
    }
    case IN_MOVE_FAR:
        emit(tablet, EV_ABS, ABS_X, e->a);
        emit(tablet, EV_ABS, ABS_Y, e->b);
        emit(tablet, EV_SYN, SYN_REPORT, 0);
        last = tablet;
        break;
    case IN_MOVE_BY:
        emit(keys, EV_REL, REL_X, e->a);
        emit(keys, EV_REL, REL_Y, e->b);
        emit(keys, EV_SYN, SYN_REPORT, 0);
        for (int i = 0; i < 16; i++) atomic_store(&common->spot[i].sent_x, -1);
        last = keys;
        break;
    case IN_BUTTON:
        if (e->a < 1 || e->a > 5) return;
        held_button[e->a] = e->b != 0;
        emit(last, EV_KEY, buttons[e->a], e->b != 0);
        emit(last, EV_SYN, SYN_REPORT, 0);
        break;
    case IN_WHEEL:
        for (int i = 0; i < 2; i++) {
            int v = i ? e->b : e->a;
            if (!v) continue;
            emit(last, EV_REL, i ? REL_HWHEEL_HI_RES : REL_WHEEL_HI_RES, v);
            wheel[i] += v;
            if (wheel[i] / 120) emit(last, EV_REL, i ? REL_HWHEEL : REL_WHEEL, wheel[i] / 120);
            wheel[i] %= 120;
        }
        emit(last, EV_SYN, SYN_REPORT, 0);
        break;
    case IN_MONITOR:
        atomic_store(&common->chosen, e->b || e->a < 0 ? 0 : (uint32_t)e->a);
        atomic_store(&common->all, e->b == 1);
        break;
    case IN_MAIN:
        if (e->a >= 0 && e->a < 16) atomic_store(&common->make_main, (uint32_t)e->a + 1);
        break;
    case IN_PLACE:
        if (e->a >= 0 && e->a < PIC_HEADS) {
            atomic_store(&common->shown_at[e->a][0], e->b);
            atomic_store(&common->shown_at[e->a][1], e->c);
        } else if (e->a == PLACE_DONE) atomic_store(&common->place, 1);
        break;
    case IN_ONLY: {
        /* "As it is" comes every second, too. It must not wipe out a wish to bring the screen back that nobody has had time for yet. */
        int was = atomic_load(&common->only);
        if (e->a == ONLY_CARD_NOW) atomic_store(&common->again, 1);
        if (e->a == ONLY_CARD || e->a == ONLY_CARD_NOW) atomic_store(&common->only, ONLY_CARD);
        else if (e->a == ONLY_BOTH || e->a == ONLY_SAME) atomic_store(&common->only, e->a);
        else if (was != ONLY_BOTH) atomic_compare_exchange_strong(&common->only, &was, ONLY_AS_IT_IS);
        break;
    }
    case IN_KEY: {
        uint32_t code = e->type >> 16;              /* the window sends the Linux number along */
        if (!code || code >= 248) return;
        held[code] = e->b != 0;
        emit(keys, EV_KEY, (int)code, e->b != 0);
        emit(keys, EV_SYN, SYN_REPORT, 0);
        break;
    }
    }
}

void let_go(void)
{
    for (int i = 1; i < 248; i++)
        if (held[i]) play(&(struct pic_input){IN_KEY | (uint32_t)i << 16, 0, 0, 0});
    for (int i = 1; i <= 5; i++)
        if (held_button[i]) play(&(struct pic_input){IN_BUTTON, i, 0, 0});
}

/* The widths and heights of all monitors that are on in this VM. */
static int monitors(int (*size)[2], int most)
{
    int n = 0;
    for (int i = 0; i < 16; i++) {
        char node[64];
        uint32_t ids[64];
        snprintf(node, sizeof node, "/dev/dri/card%d", i);
        int fd = open(node, O_RDWR | O_CLOEXEC);
        if (fd < 0) continue;
        ctl(fd, DRM_IOCTL_DROP_MASTER, NULL);
        struct drm_mode_card_res r = {.crtc_id_ptr = PTR(ids), .count_crtcs = 64};
        if (!ctl(fd, DRM_IOCTL_MODE_GETRESOURCES, &r))
            for (uint32_t j = 0; j < r.count_crtcs && j < 64; j++) {
                struct drm_mode_crtc c = {.crtc_id = ids[j]};
                if (ctl(fd, DRM_IOCTL_MODE_GETCRTC, &c) || !c.mode_valid || n == most) continue;
                size[n][0] = c.mode.hdisplay;
                size[n++][1] = c.mode.vdisplay;
            }
        close(fd);
    }
    return n;
}

struct view { int card, drawn; uint32_t nth, index, w, h; };    /* the monitor that is measured. drawn: the pointer is in its picture */
static int plane_seen;                              /* the driver showed a pointer while we looked for it */

/* The desktop itself has said where its monitors are. Measuring takes up to a minute, and the mouse of the person at the window waits all
 * that time. A desktop that is just starting answers in the middle of it, and its answer is exact, so measuring stops then. */
static int is_told(void) { return atomic_load(&common->told); }

/* Keeps a place that was measured or worked out, but never over the one that the desktop itself has given. */
static void set_place(struct spot *s, struct desk d) { if (!is_told()) s->desk = d; }

/* Has the monitor's process keep a picture of it: 1, 2, then 0 to compare. */
static int look(struct spot *s, int step)
{
    int next = atomic_load(&s->look) + 1;
    while (next % 3 != step) next++;
    atomic_store(&s->look, next);
    for (long long end = ms() + 1500; ms() < end; nap(4))
        if (atomic_load(&s->looked) == next) return 1;
    return 0;
}

/* The same as try_at() where the pointer is part of the picture. */
static int try_drawn(const struct view *at, int patience, double u, double v, double *x, double *y)
{
    struct spot *s = &common->spot[at->index];
    for (int step = 1; step <= 3; step++) {
        if (is_told()) return 0;
        long long began = ms(), last;
        double away = step == 1 ? 0.31 : step == 2 ? 0 : 0.19;
        tablet_to(u < 0.5 ? u + away : u - away, v < 0.5 ? v + away : v - away);
        do {                                        /* until the picture has changed and is quiet again, or did not change at all */
            nap(8);
            last = atomic_load(&s->changed);
        } while (ms() - began < 150 * patience && (last < began || ms() - last < 35 * patience));
        if (!look(s, step % 3)) return 0;
    }
    int box[4];
    for (int i = 0; i < 4; i++) box[i] = atomic_load(&s->box[i]);
    if (box[2] - box[0] < 4 || box[3] - box[1] < 6 || box[2] - box[0] > 128 || box[3] - box[1] > 128) return 0;    /* nothing, or something else moved */
    *x = box[0];
    *y = box[1];
    return 1;
}

/* Put the pointer somewhere and see where it shows on our monitor. */
static int try_at(const struct view *at, int patience, double u, double v, double *x, double *y)
{
    struct plane m, c;
    if (is_told()) return 0;
    if (at->drawn) return try_drawn(at, patience, u, v, x, y);
    int64_t bx = INT64_MIN, by = 0;
    int same = 0, was = read_planes(at->card, at->nth, &m, &c) && c.fb;
    int64_t wx = was ? c.x : 0, wy = was ? c.y : 0;
    tablet_to(u, v);
    nap(40 * patience);
    for (long long end = ms() + 160 * patience; ms() < end; nap(12)) {
        if (!read_planes(at->card, at->nth, &m, &c)) return 0;
        if (c.fb) plane_seen = 1;
        if (was && c.x == wx && c.y == wy) continue;        /* late, or on another monitor: some desktops leave it where it was then */
        if (!c.fb || c.x <= -128 || c.y <= -128 || c.x >= at->w || c.y >= at->h) { same = 0; continue; }
        same = c.x == bx && c.y == by ? same + 1 : 0;
        bx = c.x;
        by = c.y;
        if (same == 3) { *x = (double)bx; *y = (double)by; return 1; }
    }
    return 0;
}

/* The whole desktop is often as wide or high as some monitors together. That is more exact than the measurement. */
static double snap_whole(double whole, double ours, int (*size)[2], int n, int axis)
{
    double best = whole, off = whole * 0.006 + 1;
    for (int set = 0; set < 1 << n; set++) {
        double sum = 0;
        for (int i = 0; i < n; i++) sum += set >> i & 1 ? size[i][axis] : 0;
        if (sum >= ours && fabs(sum - whole) < off) { best = sum; off = fabs(sum - whole); }
    }
    return best;
}

/* Where our monitor starts on the desktop. "start" also holds the few pixels between the corner of the pointer's image and
 * its tip, so take the likely place that fits. The tip is known once one monitor was in a likely place. */
static double snap(double start, double whole, double ours, int (*size)[2], int n, int axis, double *tip)
{
    double usual = *tip > -4 ? *tip : 4;
    if (whole < ours) return start - usual;         /* not a layout of monitors, but it can still be made to fit */
    double best = start - usual, off = 1e9, tries[2 + 2 * 8] = {0, whole - ours};
    int t = 2;
    for (int i = 0; i < n && i < 8; i++) {
        tries[t++] = size[i][axis];
        tries[t++] = whole - ours - size[i][axis];
    }
    for (int i = 0; i < t; i++) {
        double d = start - tries[i], far = *tip > -4 ? fabs(d - *tip) : d;
        if (tries[i] >= 0 && tries[i] <= whole - ours + 1 && d > -4 && d < 40 && far < off) { best = tries[i]; off = far; }
    }
    if (off < 1e9 && *tip <= -4) *tip = start - best;
    return best < 0 ? 0 : best > whole - ours ? whole - ours : best;
}

/* Is this place on a monitor that was measured already? */
static int is_elsewhere(uint32_t index, double u, double v)
{
    for (uint32_t i = 0; i < 16; i++) {
        const struct spot *s = &common->spot[i];
        const struct desk *d = &s->desk;
        if (i == index || d->w < 1 || d->h < 1) continue;
        double x = u * d->w - d->x, y = v * d->h - d->y;
        if (x >= 0 && y >= 0 && x < atomic_load(&s->w) && y < atomic_load(&s->h)) return 1;
    }
    return 0;
}

/* At the very edge the pointer may only be stuck there, on its way to a place where no monitor is. */
static int is_inside(const struct view *on, double x, double y) { return x > 1 && y > 1 && x < on->w - 16.0 && y < on->h - 16.0; }

/* Two points far apart are more exact. Twice the same scale, or the desktop was late. */
static int refine_scale(const struct view *on, int patience, double *u, double *v, double *x, double *y, double x2, double y2, double du, double dv,
                        double *kx, double *ky)
{
    double w = on->w, h = on->h, bx = 0, by = 0;
    for (int i = 0;; i++) {
        *kx = (x2 - *x) / du;
        *ky = (y2 - *y) / dv;
        if (!(*kx > w * 0.2 && *ky > h * 0.2 && *kx < w * 20 && *ky < h * 20)) return 0;
        if (i == 2) return fabs(*kx - bx) < bx * 0.03 && fabs(*ky - by) < by * 0.03;
        bx = *kx;
        by = *ky;
        double u1 = *u + (w * 0.15 - *x) / bx, v1 = *v + (h * 0.15 - *y) / by;
        du = w * (i ? 0.7 : 0.65) / bx;             /* never quite the same place, or a late pointer could not be told from one that is there */
        dv = h * (i ? 0.7 : 0.65) / by;
        if (!try_at(on, patience, u1, v1, x, y) || !try_at(on, patience, u1 + du, v1 + dv, &x2, &y2)) return 0;
        *u = u1;
        *v = v1;
    }
}

/* Moves the pointer until two far points are known: at u, v it shows at x, y, and du, dv further kx, ky pixels per whole. */
static int find_scale(const struct view *on, int patience, double *u, double *v, double *x, double *y, double *kx, double *ky)
{
    static const double at[] = {0.75, 0.25, 0.5, 0.9, 0.1};
    double x2, y2;
    for (int i = 0, wrong = 0; i < 25 && wrong < 4 && !is_told(); i++) {      /* the middle row first */
        if (i == 10 && !on->drawn && !plane_seen) return 0;
        *u = at[i % 5];
        *v = at[(i / 5 + 2) % 5];
        if (is_elsewhere(on->index, *u, *v)) continue;
        if (!try_at(on, patience, *u, *v, x, y) || !is_inside(on, *x, *y)) continue;
        double du = *x < on->w / 2.0 ? 0.04 : -0.04, dv = *y < on->h / 2.0 ? 0.04 : -0.04;
        if (!try_at(on, patience, *u + du, *v + dv, &x2, &y2) || !is_inside(on, x2, y2) || fabs(x2 - *x) <= 3 || fabs(y2 - *y) <= 3) continue;
        if (refine_scale(on, patience, u, v, x, y, x2, y2, du, dv, kx, ky)) return 1;
        wrong++;
    }
    return 0;
}

/* No desktop tells a program like this how its monitors are arranged, so find out by moving the pointer. off: it was in the wrong place. */
static int measure_monitor(uint32_t index, int off, int hurry)
{
    struct spot *spot = &common->spot[index];
    struct view on = {.index = index, .w = atomic_load(&spot->w), .h = atomic_load(&spot->h)};
    int size[8][2], n = monitors(size, 8), found = 0;
    double u, v, x, y, kx, ky, w = on.w, h = on.h;
    struct screen s;
    struct desk desk = {0};
    static double tip[2] = {-9, -9};
    if ((n < 2 && !off) || tablet < 0 || !on.w || !on.h || !find_screen(&s, index, 1)) {
        set_place(spot, desk);
        return 1;
    }
    on.card = s.fd;
    on.nth = s.nth;
    set_place(spot, desk);
    plane_seen = 0;
    if (!atomic_load(&spot->drawn))
        found = find_scale(&on, 1, &u, &v, &x, &y, &kx, &ky);
    if (!found && !plane_seen) {
        on.drawn = 1;
        for (int patience = 1; patience <= (hurry ? 1 : 3) && !found; patience += 2)
            found = find_scale(&on, patience, &u, &v, &x, &y, &kx, &ky);
        on.drawn = 0;
        atomic_store(&spot->drawn, found);
    }
    if (!found && !hurry && plane_seen)
        found = find_scale(&on, 4, &u, &v, &x, &y, &kx, &ky);
    if (is_told()) {
        note("The desktop has said where its monitors are, so measuring with the pointer stops.");
        found = 1;
    } else if (found) {
        desk.w = snap_whole(kx, w, size, n, 0);
        desk.h = snap_whole(ky, h, size, n, 1);
        desk.x = snap(desk.w * u - x, desk.w, w, size, n, 0, &tip[0]);
        desk.y = snap(desk.h * v - y, desk.h, h, size, n, 1, &tip[1]);
        note("Measured with the pointer: monitor %u is at %.0f, %.0f of a desktop of %.0f x %.0f.", index + 1, desk.x, desk.y, desk.w, desk.h);
    } else
        note("The pointer was not found on monitor %u, so its place could not be measured.", index + 1);
    set_place(spot, desk);
    close(s.fd);
    close_cards();
    return found;
}

/* When all other monitors were measured, the one that is left has the part of the desktop that they leave free. A virtual screen needs
 * this, because most desktops draw the pointer into its picture, where it cannot be followed. Returns 2 when there is no other place. */
static int infer_place(uint32_t index, uint32_t there)
{
    struct spot *s = &common->spot[index];
    double w = atomic_load(&s->w), h = atomic_load(&s->h), left = 1, top = 1, right = 0, bottom = 0, ref_w = 0, ref_h = 0;
    struct { double x, y, w, h; } at[16];
    if (!w || !h || there < 2 || there > 16) return 0;
    for (uint32_t i = 0; i < there; i++) {
        const struct desk *d = &common->spot[i].desk;
        if (i == index) continue;
        if (d->w < 1 || d->h < 1) return 0;
        at[i].x = d->x / d->w; at[i].w = atomic_load(&common->spot[i].w) / d->w;
        at[i].y = d->y / d->h; at[i].h = atomic_load(&common->spot[i].h) / d->h;
        left = fmin(left, at[i].x); right = fmax(right, at[i].x + at[i].w);
        top = fmin(top, at[i].y); bottom = fmax(bottom, at[i].y + at[i].h);
        if (!ref_w) { ref_w = d->w; ref_h = d->h; }
    }
    int beside = left > 0.01 ? -1 : right < 0.99 ? 1 : 0, above = top > 0.01 ? -1 : bottom < 0.99 ? 1 : 0;
    if (!beside && !above) return 0;
    double fw = w / ref_w, fh = h / ref_h, free_w = beside < 0 ? left : 1 - right, free_h = above < 0 ? top : 1 - bottom;
    /* The desktop may show this monitor at another scale. It fills the free part then, if nothing else explains the size. */
    double scale = beside && !above ? free_w / fw : above && !beside ? free_h / fh : 1;
    if (!(scale > 0.24 && scale < 4.1)) return 0;
    fw *= scale;
    fh *= scale;
    if (fw > 1.01 || fh > 1.01) return 0;
    double x = beside > 0 ? 1 - fw : 0, y = above > 0 ? 1 - fh : 0;
    for (uint32_t i = 0; i < there; i++) {
        if (i == index) continue;
        double across = fmin(x + fw, at[i].x + at[i].w) - fmax(x, at[i].x), down = fmin(y + fh, at[i].y + at[i].h) - fmax(y, at[i].y);
        if (across > 0.01 && down > 0.01) return 0;
    }
    set_place(s, (struct desk){w / fw, h / fh, x * w / fw, y * h / fh});
    return (beside && above) || (beside ? fh : fw) > 0.99 ? 2 : 1;
}

/* When the mouse is first used, not when a window only looks. When every monitor is shown, all of them are measured then, so that the
 * pointer hops around only once. What was measured before still counts while the monitors are the same. */
static void measure_desktop(uint32_t aim)
{
    static int known[8][2], known_n;
    static long long measured[16], pause[16];
    static unsigned arranged;
    if (atomic_load(&common->told)) return;
    if (atomic_load(&common->arranged) != arranged) {
        arranged = atomic_load(&common->arranged);
        known_n = -1;
        for (int i = 0; i < 16; i++) atomic_store(&common->spot[i].lost, 1);
    }
    int size[8][2] = {{0}}, n, checked = 0;
    uint32_t to = atomic_load(&common->all) ? (uint32_t)atomic_load(&common->there) : aim + 1, from = to == aim + 1 ? aim : 0;
    if (to > 16) to = 16;
    struct monitor list[16];
    int on = 0;
    for (uint32_t i = from; i < to && !is_told(); i++) {
        struct spot *s = &common->spot[i];
        int why = atomic_load(&s->lost);
        if (!why || !atomic_load(&s->w) || (why == 2 && ms() - measured[i] < (pause[i] ? pause[i] : 10000))) continue;
        if (!checked++) {
            n = monitors(size, 8);
            on = find_monitors(list, 16);
            if (n != known_n || memcmp(size, known, sizeof known)) {
                for (int j = 0; j < 16; j++) set_place(&common->spot[j], (struct desk){0});
                for (int j = 0; j < n; j++) note("Monitor %d of %d: %d x %d.", j + 1, n, size[j][0], size[j][1]);
                memcpy(known, size, sizeof known);
                known_n = n;
            }
        }
        struct desk old = s->desk;
        atomic_store(&s->lost, 0);
        if (why == 1 && old.w > 0 && !atomic_load(&s->drawn)) continue;      /* a drawn pointer cannot tell when it is in the wrong place */
        int virtual = i < (uint32_t)on && !list[i].real && list[0].real, sure = virtual ? infer_place(i, (uint32_t)on) : 0;
        if (sure < 2) {
            struct desk likely = s->desk;
            if (!measure_monitor(i, why == 2, virtual)) {
                if (sure) set_place(s, likely);
                else if (why == 2) set_place(s, old);       /* a program hides it */
            } else
                sure = 0;
        }
        if (sure) note("Monitor %u has the free part of the desktop: it is at %.0f, %.0f of %.0f x %.0f.", i + 1, s->desk.x, s->desk.y, s->desk.w, s->desk.h);
        measured[i] = ms();
        int same = fabs(old.w - s->desk.w) < 3 && fabs(old.h - s->desk.h) < 3 && fabs(old.x - s->desk.x) < 3 && fabs(old.y - s->desk.y) < 3;
        pause[i] = why == 2 && same ? (pause[i] ? pause[i] : 10000) * 6 : 10000;     /* then something else moves it */
    }
    /* A real monitor can fail too: the pointer is not always drawn where it can be followed. Without a place its clicks would be spread over
     * the whole desktop and land further off the further down they are. So work it out from the others, once all of those are known. This
     * comes after the loop, because the one that failed can be the first. */
    for (uint32_t i = from; checked && i < to && !is_told(); i++) {
        struct spot *s = &common->spot[i];
        if (s->desk.w < 1 && infer_place(i, (uint32_t)on))
            note("Monitor %u takes the free part of the desktop, going by the others: it is at %.0f, %.0f of %.0f x %.0f.",
                 i + 1, s->desk.x, s->desk.y, s->desk.w, s->desk.h);
    }
}

static pid_t heads;                                 /* the process that looks after the further monitors */

static void *input_thread(void *unused)
{
    (void)unused;
    uint32_t beat = LOAD(pic->host_beat);
    long long heard = 0;
    uint32_t aim = 0;
    for (;;) {
        long long now = ms();
        if (LOAD(pic->host_beat) != beat) {
            beat = LOAD(pic->host_beat);
            if (!atomic_load(&common->active)) {
                STORE(pic->in_tail, LOAD(pic->in_head));
                for (int i = 0; i < 16; i++) atomic_store(&common->spot[i].lost, 1);
                atomic_store(&common->all, 0);          /* it asks for all if it knows how to show them */
                atomic_store(&common->active, 1);
                note("A window opened.");
            }
            heard = now;
        } else if (now - heard > 2000 && atomic_exchange(&common->active, 0)) {
            let_go();
            note("The window closed.");
        }
        if (heads > 0 && waitpid(heads, NULL, WNOHANG) == heads) _exit(1);      /* the service starts it all again */
        if (!atomic_load(&common->active)) {
            STORE(pic->beat, pic->beat + 1);
            nap(50);
            continue;
        }
        uint32_t tail = pic->in_tail, head = LOAD(pic->in_head);
        if (head - tail > PIC_INPUTS) tail = head;
        int moves = 0;
        for (uint32_t i = tail; i != head; i++) {
            const struct pic_input *e = &((struct pic_input *)((uint8_t *)pic + PIC_INPUT_AT))[i % PIC_INPUTS];
            if ((e->type & 0xffff) == IN_MOVE_TO) { aim = aimed_at(e); moves = 1; }
        }
        if (moves && LOAD(pic->slots)) measure_desktop(aim);
        while (tail != head) {
            struct pic_input e = ((struct pic_input *)((uint8_t *)pic + PIC_INPUT_AT))[tail % PIC_INPUTS];
            play(&e);
            tail++;
        }
        if (tail != pic->in_tail) STORE(pic->in_tail, tail);
        nap(1);
    }
    return NULL;
}

/* ---- still pictures of every monitor, for All Shot ---- */

/* The name of the plug that a screen is connected to, such as HDMI-A-1. */
static void plug_name(int fd, uint32_t crtc, char *name, size_t size)
{
    static const char *types[] = {"Monitor", "VGA", "DVI-I", "DVI-D", "DVI-A", "Composite", "SVIDEO", "LVDS", "Component", "DIN",
                                  "DP", "HDMI-A", "HDMI-B", "TV", "eDP", "Virtual", "DSI", "DPI", "Writeback", "SPI", "USB"};
    uint32_t ids[64];
    struct drm_mode_card_res r = {.connector_id_ptr = PTR(ids), .count_connectors = 64};
    snprintf(name, size, "Monitor");
    if (ctl(fd, DRM_IOCTL_MODE_GETRESOURCES, &r)) return;
    for (uint32_t i = 0; i < r.count_connectors && i < 64; i++) {
        struct drm_mode_modeinfo mode;
        struct drm_mode_get_connector c = {.connector_id = ids[i], .count_modes = 1, .modes_ptr = PTR(&mode)};  /* 1: do not probe */
        if (ctl(fd, DRM_IOCTL_MODE_GETCONNECTOR, &c) || !c.encoder_id) continue;
        struct drm_mode_get_encoder e = {.encoder_id = c.encoder_id};
        if (ctl(fd, DRM_IOCTL_MODE_GETENCODER, &e) || e.crtc_id != crtc) continue;
        snprintf(name, size, "%s-%u", c.connector_type < sizeof types / sizeof *types ? types[c.connector_type] : "Monitor",
                 c.connector_type_id);
        return;
    }
}

/* Reads a block of data that the kernel keeps, such as the EDID, and returns its size, or 0. The kernel only fills the memory when it is asked with exactly the right size, and
 * otherwise says no more than that size, without an error. So it is asked twice. */
static uint32_t read_blob(int fd, uint32_t id, void *to, uint32_t room)
{
    struct drm_mode_get_blob b = {.blob_id = id};
    if (ctl(fd, DRM_IOCTL_MODE_GETPROPBLOB, &b) || !b.length || b.length > room) return 0;
    uint32_t size = b.length;
    b.data = PTR(to);
    return ctl(fd, DRM_IOCTL_MODE_GETPROPBLOB, &b) || b.length != size ? 0 : size;      /* another monitor can have come in between */
}

/* What the monitor on this output calls itself, such as "LG TV SSCR2", or "". The monitor tells its card that in a block of 128 bytes (EDID),
 * which has room for four notes. Only a note that starts with three zeros and 0xfc is its name. The kernel keeps the block, so the monitor
 * itself is not asked, which could make it flicker. */
static void monitor_name(int fd, uint32_t crtc, char name[32])
{
    uint32_t ids[64];
    struct drm_mode_card_res r = {.connector_id_ptr = PTR(ids), .count_connectors = 64};
    name[0] = 0;
    if (ctl(fd, DRM_IOCTL_MODE_GETRESOURCES, &r)) return;
    for (uint32_t i = 0; i < r.count_connectors && i < 64; i++) {
        struct drm_mode_modeinfo mode;
        uint32_t props[64];
        uint64_t values[64];
        struct drm_mode_get_connector c = {.connector_id = ids[i], .count_modes = 1, .modes_ptr = PTR(&mode), .count_props = 64,
                                           .props_ptr = PTR(props), .prop_values_ptr = PTR(values)};     /* 1 mode: do not probe */
        if (ctl(fd, DRM_IOCTL_MODE_GETCONNECTOR, &c) || !c.encoder_id) continue;
        struct drm_mode_get_encoder e = {.encoder_id = c.encoder_id};
        if (ctl(fd, DRM_IOCTL_MODE_GETENCODER, &e) || e.crtc_id != crtc) continue;
        for (uint32_t j = 0; j < c.count_props && j < 64; j++) {
            struct drm_mode_get_property q = {.prop_id = props[j]};
            uint8_t edid[2048];
            if (ctl(fd, DRM_IOCTL_MODE_GETPROPERTY, &q) || strcmp(q.name, "EDID") || !values[j]) continue;
            if (read_blob(fd, (uint32_t)values[j], edid, sizeof edid) < 128) return;
            for (const uint8_t *n = edid + 54; n < edid + 126; n += 18) {
                if (n[0] || n[1] || n[2] || n[3] != 0xfc) continue;
                int at = 0;
                for (; at < 13 && n[5 + at] >= ' ' && n[5 + at] < 127; at++) name[at] = (char)n[5 + at];
                while (at && name[at - 1] == ' ') at--;
                name[at] = 0;
                return;
            }
        }
        return;
    }
}

static int take_places(const struct monitor *list, int n, int afresh, uint32_t *made);

static void plug_marks(int fd, uint32_t crtc, uint32_t *id, char edid[17]);

/* desk: where the monitor sits on the desktop, or NULL */
static int shoot_plane(int fd, const char *node, const struct plane *p, uint32_t index, const struct desk *desk)
{
    struct buffer b;
    char name[64], text[200], edid[17];
    int ok = 0;
    uint32_t id;
    plug_marks(fd, p->crtc, &id, edid);             /* All Shot finds the monitor in the arrangement by this */
    memset(link_marks, 0, sizeof link_marks);
    size_t marks = *edid ? (size_t)snprintf(link_marks, sizeof link_marks, "E=%s", edid) + 1 : 0;
    memcpy(link_marks + marks, "C=1", 3);           /* the kernel's picture is the finished one, so a window that covers the monitor is in it */
    plug_name(fd, p->crtc, name, sizeof name);
    if (!get_buffer(fd, p->fb, &b)) {
        snprintf(text, sizeof text, "%s: the graphics driver does not let the screen be read.", name);
        link_text(text);
        return 0;
    }
    uint32_t w = shown_w(p, b.w), h = shown_h(p, b.h);
    uint32_t x = w == b.w ? 0 : (uint32_t)p->sx, y = h == b.h ? 0 : (uint32_t)p->sy;    /* monitors may share a buffer */
    uint8_t *out = malloc((size_t)w * h * 4);
    b.light = p->light;
    link_desk = desk ? (uint32_t)lround(desk->w) | (uint32_t)lround(desk->h) << 16 : 0;
    if (out && read_buffer(node, &b, x, y, w, h, out))
        ok = link_picture(index, w, h, desk ? (int32_t)lround(desk->x) : (int32_t)x, desk ? (int32_t)lround(desk->y) : (int32_t)y, name, out);
    else {
        snprintf(text, sizeof text, "%s: this picture format (%.4s, layout %llx) cannot be read.", name, (char *)&b.format,
                 (unsigned long long)b.modifier);
        link_text(text);
    }
    free(out);
    drop_buffer(&b);
    return ok;
}

static void shoot(void)
{
    uint32_t done = 0;
    int cards = 0;
    struct monitor list[16];
    int n = find_monitors(list, 16), told = take_places(list, n, 0, NULL) == 1;     /* it runs in a process of its own, so "common" is, too */
    alarm(25);                                      /* the desktop may have taken long to answer */
    for (int i = 0; i < 16; i++) {
        char node[64];
        uint32_t ids[128];
        struct plane p;
        snprintf(node, sizeof node, "/dev/dri/card%d", i);
        int fd = open(node, O_RDWR | O_CLOEXEC);
        if (fd < 0) continue;
        cards++;
        ctl(fd, DRM_IOCTL_DROP_MASTER, NULL);       /* the first to open a card would own it */
        struct drm_set_client_cap planes = {DRM_CLIENT_CAP_UNIVERSAL_PLANES, 1}, atomic = {DRM_CLIENT_CAP_ATOMIC, 1};
        ctl(fd, DRM_IOCTL_SET_CLIENT_CAP, &planes);
        ctl(fd, DRM_IOCTL_SET_CLIENT_CAP, &atomic);
        struct drm_mode_get_plane_res r = {.plane_id_ptr = PTR(ids), .count_planes = 128};
        use_gl = -1;
        if (!ctl(fd, DRM_IOCTL_MODE_GETPLANERESOURCES, &r))
            for (uint32_t j = 0; j < r.count_planes && j < 128; j++)
                if (read_plane(fd, ids[j], &p) && p.primary) {
                    if (use_gl < 0) use_gl = has_3d(fd) ? start_gl(node, 0) : 0;
                    const struct desk *desk = NULL;
                    for (int k = 0; told && k < n && !desk; k++)
                        if (list[k].crtc == p.crtc && !strcmp(list[k].node, node)) desk = &common->spot[k].desk;
                    if (desk && desk->w < 0) continue;      /* it still shows an old picture, but the desktop does not use it */
                    if (desk && (desk->w < 1 || desk->h < 1 || desk->w > 65535 || desk->h > 65535)) desk = NULL;
                    done += (uint32_t)shoot_plane(fd, node, &p, done, desk);
                }
        close(fd);
    }
    if (!done)
        link_text(cards ? "No monitor of this VM is on. It may be asleep." : "This VM has no graphics card that shows anything.");
}

int run_stills(void)
{
    signal(SIGPIPE, SIG_IGN);
    for (;;) {
        link_wait();
        note("Taking pictures.");
        pid_t child = fork();                       /* whatever a graphics driver leaves behind goes with it */
        if (!child) {
            alarm(25);
            shoot();
            link_end();
            _exit(0);
        }
        link_close();
        int how;
        if (child > 0 && waitpid(child, &how, 0) > 0 && how) note("Taking pictures failed (%d).", how);
    }
}

/* ---- the mouse and keyboard of the computer around the VM ---- */

int start_playing(void)
{
    if (keys >= 0 && tablet >= 0) return 1;
    if (system("modprobe uinput 2>/dev/null")) { /* built into the kernel, or opening it says why */ }
    if (keys < 0) keys = make_device("Virt Menu shared keyboard and mouse", 0);
    if (tablet < 0) tablet = make_device("Virt Menu shared pointer", 1);
    return keys >= 0 && tablet >= 0;
}

/* Which monitor is where is not known here. Side by side is a good guess, and it only sets how fast the pointer moves. */
void whole_desktop(int *w, int *h)
{
    int size[8][2], n = monitors(size, 8);
    for (int i = 0; i < n; i++) {
        *w += size[i][0];
        if (size[i][1] > *h) *h = size[i][1];
    }
}

/* ---- commands ---- */

/* All Shot had a helper of its own before 1.2.0. Two would only be in each other's way. */
static void drop_old_helper(void)
{
    if (access(OLD_UNIT, F_OK) && access(OLD_EXE, F_OK)) return;
    if (system("systemctl disable --now allshot-helper.service")) { /* it may never have been started */ }
    unlink(OLD_UNIT);
    unlink(OLD_EXE);
    if (system("systemctl daemon-reload")) { /* the next start does it */ }
    note("Replaced the separate All Shot helper.");
}

/* ---- the further monitors ---- */

/* Copies one of them until it is ended. */
static void run_head(uint32_t index, int linked)
{
    if (linked) {                                   /* a connection of its own, which sends its log, too */
        pic = open_link((int)index, &pic_size);
        if (!pic) return;
        said_in = pic;
        frames = (uint8_t *)pic + PIC_FRAMES_AT;
    } else {
        struct pic_split split;
        memcpy(&split, (uint8_t *)pic + PIC_SPLIT_AT, sizeof split);
        if (split.part[index].pages * (size_t)4096 <= PIC_FRAMES_AT) return;
        pic = (struct pic *)((uint8_t *)pic + split.part[index].page * (size_t)4096);
        frames += split.part[index].page * (size_t)4096;
        pic_size = split.part[index].pages * (size_t)4096;
    }
    mine = &common->spot[index];
    further = 1;
    STORE(pic->slots, 0);
    pic->session = (uint32_t)ms();
    pic->can = PIC_CAN_ALL | PIC_CAN_MAIN | PIC_CAN_ONLY | PIC_CAN_PLACE;
    memcpy(pic->magic, PIC_MAGIC, 8);
    for (;;) {
        struct screen s;
        STORE(pic->beat, pic->beat + 1);
        if (find_screen(&s, index, 1)) {
            close_cards();
            copy_screen(&s);
            close(s.fd);
        }
        nap(200);
    }
}

/* ---- the arrangement in the desktop's own settings ---- */

struct output {
    char name[32];
    double x, y, w, h, scale;                       /* w is 0 when only the scale is known */
    int main, turned;
    uint32_t id;                                    /* X11 only: the kernel's number for the plug, or 0 */
    char edid[17];                                  /* X11 only: maker, model and serial number of the monitor in hexadecimal, or "" */
};

/* How to reach the X server of the one at the screen, for programs that need it. Empty in a Wayland session. */
static char x_display[64], x_key[256];

/* The one who sits at the screen: a person, or the login screen. */
static int who_is_there(uid_t *uid, gid_t *gid)
{
    char text[2048], *who;
    struct stat st;
    if (!slurp("/run/systemd/seats/seat0", text, sizeof text) || !(who = strstr(text, "ACTIVE_UID="))) return 0;
    *uid = (uid_t)strtoul(who + strlen("ACTIVE_UID="), NULL, 10);
    snprintf(text, sizeof text, "/run/user/%u", (unsigned)*uid);
    if (stat(text, &st) || st.st_uid != *uid) return 0;
    *gid = st.st_gid;
    return 1;
}

/* Why the last program that was run for the desktop gave nothing. Without this, a desktop that refuses looks just like one that has nothing
 * to say, and a Debug report could not tell why the places of the monitors are not known. */
static char no_answer[120];

/* Keeps the first line of what a failed program complained about, or how it ended when it said nothing. */
static void keep_reason(const char *program, int complaints, int how)
{
    char line[80] = "";
    ssize_t n = complaints >= 0 ? pread(complaints, line, sizeof line - 1, 0) : 0;
    line[n > 0 ? n : 0] = 0;
    line[strcspn(line, "\n")] = 0;
    if (*line) snprintf(no_answer, sizeof no_answer, "%s: %s", program, line);
    else if (WIFSIGNALED(how)) snprintf(no_answer, sizeof no_answer, "%s did not answer in time", program);
    else snprintf(no_answer, sizeof no_answer, "%s ended with %d", program, WEXITSTATUS(how));
}

/* Runs a program as the one at the screen, in that one's own session, and keeps what it says. NULL: it failed or said nothing. */
static char *run_there(uid_t uid, gid_t gid, char *const *words, int *worked)
{
    int ends[2];
    char bus[80], *text = NULL;
    size_t have = 0, room = 0;
    if (pipe2(ends, O_CLOEXEC)) return NULL;
    int complaints = memfd_create("complaints", MFD_CLOEXEC);       /* apart from the answer, which has to stay clean JSON */
    pid_t child = fork();
    if (!child) {
        int none = open("/dev/null", O_RDWR);
        dup2(none, 0);
        dup2(ends[1], 1);
        dup2(complaints >= 0 ? complaints : none, 2);
        snprintf(bus, sizeof bus, "unix:path=/run/user/%u/bus", (unsigned)uid);
        const char *folder = bus + strlen("unix:path=");
        if (setgroups(0, NULL) || setgid(gid) || setuid(uid)) _exit(1);
        clearenv();
        setenv("PATH", "/usr/bin:/bin", 1);
        setenv("LC_ALL", "C.UTF-8", 1);
        setenv("DBUS_SESSION_BUS_ADDRESS", bus, 1);
        *strrchr(bus, '/') = 0;
        setenv("XDG_RUNTIME_DIR", folder, 1);
        setenv("QT_QPA_PLATFORM", "wayland", 1);
        for (int i = 0; i < 10; i++) {
            char path[100], name[16];
            snprintf(name, sizeof name, "wayland-%d", i);
            snprintf(path, sizeof path, "%s/%s", folder, name);
            if (!access(path, F_OK)) { setenv("WAYLAND_DISPLAY", name, 1); break; }
        }
        if (*x_display) setenv("DISPLAY", x_display, 1);
        if (*x_display && *x_key) setenv("XAUTHORITY", x_key, 1);
        execvp(words[0], words);
        _exit(1);
    }
    close(ends[1]);
    for (long long end = ms() + 8000; child > 0;) {
        struct pollfd p = {.fd = ends[0], .events = POLLIN};
        if (have + 1 >= room) {
            char *more = room < 4 << 20 ? realloc(text, room = room ? room * 2 : 65536) : NULL;
            if (!more) break;
            text = more;
        }
        if (ms() > end || poll(&p, 1, (int)(end - ms() + 1)) <= 0) break;
        ssize_t n = read(ends[0], text + have, room - have - 1);
        if (n <= 0) break;
        have += (size_t)n;
    }
    close(ends[0]);
    int how = 1;
    if (child > 0) {
        for (int i = 0; i < 100 && waitpid(child, &how, WNOHANG) == 0; i++) {
            if (i == 99) { kill(child, SIGKILL); waitpid(child, &how, 0); }
            nap(2);
        }
    }
    if (worked) *worked = !how;
    if (how || !have) keep_reason(words[0], complaints, how);
    if (complaints >= 0) close(complaints);
    if (how || !have) { free(text); return NULL; }
    text[have] = 0;
    return text;
}

static char *ask_desktop(uid_t uid, gid_t gid, const char *service, const char *path, const char *method)      /* the interface has the service's name */
{
    char *const words[] = {"busctl", "--user", "--json=short", "--auto-start=no", "--timeout=2", "call", (char *)service, (char *)path, (char *)service,
                           (char *)method, NULL};
    return run_there(uid, gid, words, NULL);
}

/* The end of a JSON value. */
static const char *json_end(const char *p)
{
    int deep = 0;
    for (; *p; p++) {
        if (*p == '"') {
            for (p++; *p && *p != '"'; p++) if (*p == '\\' && p[1]) p++;
            if (!*p) break;
        } else if (*p == '[' || *p == '{') { deep++; continue; }
        else if (*p == ']' || *p == '}') { if (!deep) return p; deep--; }
        else if (*p == ',' && !deep) return p;
        else continue;
        if (!deep && (*p == ']' || *p == '}' || *p == '"')) return p + 1;
    }
    return p;
}

/* The nth value in a JSON list, or NULL. */
static const char *json_item(const char *list, int nth)
{
    if (!list || *list != '[') return NULL;
    const char *p = list + 1;
    for (; *p && *p != ']'; p = json_end(p) + (*json_end(p) == ',')) if (!nth--) return p;
    return NULL;
}

static int json_text(const char *p, char *out, size_t size)
{
    if (!p || *p != '"') return 0;
    snprintf(out, size, "%.*s", (int)strcspn(p + 1, "\""), p + 1);
    return 1;
}

static int json_true(const char *p) { return p && !strncmp(p, "true", 4); }

/* What a list of properties says about one: {"name":{"type":"u","data":1}} */
static const char *json_property(const char *p, const char *name)
{
    char key[80];
    const char *end = p ? json_end(p) : NULL, *at;
    snprintf(key, sizeof key, "\"%s\":{\"type\":\"", name);
    if (!p || !(at = strstr(p, key)) || at >= end) return NULL;
    at = strstr(at, "\"data\":");
    return at && at < end ? at + strlen("\"data\":") : NULL;
}

/* GNOME's list of monitors holds ((connector, ...), [(id, width, height, ..., {properties}), ...], ...). The size of the mode that is on is
 * needed for a monitor that sleeps: GNOME still counts its place on the desktop, but the card no longer says how big it is. */
static void gnome_size(const char *all, struct output *o)
{
    const char *one, *mode, *w, *h;
    char name[32];
    for (int i = 0; (one = json_item(all, i)); i++) {
        if (!json_text(json_item(json_item(one, 0), 0), name, sizeof name) || strcmp(name, o->name)) continue;
        for (int j = 0; (mode = json_item(json_item(one, 1), j)); j++)
            if (json_true(json_property(json_item(mode, 6), "is-current")) && (w = json_item(mode, 1)) && (h = json_item(mode, 2)) && o->scale > 0) {
                int side = o->turned & 1;           /* a quarter turn swaps the width and the height */
                o->w = round(atof(side ? h : w) / o->scale);
                o->h = round(atof(side ? w : h) / o->scale);
                return;
            }
    }
}

/* GNOME: GetCurrentState gives (serial, monitors, [(x, y, scale, turned, primary, [(connector, ...)], ...)], settings). */
static int ask_gnome(uid_t uid, gid_t gid, struct output *out, int most)
{
    char *text = ask_desktop(uid, gid, "org.gnome.Mutter.DisplayConfig", "/org/gnome/Mutter/DisplayConfig", "GetCurrentState");
    const char *data = text ? strstr(text, "\"data\":[") : NULL, *one, *plug;
    if (data) data += strlen("\"data\":");
    const char *places = json_item(data, 2), *mode = json_property(json_item(data, 3), "layout-mode");
    int n = 0, plain = mode && atoi(mode) == 2;     /* the desktop is measured in real pixels */
    for (int i = 0; (one = json_item(places, i)); i++)
        for (int j = 0; n < most && (plug = json_item(json_item(one, 5), j)); j++) {
            struct output *o = &out[n];
            const char *x = json_item(one, 0), *y = json_item(one, 1), *scale = json_item(one, 2);
            if (!x || !y || !scale || !json_text(json_item(plug, 0), o->name, sizeof o->name)) continue;
            *o = (struct output){.x = atof(x), .y = atof(y), .scale = plain ? 1 : atof(scale), .main = json_true(json_item(one, 4)),
                                 .turned = json_item(one, 3) ? atoi(json_item(one, 3)) : 0};
            json_text(json_item(plug, 0), o->name, sizeof o->name);
            gnome_size(json_item(data, 1), o);
            n++;
        }
    free(text);
    return n;
}

/* The value of a variable in a process's environment, which is a list of texts that each end with a zero. */
static const char *env_of(const char *all, size_t n, const char *name)
{
    size_t len = strlen(name);
    for (const char *p = all; p < all + n; p += strlen(p) + 1) if (!strncmp(p, name, len) && p[len] == '=') return p + len + 1;
    return NULL;
}

/* Finds the X server of a person's session. Nothing announces it to a system service, but every program of that session has its address and the
 * file with its key in the environment. In a Wayland session some have such an address, too, for old programs. That server only repeats
 * what the desktop tells it, so it is not asked. Returns whether there is one. */
static int find_x11(uid_t uid)
{
    static char all[1 << 17];
    char path[300];
    struct dirent *e;
    struct stat st;
    DIR *d = opendir("/proc");
    *x_display = *x_key = 0;
    while (d && (e = readdir(d))) {
        const char *at, *key;
        if (*e->d_name < '1' || *e->d_name > '9') continue;
        snprintf(path, sizeof path, "/proc/%.20s", e->d_name);
        if (stat(path, &st) || st.st_uid != uid) continue;
        snprintf(path, sizeof path, "/proc/%.20s/environ", e->d_name);
        int fd = open(path, O_RDONLY | O_CLOEXEC);
        ssize_t n = 0, got;
        while (fd >= 0 && n < (ssize_t)sizeof all - 1 && (got = read(fd, all + n, sizeof all - 1 - (size_t)n)) > 0) n += got;
        if (fd >= 0) close(fd);
        all[n] = 0;
        if (env_of(all, (size_t)n, "WAYLAND_DISPLAY")) { *x_display = *x_key = 0; break; }
        at = env_of(all, (size_t)n, "DISPLAY");
        key = env_of(all, (size_t)n, "XAUTHORITY");
        if (!at || *at != ':' || (*x_display && (*x_key || !key))) continue;       /* one with the key is better than one without */
        snprintf(x_display, sizeof x_display, "%s", at);
        snprintf(x_key, sizeof x_key, "%s", key ? key : "");
    }
    if (d) closedir(d);
    struct passwd *who = *x_display && !*x_key ? getpwuid(uid) : NULL;
    if (who) snprintf(x_key, sizeof x_key, "%s/.Xauthority", who->pw_dir);          /* where it is when nobody says */
    return *x_display != 0;
}

/* Any desktop on X11, such as XFCE, Cinnamon or MATE: they all leave the arrangement to the X server, and xrandr shows it. "--current" does not
 * look for new monitors, which could make them flicker. A line without a size and a place is a screen that is switched off.
 * whole: the size of the whole desktop, which the mouse is spread over. It can be larger than all screens together. */
static int read_xrandr(char *rest, struct output *out, int most, double whole[2])
{
    char *line;
    struct output *o = NULL;                        /* the screen that the lines are about, or NULL for one that is off */
    int n = 0, block = 0;
    while (rest && (line = strsep(&rest, "\n"))) {
        char name[32], *at;
        double w, h, x, y;
        if (!strncmp(line, "Screen ", 7)) {
            if ((at = strstr(line, "current ")) && sscanf(at, "current %lf x %lf", &w, &h) == 2) { whole[0] = w; whole[1] = h; }
        } else if (*line > ' ') {
            o = NULL;
            block = 0;
            int main = 0;
            if (!(at = strstr(line, " connected ")) || sscanf(line, "%31s", name) != 1) continue;
            at += strlen(" connected ");
            if (!strncmp(at, "primary ", 8)) { main = 1; at += 8; }
            if (n == most || sscanf(at, "%lfx%lf%lf%lf", &w, &h, &x, &y) != 4 || w < 1 || h < 1) continue;
            o = &out[n++];
            *o = (struct output){.x = x, .y = y, .w = w, .h = h, .scale = 1, .main = main};
            snprintf(o->name, sizeof o->name, "%s", name);
        } else if (o) {
            line += strspn(line, "\t ");
            if (block) snprintf(o->edid, sizeof o->edid, "%.16s", strlen(line) == 32 ? line + 16 : "");      /* after 8 bytes that are always the same */
            block = !strncmp(line, "EDID:", 5);
            if (!strncmp(line, "CONNECTOR_ID:", 13)) o->id = (uint32_t)strtoul(line + 13, NULL, 10);
        }
    }
    return n;
}

static int ask_x11(uid_t uid, gid_t gid, struct output *out, int most, double whole[2])
{
    if (!find_x11(uid)) return 0;
    char *const words[] = {"xrandr", "--current", "--prop", NULL};
    char *text = run_there(uid, gid, words, NULL);
    int n = read_xrandr(text, out, most, whole);
    free(text);
    return n;
}

/* KDE: a text with "Name: DP-1", "Enabled: 1" and "Geometry: 0,0,1920x1080" for each screen. One that is switched off is listed, too, but
 * without a geometry, and it can come before the others. It has no part of the desktop, so it is passed over and the rest still counts.
 * Up to 2.6.3 the reading stopped there. In a VM whose simulated screen is switched off once the desktop is up, that lost the places of all
 * monitors, and the mouse was then only guessed onto them. */
static int read_kwin(const char *text, struct output *out, int most)
{
    int n = 0;
    for (const char *p = text ? strstr(text, "\\nScreens\\n") : NULL; p && n < most;) {
        const char *name = strstr(p, "\\nName: "), *at = name ? strstr(name, "\\nGeometry: ") : NULL, *next = name ? strstr(name + 2, "\\nName: ") : NULL;
        if (!at) break;                             /* no screen from here on has a place */
        if (next && next < at) { p = next; continue; }      /* that geometry is the next one's: this screen is switched off */
        struct output *o = &out[n];
        name += strlen("\\nName: ");
        *o = (struct output){.scale = 0};
        snprintf(o->name, sizeof o->name, "%.*s", (int)strcspn(name, "\\\""), name);
        if (sscanf(at + strlen("\\nGeometry: "), "%lf,%lf,%lfx%lf", &o->x, &o->y, &o->w, &o->h) == 4 && o->w > 0 && o->h > 0) n++;
        p = at;
    }
    return n;
}

static int ask_kde(uid_t uid, gid_t gid, struct output *out, int most)
{
    char *text = ask_desktop(uid, gid, "org.kde.KWin", "/KWin", "supportInformation");
    int n = read_kwin(text, out, most);
    free(text);
    return n;
}

/* KDE: which place each screen has in the order of importance. The first is the main one. Starting this program every time would be too
 * much, so it is only asked when the desktop has saved other settings. */
static void rank_kde(uid_t uid, gid_t gid, struct output *out, int n, int afresh)
{
    static struct { char name[32]; int rank; } known[16];
    static int have;
    static struct timespec saved;
    static long long again;                         /* when to ask once more after it failed, for example because the desktop was still starting. 0: it worked */
    static uid_t whose;
    struct passwd *who = getpwuid(uid);
    struct stat st = {0};
    char path[300];
    snprintf(path, sizeof path, "%s/.config/kwinoutputconfig.json", who ? who->pw_dir : "");
    if (stat(path, &st)) memset(&st, 0, sizeof st);
    if (afresh || !have || (again && ms() > again) || whose != uid || memcmp(&saved, &st.st_mtim, sizeof saved)) {
        char *const words[] = {"kscreen-doctor", "-j", NULL};
        char *text = run_there(uid, gid, words, NULL), name[32] = "";
        have = 0;
        for (const char *p = text; p && (p = strchr(p, '"')); p += strcspn(p + 1, "\"") + 2) {       /* a screen's modes have names, too, but the last one is its own */
            if (!strncmp(p, "\"name\": \"", 9)) { json_text(p + 8, name, sizeof name); p += 8; }
            else if (!strncmp(p, "\"priority\": ", 12) && have < 16) {
                snprintf(known[have].name, sizeof known[0].name, "%s", name);
                known[have++].rank = atoi(p + 12);
            }
            if (!p[strcspn(p + 1, "\"") + 1]) break;
        }
        free(text);
        again = have ? 0 : ms() + 30000;
        if (!have) {                                /* not every two seconds */
            note("The desktop did not say which screen is its main one (%s).", *no_answer ? no_answer : "kscreen-doctor's answer was not understood");
            have = snprintf(known[0].name, sizeof known[0].name, "?") > 0;
        }
        saved = st.st_mtim;
        whose = uid;
    }
    for (int i = 0; i < n; i++)
        for (int j = 0; j < have; j++) if (!strcmp(out[i].name, known[j].name)) out[i].main = known[j].rank == 1;
}

/* The kernel's number of the plug that shows this picture, and which monitor is on it, as in struct output. */
static void plug_marks(int fd, uint32_t crtc, uint32_t *id, char edid[17])
{
    uint32_t ids[64];
    struct drm_mode_card_res r = {.connector_id_ptr = PTR(ids), .count_connectors = 64};
    *id = 0;
    *edid = 0;
    if (ctl(fd, DRM_IOCTL_MODE_GETRESOURCES, &r)) return;
    for (uint32_t i = 0; i < r.count_connectors && i < 64; i++) {
        struct drm_mode_modeinfo mode;
        uint32_t props[64];
        uint64_t values[64];
        struct drm_mode_get_connector c = {.connector_id = ids[i], .count_modes = 1, .modes_ptr = PTR(&mode), .count_props = 64,
                                           .props_ptr = PTR(props), .prop_values_ptr = PTR(values)};     /* 1 mode: do not probe */
        if (ctl(fd, DRM_IOCTL_MODE_GETCONNECTOR, &c) || !c.encoder_id) continue;
        struct drm_mode_get_encoder e = {.encoder_id = c.encoder_id};
        if (ctl(fd, DRM_IOCTL_MODE_GETENCODER, &e) || e.crtc_id != crtc) continue;
        *id = ids[i];
        for (uint32_t j = 0; j < c.count_props && j < 64; j++) {
            struct drm_mode_get_property q = {.prop_id = props[j]};
            uint8_t all[2048];
            if (ctl(fd, DRM_IOCTL_MODE_GETPROPERTY, &q) || strcmp(q.name, "EDID") || !values[j]) continue;
            if (read_blob(fd, (uint32_t)values[j], all, sizeof all) < 128) return;
            for (int k = 0; k < 8; k++) snprintf(edid + 2 * k, 3, "%02x", all[8 + k]);
        }
        return;
    }
}

/* The kernel says HDMI-A-1 where GNOME says HDMI-1. */
static int same_plug(const char *kernel, const char *desktop)
{
    return !strcmp(kernel, desktop) || (!strncmp(kernel, "HDMI-A-", 7) && !strncmp(desktop, "HDMI-", 5) && !strcmp(kernel + 7, desktop + 5));
}

/* Can both names be the same plug? Each card counts its plugs from the start, so with two cards the same number can appear twice, for example for a
 * real screen and the simulated one. The first letter tells those apart: Virtual-1, but DP-1, DisplayPort-0, HDMI-A-0. */
static int same_card_plug(const char *kernel, const char *desktop) { return (*kernel == 'V') == (*desktop == 'V'); }

/* Which of the desktop's screens is on this plug, or -1. On X11 the names come from the driver of the card, and NVIDIA's counts the plugs in its
 * own way: its DP-2 can be another one than the kernel's. So the number of the plug decides there if the driver tells it, then the
 * monitor itself, unless two of them are alike, and only then the name. */
static int which_output(int fd, uint32_t crtc, const char *name, const struct output *out, int count)
{
    uint32_t id;
    char edid[17];
    int found = -1, alike = 0;
    plug_marks(fd, crtc, &id, edid);
    for (int j = 0; j < count; j++) if (id && out[j].id == id && same_card_plug(name, out[j].name)) return j;
    for (int j = 0; j < count; j++) if (*edid && !strcmp(edid, out[j].edid)) { found = j; alike++; }
    if (alike == 1) return found;
    for (int j = 0; j < count; j++)
        if (same_plug(name, out[j].name) && (!*edid || !*out[j].edid || !strcmp(edid, out[j].edid))) return j;
    return -1;
}

/* Which monitor is the main one, from 1. After a change GNOME 50 goes on calling the old one that, too, so with several of them it is the one
 * that was just made it, or that is new among them, or still the same. 0: not known. */
static uint32_t chief_of(uint32_t flags, uint32_t made)
{
    static uint32_t was, chief;
    uint32_t fresh = flags & ~was;
    was = flags;
    if (flags && !(flags & (flags - 1))) chief = (uint32_t)ffs((int)flags);
    else if (made && flags >> (made - 1) & 1) chief = made;
    else if (chief && fresh && !(fresh & (fresh - 1))) chief = (uint32_t)ffs((int)fresh);
    else if (!chief || !(flags >> (chief - 1) & 1)) chief = 0;
    return chief;
}

/* Says why the desktop's own arrangement is not used, once for each new reason. The mouse then depends on places that were measured with the
 * pointer, which are less exact, so this has to be in the log. Returns what take_places() shall. */
static int no_places(int result, const char *fmt, ...)
{
    static char before[220];
    char why[sizeof before];
    va_list a;
    va_start(a, fmt);
    vsnprintf(why, sizeof why, fmt, a);
    va_end(a);
    if (strcmp(why, before)) note("The desktop's arrangement is not known: %s.", why);
    strcpy(before, why);
    return result;
}

/* Where the person who sits at the VM put its monitors, from the desktop's own settings. 0: this desktop does not say.
 * -1: it did not answer at all, which also happens to one that does say, when it is busy.
 * made: the monitor that was just made the main one. NULL: nobody needs to know which one that is. */
static int take_places(const struct monitor *list, int n, int afresh, uint32_t *made)
{
    static char said[230];
    struct output out[16];
    uid_t uid;
    gid_t gid;
    double left = 1e9, top = 1e9, right = -1e9, bottom = -1e9;
    int of[16], count;
    uint32_t flags = 0;
    /* One monitor is asked about, too. The desktop can have a second one that we do not see, such as the simulated screen of a VM with a real
     * card when it sleeps. The mouse goes across the whole desktop, so without its real size every movement would be stretched. */
    if (n < 1 || n > 16) return 0;
    if (!who_is_there(&uid, &gid)) return no_places(0, "nobody is signed in at the screen");
    *no_answer = 0;
    *x_display = 0;
    count = ask_gnome(uid, gid, out, 16);
    if (!count && (count = ask_kde(uid, gid, out, 16)) && made) rank_kde(uid, gid, out, count, afresh);
    double whole[2] = {0};
    if (!count) count = ask_x11(uid, gid, out, 16, whole);
    if (!count) return no_places(-1, "user %u's desktop gave no list of screens (%s)", (unsigned)uid, *no_answer ? no_answer : "its answer was not understood");
    char ours[100] = "", theirs[100] = "";          /* the names on both sides, for the log when they do not fit together */
    int seen = 0;                                   /* how many of our monitors the desktop knows */
    for (int i = 0; i < n; i++) {
        struct screen *s = card(atoi(list[i].node + strlen("/dev/dri/card")));
        char name[64];
        of[i] = -1;
        if (!s) return no_places(0, "%s cannot be opened", list[i].node);
        plug_name(s->fd, list[i].crtc, name, sizeof name);
        snprintf(ours + strlen(ours), sizeof ours - strlen(ours), " %s", name);
        of[i] = which_output(s->fd, list[i].crtc, name, out, count);
        /* A monitor that the desktop leaves out, for example the simulated screen after it was switched off in the settings, can still show
         * an old picture. That says nothing against the places of the others, so they are used all the same. */
        if (of[i] < 0) continue;
        seen++;
        if (out[of[i]].main) flags |= 1u << i;
    }
    for (int j = 0; j < count; j++) snprintf(theirs + strlen(theirs), sizeof theirs - strlen(theirs), " %s", out[j].name);
    if (!seen) return no_places(0, "it has names of its own,%s, where the kernel says%s", theirs, ours);
    atomic_store(&common->main, chief_of(flags, made ? *made : 0));
    if (made) *made = 0;
    for (int i = 0; i < n; i++) {
        if (of[i] < 0) continue;
        struct output *o = &out[of[i]];
        if (!o->w && o->scale > 0) { o->w = round(list[i].w / o->scale); o->h = round(list[i].h / o->scale); }
        if (o->w < 1 || o->h < 1 || fabs(list[i].w / o->w * o->h / list[i].h - 1) > 0.02)      /* turned on its side */
            return no_places(0, "%s is %.0f x %.0f there, but its picture is %u x %u", o->name, o->w, o->h, list[i].w, list[i].h);
    }
    for (int j = 0; j < count; j++) {
        if (out[j].w < 1) return no_places(0, "%s has no size, and it is not one of%s", out[j].name, ours);     /* a monitor that we do not see */
        left = fmin(left, out[j].x); right = fmax(right, out[j].x + out[j].w);
        top = fmin(top, out[j].y); bottom = fmax(bottom, out[j].y + out[j].h);
    }
    if (whole[0] >= right && whole[1] >= bottom) {  /* X11 says how large the desktop is, and that it starts at 0, 0 */
        left = top = 0;
        right = whole[0];
        bottom = whole[1];
    }
    size_t used = 0;
    char now[sizeof said] = "";
    for (int i = 0; i < n; i++) {
        if (of[i] < 0) {                            /* not on the desktop: play() keeps the mouse away from it */
            common->spot[i].desk = (struct desk){-1, -1, 0, 0};
            if (used < sizeof now) used += (size_t)snprintf(now + used, sizeof now - used, "%smonitor %d is not used", i ? "; " : "", i + 1);
            continue;
        }
        const struct output *o = &out[of[i]];
        double kx = list[i].w / o->w, ky = list[i].h / o->h;
        common->spot[i].desk = (struct desk){(right - left) * kx, (bottom - top) * ky, (o->x - left) * kx, (o->y - top) * ky};
        if (used < sizeof now) used += (size_t)snprintf(now + used, sizeof now - used, "%s%s %.0f x %.0f at %.0f, %.0f", i ? "; " : "", o->name, o->w, o->h, o->x - left, o->y - top);
    }
    if (used < sizeof now) snprintf(now + used, sizeof now - used, ". All of it: %.0f x %.0f", right - left, bottom - top);     /* what the mouse is scaled to */
    if (strcmp(now, said)) note("The desktop's own arrangement: %s.", now);
    strcpy(said, now);
    return 1;
}

/* The words of a command that is put together piece by piece. */
struct words { char room[8192], *list[400]; int n, full; size_t used; };

static void word(struct words *w, const char *fmt, ...)
{
    if (w->n > 398 || w->used + 100 > sizeof w->room) { w->full = 1; return; }
    va_list a;
    va_start(a, fmt);
    vsnprintf(w->room + w->used, 100, fmt, a);
    va_end(a);
    w->list[w->n++] = w->room + w->used;
    w->used += strlen(w->room + w->used) + 1;
    w->list[w->n] = NULL;
}

/* A list of plugs by the kernel's names, and whether one of them is meant. */
struct plugs { char name[16][32]; int n; };

static int in_plugs(const struct plugs *p, const char *desktop)
{
    for (int i = 0; i < p->n; i++) if (same_plug(p->name[i], desktop)) return 1;
    return 0;
}

/* What GNOME wants to hear about one plug: its name, its mode and the settings that would otherwise be lost. A screen that was off has no mode
 * now, so it gets the one that it prefers. size: rather a mode with this width and height, and nothing else if it must be that. NULL: as above.
 * Returns 0 when GNOME does not list it. */
static int gnome_plug(struct words *w, const char *all, const char *name, const int *size, int must)
{
    char mode[64] = "", other[32];
    const char *monitor = NULL, *of, *x, *y;
    for (int k = 0; !monitor && (of = json_item(all, k)); k++)
        if (json_text(json_item(json_item(of, 0), 0), other, sizeof other) && !strcmp(name, other)) monitor = of;
    static const char *const kinds[] = {"is-current", "is-preferred"};
    for (int k = 0; size && !*mode && monitor && (of = json_item(json_item(monitor, 1), k)); k++)
        if ((x = json_item(of, 1)) && (y = json_item(of, 2)) && atoi(x) == size[0] && atoi(y) == size[1]) json_text(json_item(of, 0), mode, sizeof mode);
    for (int kind = 0; kind < 2 && !*mode && !must; kind++)
        for (int k = 0; monitor && (of = json_item(json_item(monitor, 1), k)); k++)
            if (json_true(json_property(json_item(of, 6), kinds[kind]))) json_text(json_item(of, 0), mode, sizeof mode);
    if (!*mode) return 0;
    word(w, "%s", name);
    word(w, "%s", mode);
    const char *about = json_item(monitor, 2), *color = json_property(about, "color-mode"), *range = json_property(about, "rgb-range");
    int under = json_true(json_property(about, "is-underscanning"));
    word(w, "%d", !!color + !!range + under);
    if (color) { word(w, "color-mode"); word(w, "u"); word(w, "%d", atoi(color)); }
    if (range) { word(w, "rgb-range"); word(w, "u"); word(w, "%d", atoi(range)); }
    if (under) { word(w, "underscanning"); word(w, "b"); word(w, "true"); }
    return 1;
}

/* Where screens shall go, by the names that the desktop has for them. */
struct places { char name[16][32]; double x[16], y[16]; int n; };

static int place_of(const struct places *p, const char *desktop)
{
    for (int i = 0; p && i < p->n; i++) if (!strcmp(p->name[i], desktop)) return i;
    return -1;
}

/* GNOME takes the whole arrangement at once, so it gets back what it said, with one of these changes:
 * main: this plug has the main monitor. off: without the monitors on these plugs. on: with them, to the right of the others, also when they
 * were mirrored until now.
 * same: these repeat the main monitor's picture. size: what the main monitor has, in pixels, which on and same get as well.
 * to: these go to new places. Whoever is not named keeps the old one, so all should be.
 * in_a_row: all side by side from the left. GNOME refuses a gap, which can be left where a monitor was taken out.
 * Returns 1 when it was done or was so already, 0 when it failed, and -1 when this is not GNOME. */
static int arrange_gnome(uid_t uid, gid_t gid, const char *main, const struct plugs *off, const struct plugs *on, const struct plugs *same, const int *size, int in_a_row,
                         const struct places *to)
{
    char *text = ask_desktop(uid, gid, "org.gnome.Mutter.DisplayConfig", "/org/gnome/Mutter/DisplayConfig", "GetCurrentState");
    const char *data = text ? strstr(text, "\"data\":[") : NULL, *one, *p;
    static struct words w;
    struct { const char *one; int main; double x, y, wide; } kept[16];
    struct output out[16];
    char name[32], add[16][32];
    int n = 0, added = 0, worked = data ? 0 : -1, changed = 0, chief = -1, count = ask_gnome(uid, gid, out, 16);
    const struct plugs *apart = NULL;               /* what was mirrored and shall stand alone */
    double left = 1e9, top = 1e9, right = 0, at = 0;
    static const char *const start[] = {"busctl", "--user", "--auto-start=no", "--timeout=5", "call", "--", "org.gnome.Mutter.DisplayConfig",
                                        "/org/gnome/Mutter/DisplayConfig", "org.gnome.Mutter.DisplayConfig", "ApplyMonitorsConfig", "uua(iiduba(ssa{sv}))a{sv}"};
    w.n = w.full = 0;
    w.used = 0;
    if (!data) goto out;
    data += strlen("\"data\":");
    const char *places = json_item(data, 2), *all = json_item(data, 1), *rest = json_item(data, 3);
    for (int i = 0; n < 16 && (one = json_item(places, i)); i++) {
        int here = 0, gone = 0, fakes = 0, is_main = json_true(json_item(one, 4));
        double wide = 0;
        for (; (p = json_item(json_item(one, 5), here)); here++) {
            if (!json_text(json_item(p, 0), name, sizeof name)) goto out;
            if (off && in_plugs(off, name)) gone++;
            if ((on && in_plugs(on, name)) || (same && in_plugs(same, name))) fakes++;
            if (main && same_plug(main, name)) { chief = n; changed = 1; }
            for (int j = 0; j < count; j++) if (!strcmp(out[j].name, name)) wide = fmax(wide, out[j].w);
        }
        if (same && fakes && fakes < here) { worked = 1; goto out; }        /* it does already */
        if (same && fakes == here) continue;        /* it stands alone now, and joins the main one below */
        if (gone) changed = 1;                      /* also one that only repeats the picture of a monitor of the card */
        if (gone == here) continue;
        /* The virtual screen repeats another one's picture: it is taken out there and put beside it, further down. */
        if (on && fakes && fakes < here) { apart = on; for (int j = 0; j < count; j++) if (in_plugs(on, out[j].name)) *out[j].name = 0; }
        if (!json_item(one, 0) || !json_item(one, 1)) goto out;
        kept[n].one = one;
        kept[n].main = is_main;
        kept[n].wide = wide;
        kept[n].x = atof(json_item(one, 0));
        kept[n].y = atof(json_item(one, 1));
        for (int j = 0, k; (p = json_item(json_item(one, 5), j)); j++)
            if (json_text(json_item(p, 0), name, sizeof name) && (k = place_of(to, name)) >= 0) {
                if (kept[n].x != to->x[k] || kept[n].y != to->y[k]) changed = 1;
                kept[n].x = to->x[k];
                kept[n].y = to->y[k];
                break;                              /* the others here show the same picture */
            }
        left = fmin(left, kept[n].x);
        top = fmin(top, kept[n].y);
        n++;
    }
    for (int i = 0; on && added < 16 && (one = json_item(all, i)); i++) {
        if (!json_text(json_item(json_item(one, 0), 0), name, sizeof name) || !in_plugs(on, name)) continue;
        int there = 0;
        for (int j = 0; j < count; j++) if (!strcmp(out[j].name, name)) there = 1;
        if (!there) { strcpy(add[added++], name); changed = 1; }
    }
    if (apart) off = apart;
    if (same) changed = 1;
    if (!n || (main && chief < 0)) goto out;
    if (!changed) { worked = 1; goto out; }
    for (int i = 0; chief < 0 && i < n; i++) if (kept[i].main) chief = i;
    if (chief < 0) chief = 0;                       /* the main one was taken out */
    for (size_t i = 0; i < sizeof start / sizeof *start; i++) word(&w, "%s", start[i]);
    word(&w, "%lu", strtoul(json_item(data, 0) ? json_item(data, 0) : "0", NULL, 10));
    /* Another main monitor is for good, and GNOME asks the person whether to keep it. The virtual screen is only for this session: there would be
     * the same question each time, and without an answer GNOME takes the change back. The helper does it again in the next session. */
    word(&w, main ? "2" : "1");
    word(&w, "%d", n + added);
    for (int i = 0; i < n; i++) {
        const char *plugs = json_item(kept[i].one, 5);
        int here = 0;
        double x = in_a_row ? at : kept[i].x - left, y = in_a_row ? 0 : kept[i].y - top;
        at += kept[i].wide;
        right = fmax(right, x + kept[i].wide);
        word(&w, "%.0f", x);
        word(&w, "%.0f", y);
        for (int j = 2; j < 4; j++) {
            if (!(p = json_item(kept[i].one, j))) goto out;
            word(&w, "%.*s", (int)strcspn(p, ",]"), p);
        }
        word(&w, i == chief ? "true" : "false");
        for (int j = 0; (p = json_item(plugs, j)); j++) if (json_text(json_item(p, 0), name, sizeof name) && !(off && in_plugs(off, name))) here++;
        const char *joins = NULL;                   /* the virtual screen, if it shall repeat this one. A VM has one of them */
        for (int k = 0; same && i == chief && !joins && (p = json_item(all, k)); k++)
            if (json_text(json_item(json_item(p, 0), 0), name, sizeof name) && in_plugs(same, name)) joins = strcpy(add[0], name);
        word(&w, "%d", here + !!joins);
        for (int j = 0; (p = json_item(plugs, j)); j++)
            if (json_text(json_item(p, 0), name, sizeof name) && !(off && in_plugs(off, name)) && !gnome_plug(&w, all, name, NULL, 0)) goto out;
        if (joins && !gnome_plug(&w, all, joins, size, 1)) goto out;
    }
    for (int i = 0; i < added; i++) {               /* side by side, so only the first can touch the others: a VM has one virtual screen */
        word(&w, "%.0f", right);
        word(&w, "0"); word(&w, "1"); word(&w, "0"); word(&w, "false"); word(&w, "1");
        if (!gnome_plug(&w, all, add[i], size, 0)) goto out;
        if (i + 1 < added) goto out;
    }
    if ((p = json_property(rest, "layout-mode")) && json_true(json_property(rest, "supports-changing-layout-mode"))) {
        word(&w, "1"); word(&w, "layout-mode"); word(&w, "u"); word(&w, "%d", atoi(p));
    } else word(&w, "0");
    if (!w.full) free(run_there(uid, gid, w.list, &worked));
out:
    free(text);
    return worked;
}

static int main_gnome(uid_t uid, gid_t gid, const char *plug) { return arrange_gnome(uid, gid, plug, NULL, NULL, NULL, NULL, 0, NULL) > 0; }

/* KDE: the main monitor is the first in the order, the others keep theirs. */
static int main_kde(uid_t uid, gid_t gid, const char *plug)
{
    struct output out[16];
    char room[16][64], *words[20] = {"kscreen-doctor"};
    int count = ask_kde(uid, gid, out, 16), found = 0, worked = 0, n = 1;
    for (int i = 0; i < count; i++) if (same_plug(plug, out[i].name)) found = 1;
    if (!found) return 0;
    for (int i = 0, rank = 2; i < count; i++) {
        snprintf(room[i], sizeof room[i], "output.%s.priority.%d", out[i].name, same_plug(plug, out[i].name) ? 1 : rank++);
        words[n++] = room[i];
    }
    free(run_there(uid, gid, words, &worked));
    return worked;
}

/* X11: xrandr marks the main screen, and the desktops there move their panel to it. */
static int main_x11(uid_t uid, gid_t gid, int fd, uint32_t crtc, const char *plug)
{
    struct output out[16];
    double whole[2];
    int count = ask_x11(uid, gid, out, 16, whole), j = which_output(fd, crtc, plug, out, count), worked = 0;
    if (j < 0) return 0;
    char *const words[] = {"xrandr", "--output", out[j].name, "--primary", NULL};
    free(run_there(uid, gid, words, &worked));
    return worked;
}

static int make_main(const struct monitor *list, int n, uint32_t which)
{
    uid_t uid;
    gid_t gid;
    char name[64] = "";
    struct screen *s = which < (uint32_t)n ? card(atoi(list[which].node + strlen("/dev/dri/card"))) : NULL;
    if (s) plug_name(s->fd, list[which].crtc, name, sizeof name);
    int worked = *name && who_is_there(&uid, &gid) && (main_gnome(uid, gid, name) || main_kde(uid, gid, name) || main_x11(uid, gid, s->fd, list[which].crtc, name));
    note(worked ? "Monitor %u (%s) was made the main one." : "Monitor %u (%s) could not be made the main one. This desktop has no way for it that the helper knows.",
         which + 1, name);
    return worked;
}

/* Arranges the VM's desktop like the monitors that show it, see IN_PLACE. Each desktop is told in its own way, and only where the screens are: which
 * one is the main one, and how large they are, stays as it is. */
static void place_all(const struct monitor *list, int n)
{
    static struct words w;
    static struct places to;
    struct output out[16];
    struct desk_part part[16] = {{0}};
    double whole[2] = {0}, left = 1e9, top = 1e9;
    int count, x11 = 0, kde = 0, worked = 0, change = 0, twin[16], shown = 0;
    uid_t uid;
    gid_t gid;
    if (!who_is_there(&uid, &gid)) { note("Nobody is signed in at the screen, so the monitors stay where they are."); return; }
    count = ask_gnome(uid, gid, out, 16);
    if (!count) kde = (count = ask_kde(uid, gid, out, 16)) > 0;
    if (!count) x11 = (count = ask_x11(uid, gid, out, 16, whole)) > 0;
    for (int j = 0; j < count; j++) { part[j].wide = out[j].w; part[j].high = out[j].h; }
    for (int i = 0; i < n && i < PIC_HEADS; i++) {
        struct screen *s = card(atoi(list[i].node + strlen("/dev/dri/card")));
        char name[64];
        int at = atomic_load(&common->shown_at[i][0]), size = atomic_load(&common->shown_at[i][1]), j;
        if (!s) continue;
        plug_name(s->fd, list[i].crtc, name, sizeof name);
        if ((j = which_output(s->fd, list[i].crtc, name, out, count)) < 0) continue;
        part[j].x = (int16_t)at;                    /* the lower half, with its sign */
        part[j].y = (int16_t)(at >> 16);
        part[j].w = size & 0xffff;
        part[j].h = (size >> 16) & 0xffff;
        if (out[j].w < 1 && out[j].scale > 0) { part[j].wide = round(list[i].w / out[j].scale); part[j].high = round(list[i].h / out[j].scale); }
        shown += part[j].w > 0;
    }
    /* Screens at the same place show the same picture. Only one of them gets a place, and the others go with it. */
    struct desk_part one[16];
    int m = 0, of[16];
    for (int j = 0; j < count; j++) {
        twin[j] = -1;
        for (int k = 0; k < j && twin[j] < 0; k++) if (fabs(out[k].x - out[j].x) < 1 && fabs(out[k].y - out[j].y) < 1) twin[j] = twin[k] < 0 ? k : twin[k];
        if (twin[j] < 0) { of[j] = m; one[m++] = part[j]; continue; }
        of[j] = of[twin[j]];
        if (part[j].w > 0 && one[of[j]].w <= 0) one[of[j]] = part[j];
    }
    for (int i = 0; i < m; i++) if (one[i].wide < 1 || one[i].high < 1) shown = 0;
    if (!shown) { note("The desktop does not say enough about its screens, so they stay where they are."); return; }
    desk_lay_out(one, m);
    for (int i = 0; i < m; i++) { left = fmin(left, one[i].at_x); top = fmin(top, one[i].at_y); }
    w.n = w.full = 0;
    w.used = 0;
    to.n = count;
    word(&w, x11 ? "xrandr" : "kscreen-doctor");
    for (int j = 0; j < count; j++) {
        to.x[j] = one[of[j]].at_x - left;
        to.y[j] = one[of[j]].at_y - top;
        snprintf(to.name[j], sizeof to.name[j], "%s", out[j].name);
        if (fabs(to.x[j] - out[j].x) >= 1 || fabs(to.y[j] - out[j].y) >= 1) change = 1;
        if (kde && twin[j] < 0) word(&w, "output.%s.position.%.0f,%.0f", out[j].name, to.x[j], to.y[j]);
        if (x11) { word(&w, "--output"); word(&w, "%s", out[j].name); word(&w, "--pos"); word(&w, "%.0fx%.0f", to.x[j], to.y[j]); }
    }
    if (!change) { note("The monitors already stand like those that show them."); return; }
    if (kde || x11) free(run_there(uid, gid, w.list, &worked));
    else worked = arrange_gnome(uid, gid, NULL, NULL, NULL, NULL, NULL, 0, &to) > 0;
    note(worked ? "The monitors are arranged like those that show them." : "The monitors could not be arranged like those that show them (%s).", *no_answer ? no_answer : "the desktop refused");
}

/* The plugs of all real cards, or of all virtual ones, that have a monitor, whether the desktop uses it or not. */
static void find_plugs(int real, struct plugs *p)
{
    DIR *d = opendir("/sys/class/drm");
    struct dirent *e;
    p->n = 0;
    while (d && p->n < 16 && (e = readdir(d))) {
        char path[400], state[32], name[32];
        int i;
        if (sscanf(e->d_name, "card%d-%31s", &i, name) != 2) continue;
        snprintf(path, sizeof path, "/sys/class/drm/%s/status", e->d_name);
        struct screen *s = card(i);
        if (s && s->real == real && slurp(path, state, sizeof state) && !strncmp(state, "connected", 9)) strcpy(p->name[p->n++], name);
    }
    if (d) closedir(d);
}

/* X11: the names come from the driver of the card. With two cards, Xorg puts another number into them: the kernel's Virtual-1 is Virtual-1-1 there.
 * So the kind of the plug decides when the name is not known, unless a real card has plugs of that kind, too. */
static int fake_on_x11(const char *name, const struct plugs *fake, const struct plugs *real)
{
    size_t kind = strcspn(name, "-") + 1;
    if (in_plugs(real, name)) return 0;
    if (in_plugs(fake, name)) return 1;
    for (int i = 0; i < real->n; i++) if (!strncmp(real->name[i], name, kind)) return 0;
    for (int i = 0; i < fake->n; i++) if (!strncmp(fake->name[i], name, kind)) return 1;
    return 0;
}

/* Does this screen only repeat the picture of another one that is not virtual? Then both are at the same place. */
static int repeats(const struct output *out, int count, int which, const struct plugs *fake, const struct plugs *real)
{
    for (int i = 0; i < count; i++)
        if (i != which && fabs(out[i].x - out[which].x) < 1 && fabs(out[i].y - out[which].y) < 1 && !(real ? fake_on_x11(out[i].name, fake, real) : in_plugs(fake, out[i].name))) return 1;
    return 0;
}

/* KDE: each screen can be switched on and off by its name, and KDE keeps that for exactly this set of monitors. */
static int virtual_kde(uid_t uid, gid_t gid, const struct plugs *fake, int how, const int *size)
{
    static struct words w;
    struct output out[16];
    int count = ask_kde(uid, gid, out, 16), worked = 0, first = -1, change = 0, was_main = 0, only = how == ONLY_CARD, chief = -1;
    double right = -1e9, top = 0;
    if (!count) return -1;
    rank_kde(uid, gid, out, count, 1);
    for (int i = 0; i < count; i++) {
        if (in_plugs(fake, out[i].name)) { was_main |= out[i].main; continue; }
        if (first < 0) first = i;
        if (out[i].main) chief = i;
        if (out[i].x + out[i].w > right) { right = out[i].x + out[i].w; top = out[i].y; }
    }
    if (chief < 0) chief = first;
    if (first < 0) return 0;                        /* the desktop has no screen on the card yet */
    w.n = w.full = 0;
    w.used = 0;
    word(&w, "kscreen-doctor");
    if (only && was_main) word(&w, "output.%s.priority.1", out[first].name);
    for (int i = 0; i < fake->n; i++) {
        int there = 0, mirrored = 0;
        for (int j = 0; j < count; j++) if (same_plug(fake->name[i], out[j].name)) { there = 1; mirrored = repeats(out, count, j, fake, NULL); }
        if (how == ONLY_CARD ? !there : how == ONLY_SAME ? there && mirrored : 0) continue;
        change = 1;
        if (how == ONLY_BOTH && there && !mirrored) {       /* KDE can report a place of its own for one that repeats another, so say it in any case */
            word(&w, "output.%s.mirror.none", fake->name[i]);
            continue;
        }
        if (how == ONLY_SAME && there) {            /* KWin takes this only from a screen that was off, and says nothing when it does not */
            char off[64];
            char *const words[] = {"kscreen-doctor", off, NULL};
            snprintf(off, sizeof off, "output.%s.disable", fake->name[i]);
            free(run_there(uid, gid, words, NULL));
            nap(1500);
        }
        word(&w, "output.%s.%s", fake->name[i], only ? "disable" : "enable");
        if (!only) word(&w, "output.%s.mode.%dx%d@60", fake->name[i], size[0], size[1]);
        if (how == ONLY_SAME) { word(&w, "output.%s.mirror.%s", fake->name[i], out[chief].name); continue; }
        if (mirrored) word(&w, "output.%s.mirror.none", fake->name[i]);
        if (!only) word(&w, "output.%s.position.%.0f,%.0f", fake->name[i], right, top);      /* its old place can be on top of another one */
    }
    if (!change) return 1;
    free(run_there(uid, gid, w.list, &worked));
    return worked;
}

static int virtual_x11(uid_t uid, gid_t gid, const struct plugs *fake, const struct plugs *real, int how, const int *size)
{
    static struct words w;
    struct output out[16];
    double whole[2], left = 1e9, top = 1e9, right = 0;
    int count = ask_x11(uid, gid, out, 16, whole), worked = 0, first = -1, last = -1, change = 0, was_main = 0, only = how == ONLY_CARD, chief = -1;
    if (!count) return -1;
    for (int i = 0; i < count; i++) {
        if (fake_on_x11(out[i].name, fake, real)) { was_main |= out[i].main; continue; }
        if (first < 0) first = i;
        if (out[i].main) chief = i;
        left = fmin(left, out[i].x);
        top = fmin(top, out[i].y);
        if (out[i].x + out[i].w > right) { right = out[i].x + out[i].w; last = i; }
    }
    if (first < 0) return 0;
    if (chief < 0) chief = first;
    w.n = w.full = 0;
    w.used = 0;
    word(&w, "xrandr");
    char *const words[] = {"xrandr", "--current", NULL};
    char *text = run_there(uid, gid, words, NULL), *rest = text, *line;
    while (rest && (line = strsep(&rest, "\n"))) {          /* the ones that are off are only in here */
        char name[32];
        int there = 0, mirrored = 0;
        if (*line <= ' ' || !strstr(line, " connected ") || sscanf(line, "%31s", name) != 1 || !fake_on_x11(name, fake, real)) continue;
        for (int i = 0; i < count; i++) if (!strcmp(name, out[i].name)) { there = 1; mirrored = repeats(out, count, i, fake, real); }
        if (how == ONLY_CARD ? !there : how == ONLY_SAME ? there && mirrored : there && !mirrored) continue;
        change = 1;
        word(&w, "--output"); word(&w, "%s", name);
        if (only) word(&w, "--off");
        else {
            /* its modes are on the lines below, up to the next screen's */
            char mode[32];
            int has = 0;
            snprintf(mode, sizeof mode, " %dx%d ", size[0], size[1]);
            for (char *next = rest; next && *next == ' '; next = strchr(next, '\n') ? strchr(next, '\n') + 1 : NULL) {
                char *at = strstr(next, mode), *end = strchr(next, '\n');
                if (at && (!end || at < end)) has = 1;
            }
            if (has) { word(&w, "--mode"); word(&w, "%dx%d", size[0], size[1]); } else word(&w, "--auto");
            word(&w, how == ONLY_SAME ? "--same-as" : "--right-of");
            word(&w, "%s", out[how == ONLY_SAME ? chief : last].name);
        }
    }
    free(text);
    if (!change) return 1;
    for (int i = 0; only && i < count; i++) {       /* the others move up to the corner, or the desktop keeps an empty part that the mouse can go to */
        if (fake_on_x11(out[i].name, fake, real)) continue;
        word(&w, "--output"); word(&w, "%s", out[i].name);
        word(&w, "--pos"); word(&w, "%.0fx%.0f", out[i].x - left, out[i].y - top);
        if (was_main && i == first) word(&w, "--primary");
    }
    if (!w.full) free(run_there(uid, gid, w.list, &worked));
    return worked;
}

/* Does what ONLY_CARD, ONLY_BOTH or ONLY_SAME say. size: of the main monitor on the card, in pixels. Returns 0 when it did not work, which can also
 * mean: not yet. */
static int set_virtual(int how, const int *size)
{
    struct plugs fake, real;
    uid_t uid;
    gid_t gid;
    const struct plugs *off = how == ONLY_CARD ? &fake : NULL, *on = how == ONLY_BOTH ? &fake : NULL, *same = how == ONLY_SAME ? &fake : NULL;
    find_plugs(0, &fake);
    find_plugs(1, &real);
    if (!fake.n) return 1;                          /* this VM has no virtual screen */
    if (how != ONLY_BOTH && !real.n) return 0;
    if (!who_is_there(&uid, &gid)) return 0;
    *no_answer = 0;
    *x_display = 0;
    int worked = arrange_gnome(uid, gid, NULL, off, on, same, size, 0, NULL);
    if (!worked) worked = arrange_gnome(uid, gid, NULL, off, on, same, size, 1, NULL);
    if (worked < 0) worked = virtual_kde(uid, gid, &fake, how, size);
    if (worked < 0) worked = virtual_x11(uid, gid, &fake, &real, how, size);
    return worked > 0;
}

/* Follows what the window wants about the virtual screen. The wish to use only the card's screens is met once in each session of the VM, because the
 * login screen and the desktop have settings of their own. Whoever switches the screen on again in the desktop's settings keeps it. */
static void follow_virtual(int cards, const struct monitor *list)
{
    static char met[80];                            /* the wish and the session in which it was done */
    static long long next, alone;
    static int tries;
    char seat[2048] = "", session[80] = "", *at;
    int wish = atomic_load(&common->only), chief = (int)atomic_load(&common->main) - 1, size[2] = {1920, 1080};
    if (cards) {
        if (chief < 0 || chief >= cards) chief = 0;     /* the desktop's main one, unless that is the virtual screen */
        size[0] = (int)list[chief].w;
        size[1] = (int)list[chief].h;
    }
    struct plugs real;
    if (atomic_exchange(&common->again, 0)) { *met = 0; tries = 0; next = 0; }
    if (ms() < next) return;
    next = ms() + 3000;
    if (*met) {                                     /* a safety net for desktops that leave everything as it is when the card loses its last monitor */
        find_plugs(1, &real);
        if (real.n) alone = 0;
        else if (!alone) alone = ms();
        else if (ms() - alone > 5000 && set_virtual(ONLY_BOTH, size)) {
            note("The graphics card has no monitor any more, so the desktop uses the virtual screen again.");
            *met = 0;
        }
    }
    if (wish == ONLY_BOTH) {
        int worked = set_virtual(ONLY_BOTH, size);
        if (!worked && ++tries < 3) return;
        note(worked ? "The desktop uses all screens again, the virtual one as well." : "The virtual screen could not be brought back (%s).", *no_answer ? no_answer : "no reason given");
        atomic_compare_exchange_strong(&common->only, &wish, ONLY_AS_IT_IS);
        *met = 0;
        tries = 0;
        return;
    }
    if ((wish != ONLY_CARD && wish != ONLY_SAME) || !cards) return;        /* until the card shows something, the virtual screen is needed */
    if (!slurp("/run/systemd/seats/seat0", seat, sizeof seat) || !(at = strstr(seat, "ACTIVE="))) return;
    snprintf(session, sizeof session, "%d %.*s", wish, (int)strcspn(at, "\n"), at);
    if (!strcmp(session, met)) return;
    int worked = set_virtual(wish, size);
    if (!worked && ++tries < 10) return;            /* a desktop that is still starting does not answer yet */
    if (wish == ONLY_SAME) note(worked ? "The virtual screen repeats the card's picture." : "The virtual screen could not repeat the card's picture (%s).", *no_answer ? no_answer : "no reason given");
    else note(worked ? "The desktop uses only the graphics card's screens." : "The virtual screen could not be taken off the desktop (%s).", *no_answer ? no_answer : "no reason given");
    strcpy(met, session);
    tries = 0;
}

/* While the window wants all monitors: one process for each further one, and the memory shared out among them. Knows how many monitors there are. */
static void look_after_heads(int linked)
{
    pid_t head[PIC_HEADS] = {0}, self = getpid();
    uint32_t had[PIC_HEADS][2] = {{0}};
    char arranged[1024] = "";
    long long asked = 0;
    int split = 0, afresh = 1;
    uint32_t made = 0;                              /* the main monitor that the desktop was just given, until it says so itself */
    int missed = 0;                                 /* how often in a row the desktop did not say where its monitors are */
    for (;;) {
        struct monitor list[16];
        uint32_t size[PIC_HEADS][2] = {{0}};
        int active = atomic_load(&common->active), n = active ? find_monitors(list, 16) : 0;
        int want = active && atomic_load(&common->all) ? n < PIC_HEADS ? n : PIC_HEADS : 0;
        if (want == 1) want = 0;
        for (int i = 0; i < want; i++) { size[i][0] = list[i].w; size[i][1] = list[i].h; }
        if (!active) close_cards();
        if (active && !n) want = split;             /* asleep: nothing to change, they may come back as they were */
        if (want && !n) memcpy(size, had, sizeof size);
        if (want != split || (!linked && memcmp(size, had, sizeof had))) {      /* a connection has room for any size */
            for (int i = 1; i < PIC_HEADS; i++)
                if (head[i] > 0) { kill(head[i], SIGKILL); waitpid(head[i], NULL, 0); head[i] = 0; }
            if (!linked) {
                atomic_store(&common->hold, 1);
                for (int i = 0; i < 700 && !atomic_load(&common->idle); i++) nap(3);
                STORE(pic->slots, 0);
                split_memory(pic, pic_size, (const uint32_t (*)[2])size, want);
                const struct pic_split *s = (struct pic_split *)((uint8_t *)pic + PIC_SPLIT_AT);
                atomic_store(&common->first, s->heads ? s->part[0].pages * (size_t)4096 : 0);
            }
            split = want;
            memcpy(had, size, sizeof had);
            if (want) note("Sending all %d monitors.", want);
        }
        if (n) {
            atomic_store(&common->real, list[0].real);
            int cards = 0;
            while (cards < n && list[cards].real) cards++;
            atomic_store(&common->cards, cards);
            atomic_store(&common->there, n);
            char now[sizeof arranged] = "", vt[16];
            slurp("/sys/class/tty/tty0/active", vt, sizeof vt);     /* the login screen and the desktop may have different ones */
            size_t used = (size_t)snprintf(now, sizeof now, "%s", vt);
            for (int i = 0; i < n && used < sizeof now; i++)
                used += (size_t)snprintf(now + used, sizeof now - used, "%s %u %ux%u %s;", list[i].node, list[i].nth, list[i].w, list[i].h, list[i].by);
            if (strcmp(now, arranged)) {
                atomic_fetch_add(&common->arranged, 1);
                atomic_store(&common->main, 0);     /* until this desktop says */
                asked = 0;
                afresh = 1;
                missed = 10;                        /* other monitors or another desktop: what the last one said is worth nothing now */
            }
            strcpy(arranged, now);
            uint32_t wish = atomic_exchange(&common->make_main, 0);
            if (wish) {
                if (make_main(list, n, wish - 1)) made = wish;
                asked = 0;
                afresh = 1;
            }
            if (atomic_exchange(&common->place, 0)) {
                place_all(list, n);
                for (int i = 0; i < PIC_HEADS; i++) atomic_store(&common->shown_at[i][1], 0);      /* the next one names all of them again */
                asked = 0;
            }
            if (ms() - asked > 1900) {              /* it can change at any time */
                /* A busy desktop can miss a question. The monitors are the same, so its last answer still counts for a few more tries.
                 * Without that, one missed question would forget all places, and measuring them again with the pointer takes half a
                 * minute when the desktop draws the pointer into the picture. The mouse would land in wrong places all that time. */
                int told = take_places(list, n, afresh, &made);
                if (told > 0) missed = 0;
                else if (told < 0) told = missed < 10 && ++missed < 10 && atomic_load(&common->told);
                atomic_store(&common->told, told);
                /* Another desktop, or none, may well use the monitors that the last one left out, so the mouse may go there again. */
                for (int i = 0; !told && i < 16; i++) if (common->spot[i].desk.w < 0) common->spot[i].desk = (struct desk){0};
                afresh = 0;
                asked = ms();
            }
        }
        if (active) follow_virtual(n ? atomic_load(&common->cards) : 0, list);
        atomic_store(&common->hold, 0);
        for (int i = 1; i < split; i++) {
            if (head[i] > 0 && waitpid(head[i], NULL, WNOHANG) == head[i]) head[i] = 0;
            if (head[i] > 0) continue;
            head[i] = fork();
            if (head[i]) continue;
            prctl(PR_SET_PDEATHSIG, SIGKILL);
            if (getppid() == self) run_head((uint32_t)i, linked);
            _exit(1);
        }
        for (int i = 0; i < 20; i++) {              /* a second, or until the window wants something else */
            if (atomic_load(&common->active) != active || atomic_load(&common->make_main) || atomic_load(&common->place) || (active && atomic_load(&common->all) != (want > 1) && n > 1)) break;
            nap(50);
        }
    }
}

static int show(int linked);

static int run(const char *file)
{
    int linked = 0;
    while (!(file ? open_file(file) : find_memory())) {
        if (file) return 1;
        if (link_possible()) {
            note("The private network is used for the picture.");
            pic = open_link(0, &pic_size);
            if (!pic) return 1;
            frames = (uint8_t *)pic + PIC_FRAMES_AT;
            linked = 1;
            break;
        }
        nap(ms() < 60000 ? 300 : 3000);             /* while the VM starts, every moment counts */
    }
    return show(linked);
}

/* Copy the screen into "pic" while somebody looks, and play the mouse and the keyboard. Does not return while that works. linked: the
 * memory is sent on over a connection, so its size does not limit the pictures. */
static int show(int linked)
{
    if (pic_size < PIC_FRAMES_AT + 4096) return 1;
    if (system("modprobe uinput 2>/dev/null")) { /* built into the kernel, or the open below says why */ }
    void *shared = mmap(NULL, sizeof *common, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANONYMOUS, -1, 0);
    if (shared == MAP_FAILED) return 1;
    common = shared;
    mine = common->spot;
    said_in = pic;
    split_memory(pic, pic_size, NULL, 0);
    pid_t self = getpid();
    heads = fork();                                 /* now, before there are threads or a graphics library */
    if (!heads) {
        prctl(PR_SET_PDEATHSIG, SIGKILL);
        if (getppid() == self) look_after_heads(linked);
        _exit(1);
    }
    keys = make_device("Virt Menu keyboard and mouse", 0);
    tablet = make_device("Virt Menu tablet", 1);
    STORE(pic->slots, 0);
    pic->session = (uint32_t)ms();
    pic->can = PIC_CAN_ALL | PIC_CAN_MAIN | PIC_CAN_ONLY | PIC_CAN_PLACE;
    memcpy(pic->magic, PIC_MAGIC, 8);
    char system[200] = "";
    if (slurp("/proc/sys/kernel/osrelease", system, sizeof system)) system[strcspn(system, "\n")] = 0;
    note("Helper " HELPER_VERSION " started on Linux %s with %zu MiB of shared memory.", system, pic_size >> 20);
    note("Keyboard %s, mouse %s.", keys < 0 ? "missing" : "ready", tablet < 0 ? "missing" : "ready");
    pthread_t t;
    if (pthread_create(&t, NULL, input_thread, NULL)) return 1;
    for (;;) {
        struct screen s;
        atomic_store(&common->idle, 0);
        if (!atomic_load(&common->active) || atomic_load(&common->hold)) {
            atomic_store(&common->idle, 1);
            close_cards();
            nap(atomic_load(&common->active) ? 3 : 30);
            continue;
        }
        if (!find_screen(&s, atomic_load(&common->chosen), 0)) {
            STORE(pic->fault, 2);
            note("No graphics card in this VM shows anything.");
            STORE(pic->beat, pic->beat + 1);
            nap(500);
            continue;
        }
        close_cards();
        atomic_store(&common->there, (int)s.there);
        atomic_store(&common->real, s.lead);
        copy_screen(&s);
        close(s.fd);
    }
}

/* While the VM starts, what goes wrong is written to its serial port, which Virt Menu keeps and shows. The kernel puts its
 * messages there itself when bootlog() has set that up. Ends with one line that says how the start went. */
static const char boot_script[] =
    "exec >" PORT " 2>/dev/null </dev/null\n"
    "say() { printf '\\n[Virt Menu helper] %s\\n' \"$*\"; }\n"
    "say \"Watching the start of $(. /etc/os-release; echo \"$PRETTY_NAME\"), kernel $(uname -r).\"\n"
    "case \" $(cat /proc/cmdline)\" in\n"
    "    *\" console=ttyS0\"*) set -- _TRANSPORT=syslog + _TRANSPORT=journal + _TRANSPORT=stdout;;\n"
    "    *) set --;;\n"
    "esac\n"
    "journalctl -b -f -n all -p err -o short-monotonic --no-hostname \"$@\" | while IFS= read -r line; do printf '%s\\n' \"$line\"; done &\n"
    "while :; do\n"
    "    now=$(systemctl is-system-running)\n"
    "    case $now in\n"
    "        running|degraded) sleep 1; case $(systemctl is-system-running) in running|degraded) break;; esac;;\n"
    "        stopping) kill 0;;\n"          /* it is shut down before it was up */
    "        maintenance) [ \"$was\" = \"$now\" ] || say 'The system stopped in emergency mode and waits for somebody at its screen.';;\n"
    "    esac\n"
    "    was=$now\n"
    "    sleep 1\n"
    "done\n"
    "failed=$(systemctl list-units --failed --plain --no-legend | cut -d' ' -f1 | tr '\\n' ' ')\n"
    "say \"The system is up after $(cut -d. -f1 /proc/uptime) seconds. ${failed:+Failed: }${failed:-Nothing failed.}\"\n"
    "kill 0\n";

static int run_boot(void)
{
    int once = open("/run/virtmenu-helper.boot", O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0644);
    struct termios t;
    int port = once < 0 ? -1 : open(PORT, O_RDWR | O_NOCTTY | O_NONBLOCK | O_CLOEXEC);
    if (once >= 0) close(once);
    if (port >= 0 && !tcgetattr(port, &t)) {        /* the kernel lists ports that are not there, and those give an error */
        pid_t child = fork();
        if (!child) {
            setpgid(0, 0);                          /* the script ends itself with all that it started */
            execl("/bin/sh", "sh", "-c", boot_script, (char *)NULL);
            _exit(1);
        }
        if (child > 0) waitpid(child, NULL, 0);
    }
    if (port >= 0) close(port);
    for (;;) pause();                               /* once for each start of the VM */
}

/* Writes one file for a network service, only for this start of the VM. It goes to its place in one step, so nobody reads half of it. */
static int put_file(const char *path, mode_t mode, const char *text)
{
    char part[256];
    snprintf(part, sizeof part, "%s.part", path);   /* neither service reads names with this end */
    int f = open(part, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC | O_NOFOLLOW, mode);
    size_t n = strlen(text);
    if (f < 0) return 0;
    int ok = write(f, text, n) == (ssize_t)n;
    close(f);
    return ok && !rename(part, path);
}

#define NM_FILES "/run/NetworkManager/system-connections"
#define NETWORKD_FILES "/run/systemd/network"

/* Tells the VM's network services the address of the private card, before they start. Returns how many such cards there are.
 *
 * They would ask for one over DHCP. The computer outside answers that, but when its firewall is in the way or its network was made anew, no answer comes.
 * Then NetworkManager-wait-online holds up the whole start for a minute, and the desktop with it. give_address() alone does not help: systemd-networkd takes
 * away addresses that it did not give itself. The card's address is known anyway, because it ends with the same number as the hardware address.
 *
 * Both files lie in /run, so nothing on the VM's disk changes, and they are gone at the next start or without the helper. A service that does not run, or that
 * leaves the card alone, never reads its file. Whoever wants other settings for the card gives his own profile in NetworkManager a priority above 1, or his file
 * for systemd-networkd a name before ours. */
static int settle_cards(void)
{
    static const struct { const char *start, *net; } ways[] = {     /* the same as in stills.c */
        {"52:54:00:76:6d:", "10.213.77"}, {"52:54:00:76:6e:", "10.213.79"}, {"52:54:00:61:73:", "10.213.78"}};
    int found = 0;
    DIR *d = opendir("/sys/class/net");
    if (!d) return 0;
    for (struct dirent *e; (e = readdir(d));) {
        char path[320], mac[32] = "", file[128], text[768];
        unsigned number;
        snprintf(path, sizeof path, "/sys/class/net/%s/device", e->d_name);
        if (e->d_name[0] == '.' || access(path, F_OK)) continue;        /* a bridge or VLAN in the VM can have the same address, but is no card */
        snprintf(path, sizeof path, "/sys/class/net/%s/address", e->d_name);
        if (!slurp(path, mac, sizeof mac)) continue;
        mac[17] = 0;
        for (size_t i = 0; i < sizeof ways / sizeof *ways; i++) {
            if (strncasecmp(mac, ways[i].start, 15) || sscanf(mac + 15, "%2x", &number) != 1 || number < 2 || number > 250) continue;
            found++;
            mkdir("/run/NetworkManager", 0755);
            mkdir(NM_FILES, 0700);
            snprintf(file, sizeof file, NM_FILES "/virtmenu-%zu-%u.nmconnection", i, number);
            /* The priority puts it before a general profile for every wired card, which would ask over DHCP again. The number of the profile is made from the address,
             * so that NetworkManager knows it again at the next start. */
            snprintf(text, sizeof text, "[connection]\nid=Virt Menu's private network\nuuid=76697274-6d65-4e75-8%03zx-5254%02x%02x%02x%02x\ntype=ethernet\nautoconnect-priority=1\n\n"
                     "[ethernet]\nmac-address=%s\n\n[ipv4]\nmethod=manual\naddress1=%s.%u/24\nnever-default=true\n\n[ipv6]\nmethod=disabled\n",
                     i, 0u, i == 2 ? 0x61u : 0x76u, i == 2 ? 0x73u : i ? 0x6eu : 0x6du, number, mac, ways[i].net, number);
            int ok = put_file(file, 0600, text);    /* NetworkManager refuses a file that others may read */
            mkdir(NETWORKD_FILES, 0755);
            snprintf(file, sizeof file, NETWORKD_FILES "/05-virtmenu-%zu-%u.network", i, number);
            snprintf(text, sizeof text, "# Written by Virt Menu's helper for this start of the VM\n[Match]\nMACAddress=%s\nKind=!*\n\n[Link]\nRequiredForOnline=no\n\n"
                     "[Network]\nDHCP=no\nLinkLocalAddressing=no\nIPv6AcceptRA=no\nAddress=%s.%u/24\n", mac, ways[i].net, number);
            ok = put_file(file, 0644, text) && ok;
            note(ok ? "The private network card %s has a fixed address, so that the start does not wait for it." : "The address of the private network card %s could not be fixed.", e->d_name);
        }
    }
    closedir(d);
    /* Fedora's SELinux lets NetworkManager read only files with the right label */
    if (found && !access("/sys/fs/selinux/enforce", F_OK) && system("restorecon -R /run/NetworkManager " NETWORKD_FILES)) { /* harmless without SELinux tools */ }
    return found;
}

/* The live picture, the still ones the shared mouse and the watch over the start run apart from each other, and each is started again when it ends. */
static int serve(void)
{
    enum { PARTS = 7, SHOW = 4, LINE, DRIVES };
    int line = far_ready() && far_secret(), alone = far_alone();      /* see far.h. On a computer that is no VM, nothing else has any work */
    pid_t part[PARTS] = {0}, self = getpid();
    setenv("EGL_LOG_LEVEL", "fatal", 0);            /* Mesa would fill the journal about cards that are not its own */
    /* First, because the network services start soon after this. The driver of the card can still be on its way. Looking on for a moment does not hold up the
     * picture, because it happens beside it. */
    if (!alone && !settle_cards() && !fork()) {
        for (int i = 0; i < 50 && !settle_cards(); i++) nap(200);
        _exit(0);
    }
    drop_old_helper();
    for (;;) {
        for (int i = 0; i < PARTS; i++) {
            if (part[i] > 0 || (i >= LINE && !line) || (alone && i < SHOW)) continue;
            part[i] = fork();
            if (part[i]) continue;
            prctl(PR_SET_PDEATHSIG, SIGKILL);
            if (getppid() != self) _exit(1);
            _exit(i >= LINE ? run_line(i == DRIVES) : i == SHOW ? run_show() : i == 3 ? run_boot() : i == 2 ? run_share() : i ? run_stills() : run(NULL));
        }
        pid_t gone = wait(NULL);
        for (int i = 0; i < PARTS; i++)
            if (part[i] == gone) part[i] = 0;
        nap(2000);
    }
}

static int copy_self(void)
{
    char buf[65536];
    ssize_t n;
    unlink(EXE);
    if (mkdir("/usr/local/sbin", 0755) && errno != EEXIST) return 0;
    int in = open("/proc/self/exe", O_RDONLY), out = open(EXE, O_WRONLY | O_CREAT | O_TRUNC, 0755), ok = in >= 0 && out >= 0;
    while (ok && (n = read(in, buf, sizeof buf)) > 0) ok = write(out, buf, (size_t)n) == n;
    if (in >= 0) close(in);
    if (out >= 0) close(out);
    return ok;
}

static int install(void)
{
    FILE *there = fopen(EXE, "rb");
    int keep = newer_than_us(there);                /* the other program brought a newer one */
    if (there) fclose(there);
    if (!keep && !copy_self()) { perror(EXE); return 1; }
    if (access("/run/systemd/system", F_OK)) {
        printf("Copied to " EXE ". This system does not use systemd: start \"" EXE " run\" as root at every boot.\n");
        return 0;
    }
    FILE *f = fopen(UNIT, "w");
    if (!f) { perror(UNIT); return 1; }
    /* As soon as the disk can be read, long before the desktop, and also when the start ends in emergency mode. */
    fprintf(f, "[Unit]\nDescription=Shows this VM in Virt Menu and takes pictures of it for All Shot\n"
               "DefaultDependencies=no\nIgnoreOnIsolate=yes\nRequiresMountsFor=/usr/local/sbin\n"
               "After=systemd-journald.socket systemd-udevd.service\nConflicts=shutdown.target\nBefore=shutdown.target\n\n"
               "[Service]\nExecStart=" EXE " run\nRestart=always\nRestartSec=2\n\n[Install]\nWantedBy=sysinit.target\n");
    fclose(f);
    if (!access("/sys/fs/selinux/enforce", F_OK) && system("restorecon " EXE " " UNIT)) { /* harmless without SELinux tools */ }
    drop_old_helper();
    if (system("systemctl daemon-reload && systemctl reenable virtmenu-helper.service && systemctl restart virtmenu-helper.service"))
        return 1;
    printf("Done. Virt Menu can now show this VM, and All Shot can take pictures of it.\n");
    return 0;
}

/* Lets the kernel write its errors to the serial port as well, from its first moment. That also covers a start that ends before
 * the disk with this helper can be read. The screen stays the main one. */
static int bootlog(int on)
{
    char line[4096] = "";
    if (!access("/etc/default/grub.d", F_OK) && !system("command -v update-grub >/dev/null")) {
        slurp("/proc/cmdline", line, sizeof line);
        if (on && access(GRUB, F_OK) && strstr(line, "console=ttyS0")) {
            printf("The kernel writes to the serial port already.\n");
            return 0;
        }
        if (on) {
            FILE *f = fopen(GRUB, "w");
            if (!f) { perror(GRUB); return 1; }
            fprintf(f, "# Virt Menu: the start also goes to the VM's serial port as text, where Virt Menu shows it.\n"
                       "GRUB_CMDLINE_LINUX_DEFAULT=\"$GRUB_CMDLINE_LINUX_DEFAULT console=ttyS0,115200 console=tty0 loglevel=6 systemd.show_status=true\"\n");
            fclose(f);
        } else if (unlink(GRUB) && errno != ENOENT) { perror(GRUB); return 1; }
        if (system("update-grub")) return 1;
    } else if (!system("command -v grubby >/dev/null")) {
        if (system(on ? "grubby --update-kernel=ALL --args='console=ttyS0,115200 console=tty0 loglevel=6 systemd.show_status=true'"
                      : "grubby --update-kernel=ALL --remove-args='console=ttyS0,115200 console=tty0 loglevel=6 systemd.show_status=true'")) return 1;
    } else {
        printf("This system does not start with GRUB in a way that is known here. Add console=ttyS0,115200 console=tty0 to its kernel options.\n");
        return 1;
    }
    printf("Done. It counts from the next start.\n");
    return 0;
}

/* For "far on": the helper as a service, or started anew so that it reads the new settings. One that was there already stays as it is, unless it is older. */
static int far_put_in(void)
{
    if (access(UNIT, F_OK)) far_mark_alone(1);
    return install();
}

static int uninstall(void)
{
    if (!access(GRUB, F_OK)) bootlog(0);
    if (system("systemctl disable --now virtmenu-helper.service")) { /* it may never have been started */ }
    if (system("rm -f " NM_FILES "/virtmenu-*.nmconnection " NETWORKD_FILES "/05-virtmenu-*.network")) { /* they would be gone with the next start anyway */ }
    unlink(UNIT);
    unlink(EXE);
    printf("The helper is removed. Virt Menu cannot show this VM's graphics card now, and All Shot cannot take pictures of it.\n");
    return 0;
}

int main(int argc, char **argv)
{
    const char *what = argc > 1 ? argv[1] : "install";
    if (geteuid()) { fprintf(stderr, "Run this with sudo.\n"); return 1; }
    if (!strcmp(what, "run")) return argc > 2 ? run(argv[2]) : serve();
    if (!strcmp(what, "share")) return run_share();
    if (!strcmp(what, "show")) return run_show();
    if (!strcmp(what, "install")) { far_mark_alone(0); return install(); }     /* somebody wants all of it */
    if (!strcmp(what, "uninstall")) return uninstall();
    if (!strcmp(what, "line")) return run_line(0);
    if (!strcmp(what, "far")) return far_command(argc - 2, (const char *const *)argv + 2, far_put_in, uninstall);
    if (!strcmp(what, "bootlog") && argc > 2) return bootlog(!strcmp(argv[2], "on"));
    fprintf(stderr, "Use: virtmenu-helper [install | uninstall | bootlog on | bootlog off]\n");
    return 2;
}
