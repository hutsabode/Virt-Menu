/* All Shot Helper for Linux VMs. Runs as a root service and needs nothing from the desktop: it reads the finished
 * screens from the kernel's display driver, so X11, Wayland and the login screen all work.
 * Reading the screen is taken from the Virt Menu helper. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>
#include <drm/drm.h>
#include <drm/drm_fourcc.h>
#include <drm/drm_mode.h>
#include <linux/dma-buf.h>
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES3/gl3.h>
#include <GLES2/gl2ext.h>
#include "link.h"

#define EXE "/usr/local/sbin/allshot-helper"
#define UNIT "/etc/systemd/system/allshot-helper.service"
#define PTR(x) ((__u64)(uintptr_t)(x))

void note(const char *fmt, ...)                     /* to the journal, once for each new message */
{
    static char before[256];
    char now[256];
    va_list a;
    va_start(a, fmt);
    vsnprintf(now, sizeof now, fmt, a);
    va_end(a);
    if (strcmp(now, before)) {
        fprintf(stderr, "%s\n", now);
        strcpy(before, now);
    }
}

/* ---- the display driver ---- */

static int ctl(int fd, unsigned long req, void *arg)
{
    int r;
    do r = ioctl(fd, req, arg); while (r < 0 && (errno == EINTR || errno == EAGAIN));
    return r;
}

struct plane { uint32_t crtc, fb; int primary; int64_t sx, sy, sw, sh; };

static int read_plane(int fd, uint32_t id, struct plane *p)
{
    struct drm_mode_get_plane g = {.plane_id = id};
    if (ctl(fd, DRM_IOCTL_MODE_GETPLANE, &g))
        return 0;
    *p = (struct plane){.crtc = g.crtc_id, .fb = g.fb_id};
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
        if (!strcmp(q.name, "type")) p->primary = v == 1;
        else if (!strcmp(q.name, "SRC_X")) p->sx = v >> 16;
        else if (!strcmp(q.name, "SRC_Y")) p->sy = v >> 16;
        else if (!strcmp(q.name, "SRC_W")) p->sw = v >> 16;
        else if (!strcmp(q.name, "SRC_H")) p->sh = v >> 16;
    }
    return 1;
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
static GLint crop_at;
static int use_gl;

static int start_gl(const char *node)
{
    void *l = dlopen("libEGL.so.1", RTLD_NOW | RTLD_GLOBAL), *g = dlopen("libGLESv2.so.2", RTLD_NOW | RTLD_GLOBAL);
    if (egl) { p_eglTerminate(egl); egl = NULL; }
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
    if (getenv("ALLSHOT_SOFTWARE_GL"))             /* for tests: the processor stands in for the card */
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
    GLuint target, fbo;
    p_glGenTextures(1, &target);
    p_glBindTexture(GL_TEXTURE_2D, target);
    p_glTexStorage2D(GL_TEXTURE_2D, 1, GL_RGBA8, (GLsizei)w, (GLsizei)h);
    p_glGenFramebuffers(1, &fbo);
    p_glBindFramebuffer(GL_FRAMEBUFFER, fbo);
    p_glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, target, 0);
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
    p_glDeleteTextures(1, &target);
    p_glDeleteFramebuffers(1, &fbo);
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


/* ---- taking the pictures ---- */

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

static int shoot_plane(int fd, const struct plane *p, uint32_t index)
{
    struct buffer b;
    char name[64], text[200];
    int ok = 0;
    plug_name(fd, p->crtc, name, sizeof name);
    if (!get_buffer(fd, p->fb, &b)) {
        snprintf(text, sizeof text, "%s: the graphics driver does not let the screen be read.", name);
        link_text(text);
        return 0;
    }
    uint32_t w = p->sw > 0 && p->sx + p->sw <= b.w ? (uint32_t)p->sw : b.w, h = p->sh > 0 && p->sy + p->sh <= b.h ? (uint32_t)p->sh : b.h;
    uint32_t x = w == b.w ? 0 : (uint32_t)p->sx, y = h == b.h ? 0 : (uint32_t)p->sy;    /* monitors may share a buffer */
    uint8_t *out = malloc((size_t)w * h * 4);
    if (out && read_buffer(&b, x, y, w, h, out))
        ok = link_picture(index, w, h, (int32_t)x, (int32_t)y, name, out);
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
                    if (use_gl < 0) use_gl = start_gl(node);
                    done += (uint32_t)shoot_plane(fd, &p, done);
                }
        close(fd);
    }
    if (!done)
        link_text(cards ? "No monitor of this VM is on. It may be asleep." : "This VM has no graphics card that shows anything.");
}

/* ---- commands ---- */

static int run(void)
{
    signal(SIGPIPE, SIG_IGN);
    note("All Shot Helper started.");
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
    fprintf(f, "[Unit]\nDescription=Lets All Shot take pictures of this VM's monitors\n\n[Service]\nExecStart=" EXE " run\n"
               "Restart=always\nRestartSec=2\n\n[Install]\nWantedBy=multi-user.target\n");
    fclose(f);
    if (!access("/sys/fs/selinux/enforce", F_OK) && system("restorecon " EXE " " UNIT)) { /* harmless without SELinux tools */ }
    if (system("systemctl daemon-reload && systemctl enable allshot-helper.service && systemctl restart allshot-helper.service"))
        return 1;
    printf("Done. All Shot can now take pictures of this VM's monitors.\n");
    return 0;
}

static int uninstall(void)
{
    if (system("systemctl disable --now allshot-helper.service")) { /* it may never have been started */ }
    unlink(UNIT);
    unlink(EXE);
    printf("All Shot Helper is removed.\n");
    return 0;
}

int main(int argc, char **argv)
{
    const char *what = argc > 1 ? argv[1] : "install";
    if (geteuid()) { fprintf(stderr, "Run this with sudo.\n"); return 1; }
    if (!strcmp(what, "run")) return run();
    if (!strcmp(what, "install")) return install();
    if (!strcmp(what, "uninstall")) return uninstall();
    fprintf(stderr, "Use: allshot-helper [install | uninstall]\n");
    return 2;
}
