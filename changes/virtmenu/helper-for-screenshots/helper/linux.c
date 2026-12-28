/* Virt Menu Helper for Linux VMs. Runs as a root service and needs nothing from the desktop: it reads the
 * finished screen from the kernel's display driver, so X11, Wayland and the login screen all work. The shared
 * memory is a PCI device that is mapped directly, and keyboard and mouse go in through uinput. */
#define _GNU_SOURCE
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include <drm/drm.h>
#include <drm/drm_fourcc.h>
#include <drm/drm_mode.h>
#include <linux/dma-buf.h>
#include <linux/uinput.h>
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES3/gl3.h>
#include <GLES2/gl2ext.h>
#include "helper.h"

#define EXE "/usr/local/sbin/virtmenu-helper"
#define UNIT "/etc/systemd/system/virtmenu-helper.service"
#define LOAD(x) __atomic_load_n(&(x), __ATOMIC_ACQUIRE)
#define STORE(x, v) __atomic_store_n(&(x), (v), __ATOMIC_RELEASE)
#define PTR(x) ((__u64)(uintptr_t)(x))

static struct pic *pic;
static uint8_t *frames;                             /* the same memory from PIC_FRAMES_AT on, mapped for fast writing */
static size_t pic_size;
static atomic_int active;
static atomic_int sent_x = -1, sent_y;              /* where the window last put the pointer */
static atomic_llong sent_at;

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

void note(const char *fmt, ...)              /* to the journal, once for each new message */
{
    static char before[256];
    char now[256];
    va_list a;
    va_start(a, fmt);
    vsnprintf(now, sizeof now, fmt, a);
    va_end(a);
    if (strcmp(now, before)) {
        char line[300];
        fprintf(stderr, "%s\n", now);
        snprintf(line, sizeof line, "%.1f %s", ms() / 1000.0, now);
        if (pic) pic_log(pic, line);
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
             errno == EPERM ? " Secure Boot in the VM blocks this. Turn it off for this VM." : "");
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

struct plane { uint32_t id, crtc, fb; int cursor, primary; int64_t x, y, sx, sy, sw, sh; };
struct screen { int fd, real; char node[64], driver[32], name[128]; };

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
    }
    return 1;
}

/* The planes that show the main picture and the pointer of the first monitor. */
static int read_planes(int fd, struct plane *main, struct plane *cursor)
{
    uint32_t ids[128];
    struct drm_mode_get_plane_res r = {.plane_id_ptr = PTR(ids), .count_planes = 128};
    struct plane p;
    main->fb = cursor->fb = 0;
    if (ctl(fd, DRM_IOCTL_MODE_GETPLANERESOURCES, &r))
        return 0;
    if (r.count_planes > 128) r.count_planes = 128;
    for (uint32_t i = 0; i < r.count_planes && !main->fb; i++)
        if (read_plane(fd, ids[i], &p) && p.primary)
            *main = p;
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

/* A real card that shows something, or any card that does. */
static int find_screen(struct screen *best)
{
    best->fd = -1;
    for (int i = 0; i < 16; i++) {
        struct screen s = {0};
        struct plane a, b;
        snprintf(s.node, sizeof s.node, "/dev/dri/card%d", i);
        s.fd = open(s.node, O_RDWR | O_CLOEXEC);
        if (s.fd < 0)
            continue;
        ctl(s.fd, DRM_IOCTL_DROP_MASTER, NULL);     /* the first to open a card would own it */
        struct drm_version v = {.name = s.driver, .name_len = sizeof s.driver - 1};
        struct drm_set_client_cap planes = {DRM_CLIENT_CAP_UNIVERSAL_PLANES, 1}, atomic = {DRM_CLIENT_CAP_ATOMIC, 1};
        ctl(s.fd, DRM_IOCTL_VERSION, &v);
        ctl(s.fd, DRM_IOCTL_SET_CLIENT_CAP, &planes);
        ctl(s.fd, DRM_IOCTL_SET_CLIENT_CAP, &atomic);
        s.real = !is_virtual(s.driver);
        if (!read_planes(s.fd, &a, &b) || (best->fd >= 0 && best->real >= s.real)) {
            close(s.fd);
            continue;
        }
        if (best->fd >= 0) close(best->fd);
        snprintf(s.name, sizeof s.name, "%s", s.driver);
        *best = s;
    }
    return best->fd >= 0;
}

struct buffer { uint32_t w, h, format, pitch[4], offset[4]; uint64_t modifier; int fd[4], n; };

static void drop_buffer(struct buffer *b)
{
    for (int i = 0; i < b->n; i++) close(b->fd[i]);
    b->n = 0;
}

static int get_buffer(int card, uint32_t fb, struct buffer *b)
{
    struct drm_mode_fb_cmd2 f = {.fb_id = fb};
    b->n = 0;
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
    X(glGetUniformLocation) X(glUniform4f) X(glViewport) X(glDrawArrays) X(glReadPixels) X(glDeleteTextures) \
    X(glGetError) X(glGenVertexArrays) X(glBindVertexArray) X(glDeleteFramebuffers) X(glPixelStorei) X(glGetString)
#define DECL(f) static __typeof__(&f) p_##f;
EGL_FNS(DECL)
GL_FNS(DECL)
static PFNEGLCREATEIMAGEKHRPROC make_image;
static PFNEGLDESTROYIMAGEKHRPROC drop_image;
static PFNGLEGLIMAGETARGETTEXTURE2DOESPROC image_to_texture;
static EGLDisplay egl;
static GLuint target, fbo;
static GLint crop_at;
static uint32_t target_w, target_h;
static int use_gl;

static int start_gl(const char *node)
{
    void *l = dlopen("libEGL.so.1", RTLD_NOW | RTLD_GLOBAL), *g = dlopen("libGLESv2.so.2", RTLD_NOW | RTLD_GLOBAL);
    if (egl) { p_eglTerminate(egl); egl = NULL; }
    target_w = target_h = 0;
    if (!l || !g) { note("No EGL library: the picture is read without the graphics card."); return 0; }
#define FIND_EGL(f) if (!(p_##f = (__typeof__(p_##f))dlsym(l, #f))) return 0;
#define FIND_GL(f) if (!(p_##f = (__typeof__(p_##f))dlsym(g, #f))) return 0;
    EGL_FNS(FIND_EGL)
    GL_FNS(FIND_GL)
    PFNEGLQUERYDEVICESEXTPROC devices = (void *)p_eglGetProcAddress("eglQueryDevicesEXT");
    PFNEGLQUERYDEVICESTRINGEXTPROC device_text = (void *)p_eglGetProcAddress("eglQueryDeviceStringEXT");
    PFNEGLGETPLATFORMDISPLAYEXTPROC display = (void *)p_eglGetProcAddress("eglGetPlatformDisplayEXT");
    make_image = (void *)p_eglGetProcAddress("eglCreateImageKHR");
    drop_image = (void *)p_eglGetProcAddress("eglDestroyImageKHR");
    image_to_texture = (void *)p_eglGetProcAddress("glEGLImageTargetTexture2DOES");
    if (!devices || !device_text || !display || !make_image || !drop_image || !image_to_texture) return 0;
    EGLDeviceEXT list[16], pick = NULL;
    EGLint n = 0, count = 0;
    devices(16, list, &n);
    for (int i = 0; i < n; i++) {
        const char *path = device_text(list[i], EGL_DRM_DEVICE_FILE_EXT);
        if (path && !strcmp(path, node)) pick = list[i];
    }
    if (getenv("VIRTMENU_SOFTWARE_GL"))             /* for tests: the processor stands in for the card */
        for (int i = 0; i < n; i++)
            if (!device_text(list[i], EGL_DRM_DEVICE_FILE_EXT)) pick = list[i];
    if (!pick) return 0;
    egl = display(EGL_PLATFORM_DEVICE_EXT, pick, NULL);
    static const EGLint cfg_want[] = {EGL_SURFACE_TYPE, 0, EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT, EGL_NONE};
    static const EGLint ctx_want[] = {EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE};
    EGLConfig cfg;
    if (!egl || !p_eglInitialize(egl, NULL, NULL) || !p_eglBindAPI(EGL_OPENGL_ES_API) ||
        !p_eglChooseConfig(egl, cfg_want, &cfg, 1, &count) || !count)
        return 0;
    EGLContext ctx = p_eglCreateContext(egl, cfg, EGL_NO_CONTEXT, ctx_want);
    if (!ctx || !p_eglMakeCurrent(egl, EGL_NO_SURFACE, EGL_NO_SURFACE, ctx)) return 0;
    static const char *vs = "#version 300 es\nout vec2 at;uniform vec4 crop;void main(){vec2 p=vec2(gl_VertexID&1,gl_VertexID>>1);"
        "at=crop.xy+p*crop.zw;gl_Position=vec4(p*2.0-1.0,0,1);}";
    static const char *fs = "#version 300 es\n#extension GL_OES_EGL_image_external_essl3 : require\nprecision highp float;"
        "in vec2 at;out vec4 c;uniform samplerExternalOES t;void main(){c=texture(t,at).bgra;}";     /* BGRA in memory */
    GLuint prog = p_glCreateProgram(), vao;
    for (int i = 0; i < 2; i++) {
        GLuint s = p_glCreateShader(i ? GL_FRAGMENT_SHADER : GL_VERTEX_SHADER);
        GLint ok = 0;
        p_glShaderSource(s, 1, i ? &fs : &vs, NULL);
        p_glCompileShader(s);
        p_glGetShaderiv(s, GL_COMPILE_STATUS, &ok);
        if (!ok) return 0;
        p_glAttachShader(prog, s);
    }
    p_glLinkProgram(prog);
    p_glUseProgram(prog);
    crop_at = p_glGetUniformLocation(prog, "crop");
    p_glGenVertexArrays(1, &vao);
    p_glBindVertexArray(vao);
    p_glPixelStorei(GL_PACK_ALIGNMENT, 4);
    note("Reading the screen with %s.", (const char *)p_glGetString(GL_RENDERER));
    return p_glGetError() == GL_NO_ERROR;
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
    p_glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
    p_glReadPixels(0, 0, (GLsizei)w, (GLsizei)h, GL_RGBA, GL_UNSIGNED_BYTE, out);
    GLenum err = p_glGetError();
    p_glDeleteTextures(1, &tex);
    drop_image(egl, img);
    return err == GL_NO_ERROR;
}

/* Works for plain buffers only, which is what virtual and very simple cards use. */
static int read_plain(const struct buffer *b, uint32_t x, uint32_t y, uint32_t w, uint32_t h, uint8_t *out)
{
    if ((b->modifier != DRM_FORMAT_MOD_LINEAR && b->modifier != DRM_FORMAT_MOD_INVALID) ||
        (b->format != DRM_FORMAT_XRGB8888 && b->format != DRM_FORMAT_ARGB8888))
        return 0;
    size_t size = b->offset[0] + (size_t)b->pitch[0] * b->h;
    uint8_t *m = mmap(NULL, size, PROT_READ, MAP_SHARED, b->fd[0], 0);
    if (m == MAP_FAILED) return 0;
    struct dma_buf_sync s = {DMA_BUF_SYNC_START | DMA_BUF_SYNC_READ};
    ctl(b->fd[0], DMA_BUF_IOCTL_SYNC, &s);
    for (uint32_t i = 0; i < h; i++)
        memcpy(out + (size_t)i * w * 4, m + b->offset[0] + (size_t)(y + i) * b->pitch[0] + (size_t)x * 4, (size_t)w * 4);
    s.flags = DMA_BUF_SYNC_END | DMA_BUF_SYNC_READ;
    ctl(b->fd[0], DMA_BUF_IOCTL_SYNC, &s);
    munmap(m, size);
    return 1;
}

static int read_buffer(const struct buffer *b, uint32_t x, uint32_t y, uint32_t w, uint32_t h, uint8_t *out)
{
    if (use_gl && read_with_gl(b, x, y, w, h, out)) return 1;
    return read_plain(b, x, y, w, h, out);
}

/* ---- writing ---- */

static size_t slot_bytes(uint32_t w, uint32_t h) { return ((size_t)w * h * 4 + 4095) & ~(size_t)4095; }

static int start_picture(const struct screen *s, uint32_t w, uint32_t h)
{
    size_t room = (pic_size - PIC_FRAMES_AT) / slot_bytes(w, h);
    STORE(pic->slots, 0);
    memcpy(pic->adapter, s->name, sizeof pic->adapter);
    pic->width = w;
    pic->height = h;
    pic->method = use_gl ? PIC_BY_GPU : PIC_BY_GDI;
    pic->latest = 0;
    STORE(pic->fault, room < 2 ? 1 : 0);
    if (room < 2) { note("%ux%u needs more than the %zu MiB of shared memory.", w, h, pic_size >> 20); return 0; }
    STORE(pic->slots, room > PIC_SLOTS ? PIC_SLOTS : (uint32_t)room);
    note("Copying %ux%u from %s (%s).", w, h, s->name, s->node);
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

static void copy_pointer(int card, const struct plane *p)
{
    static uint32_t shown;
    static uint32_t px[256 * 256], small[PIC_CURSOR_MAX * PIC_CURSOR_MAX];
    static long long checked;
    if (!p->fb) {
        STORE(pic->cur_visible, 0);
        return;
    }
    /* The kernel does not say which point of the pointer image points. When the pointer rests, it is where the
       window put it. */
    int ax = atomic_load(&sent_x), ay = atomic_load(&sent_y);
    if (ax >= 0 && ms() - atomic_load(&sent_at) > 60 && ax >= p->x && ay >= p->y && ax - p->x < PIC_CURSOR_MAX &&
        ay - p->y < PIC_CURSOR_MAX && (pic->cur_hot_x != (uint32_t)(ax - p->x) || pic->cur_hot_y != (uint32_t)(ay - p->y))) {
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
    if (b.w <= 256 && b.h <= 256 && read_buffer(&b, 0, 0, b.w, b.h, (uint8_t *)px)) {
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

static void copy_screen(struct screen *s)
{
    uint8_t *now = NULL, *last = NULL;
    uint32_t w = 0, h = 0;
    int fails = 0;
    long long look = ms() + 3000;
    use_gl = start_gl(s->node);
    while (atomic_load(&active) && fails < 50) {
        struct plane m, c;
        struct buffer b;
        STORE(pic->beat, pic->beat + 1);
        wait_for_refresh(s->fd);
        if (!s->real && ms() > look) {              /* has the real card started to show something? */
            struct screen t;
            int better = find_screen(&t) && t.real;
            if (t.fd >= 0) close(t.fd);
            if (better) break;
            look = ms() + 3000;
        }
        if (!read_planes(s->fd, &m, &c) || !get_buffer(s->fd, m.fb, &b)) {
            fails++;
            nap(20);
            continue;
        }
        uint32_t bw = m.sw > 0 && m.sx + m.sw <= b.w ? (uint32_t)m.sw : b.w, bh = m.sh > 0 && m.sy + m.sh <= b.h ? (uint32_t)m.sh : b.h;
        uint32_t x = bw == b.w ? 0 : (uint32_t)m.sx, y = bh == b.h ? 0 : (uint32_t)m.sy;
        if (bw != w || bh != h) {
            w = bw; h = bh;
            free(now); free(last);
            now = malloc(slot_bytes(w, h));
            last = calloc(1, slot_bytes(w, h));
            if (!now || !last || !start_picture(s, w, h)) { drop_buffer(&b); nap(1000); break; }
        }
        long long began = us();
        if (read_buffer(&b, x, y, w, h, now)) {
            fails = 0;
            if (!pic->seq || memcmp(now, last, (size_t)w * h * 4)) {
                write_picture(now);
                pic->copy_us = (uint32_t)(us() - began);
                uint8_t *t = last; last = now; now = t;
            }
        } else {
            note("This card's picture format (%.4s, layout %llx) cannot be read.", (char *)&b.format, (unsigned long long)b.modifier);
            fails++;
        }
        drop_buffer(&b);
        copy_pointer(s->fd, &c);
    }
    if (fails) nap(500);
    free(now);
    free(last);
}

/* ---- keyboard and mouse ---- */

static int keys = -1, tablet = -1;
static uint8_t held[KEY_MAX + 1];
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

static void play(const struct pic_input *e)
{
    static int wheel[2];
    static int last = -1;                           /* clicks belong to the device that moved */
    if (last < 0) last = tablet;
    switch (e->type & 0xffff) {
    case IN_MOVE_TO:
        if (!pic->width || !pic->height) return;
        emit(tablet, EV_ABS, ABS_X, (int)(((int64_t)e->a * 2 + 1) * 32768 / pic->width));
        emit(tablet, EV_ABS, ABS_Y, (int)(((int64_t)e->b * 2 + 1) * 32768 / pic->height));
        emit(tablet, EV_SYN, SYN_REPORT, 0);
        atomic_store(&sent_x, e->a);
        atomic_store(&sent_y, e->b);
        atomic_store(&sent_at, ms());
        last = tablet;
        break;
    case IN_MOVE_BY:
        emit(keys, EV_REL, REL_X, e->a);
        emit(keys, EV_REL, REL_Y, e->b);
        emit(keys, EV_SYN, SYN_REPORT, 0);
        atomic_store(&sent_x, -1);
        last = keys;
        break;
    case IN_BUTTON:
        if (e->a < 1 || e->a > 5) return;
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

static void *input_thread(void *unused)
{
    (void)unused;
    uint32_t beat = LOAD(pic->host_beat);
    long long heard = 0;
    for (;;) {
        long long now = ms();
        if (LOAD(pic->host_beat) != beat) {
            beat = LOAD(pic->host_beat);
            if (!atomic_exchange(&active, 1)) {
                STORE(pic->in_tail, LOAD(pic->in_head));
                note("A window opened.");
            }
            heard = now;
        } else if (now - heard > 2000 && atomic_exchange(&active, 0)) {
            for (int i = 1; i < 248; i++)
                if (held[i]) play(&(struct pic_input){IN_KEY | (uint32_t)i << 16, 0, 0, 0});
            note("The window closed.");
            for (int i = 1; i <= 5; i++) play(&(struct pic_input){IN_BUTTON, i, 0, 0});
        }
        if (!atomic_load(&active)) {
            STORE(pic->beat, pic->beat + 1);
            nap(50);
            continue;
        }
        uint32_t tail = pic->in_tail, head = LOAD(pic->in_head);
        if (head - tail > PIC_INPUTS) tail = head;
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

/* ---- commands ---- */

static int run(const char *file)
{
    while (!(file ? open_file(file) : find_memory())) {
        if (file) return 1;
        if (link_possible()) {
            note("The private network is used for the picture.");
            pic = open_link(&pic_size);
            if (!pic) return 1;
            frames = (uint8_t *)pic + PIC_FRAMES_AT;
            break;
        }
        nap(3000);
    }
    if (pic_size < PIC_FRAMES_AT + 4096) return 1;
    if (system("modprobe uinput 2>/dev/null")) { /* built into the kernel, or the open below says why */ }
    keys = make_device("Virt Menu keyboard and mouse", 0);
    tablet = make_device("Virt Menu tablet", 1);
    STORE(pic->slots, 0);
    pic->session = (uint32_t)ms();
    memcpy(pic->magic, PIC_MAGIC, 8);
    char system[200] = "";
    if (slurp("/proc/sys/kernel/osrelease", system, sizeof system)) system[strcspn(system, "\n")] = 0;
    note("Helper started on Linux %s with %zu MiB of shared memory.", system, pic_size >> 20);
    note("Keyboard %s, mouse %s.", keys < 0 ? "missing" : "ready", tablet < 0 ? "missing" : "ready");
    pthread_t t;
    if (pthread_create(&t, NULL, input_thread, NULL)) return 1;
    for (;;) {
        struct screen s;
        if (!atomic_load(&active)) { nap(30); continue; }
        if (!find_screen(&s)) {
            STORE(pic->fault, 2);
            note("No graphics card in this VM shows anything.");
            STORE(pic->beat, pic->beat + 1);
            nap(500);
            continue;
        }
        copy_screen(&s);
        close(s.fd);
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
    if (!copy_self()) { perror(EXE); return 1; }
    if (access("/run/systemd/system", F_OK)) {
        printf("Copied to " EXE ". This system does not use systemd: start \"" EXE " run\" as root at every boot.\n");
        return 0;
    }
    FILE *f = fopen(UNIT, "w");
    if (!f) { perror(UNIT); return 1; }
    fprintf(f, "[Unit]\nDescription=Shows this VM's graphics card in the Virt Menu window\n\n[Service]\nExecStart=" EXE " run\n"
               "Restart=always\nRestartSec=2\n\n[Install]\nWantedBy=multi-user.target\n");
    fclose(f);
    if (!access("/sys/fs/selinux/enforce", F_OK) && system("restorecon " EXE " " UNIT)) { /* harmless without SELinux tools */ }
    if (system("systemctl daemon-reload && systemctl enable virtmenu-helper.service && systemctl restart virtmenu-helper.service"))
        return 1;
    printf("Done. This VM's picture now shows in the Virt Menu window, and still on its own monitor.\n");
    return 0;
}

static int uninstall(void)
{
    if (system("systemctl disable --now virtmenu-helper.service")) { /* it may never have been started */ }
    unlink(UNIT);
    unlink(EXE);
    printf("Virt Menu Helper is removed.\n");
    return 0;
}

int main(int argc, char **argv)
{
    const char *what = argc > 1 ? argv[1] : "install";
    if (geteuid()) { fprintf(stderr, "Run this with sudo.\n"); return 1; }
    if (!strcmp(what, "run")) return run(argc > 2 ? argv[2] : NULL);
    if (!strcmp(what, "install")) return install();
    if (!strcmp(what, "uninstall")) return uninstall();
    fprintf(stderr, "Use: virtmenu-helper [install | uninstall]\n");
    return 2;
}
