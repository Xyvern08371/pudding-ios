#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>
#include <unistd.h>
#include <fcntl.h>
#include <dlfcn.h>
#include <pthread.h>
#include <objc/runtime.h>
#include <objc/message.h>

static IMP orig_init = NULL;
static volatile int hooked = 0;

static void
av_say(const char *fmt, ...)
{
    char line[256];
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(line, sizeof(line) - 2, fmt, ap);
    va_end(ap);
    if (n < 0) n = 0;
    if (n > (int)sizeof(line) - 2) n = (int)sizeof(line) - 2;
    line[n++] = '\n';
    int fd = open("/dev/console", O_WRONLY | O_NOCTTY | O_NONBLOCK);
    if (fd >= 0) {
        (void)write(fd, line, (size_t)n);
        close(fd);
    }
}

static BOOL
my_hasFlashlight(id self, SEL cmd)
{
    (void)self; (void)cmd;
    return YES;
}

static id
my_init(id self, SEL cmd)
{
    id ret = self;
    @try {
        if (orig_init != NULL) {
            ret = ((id (*)(id, SEL))orig_init)(self, cmd);
        }
    } @catch (id e) {
        av_say("avflash_fix: caught exception in AVFlashlight init, returning self %p", self);
        ret = self;
    }
    return ret;
}

static void
do_hook(void)
{
    if (hooked) return;
    Class cls = objc_getClass("AVFlashlight");
    if (cls == Nil) return;
    Method hm = class_getClassMethod(cls, sel_registerName("hasFlashlight"));
    if (hm != NULL) {
        method_setImplementation(hm, (IMP)my_hasFlashlight);
    }
    Method im = class_getInstanceMethod(cls, sel_registerName("init"));
    if (im != NULL) {
        orig_init = method_getImplementation(im);
        method_setImplementation(im, (IMP)my_init);
    }
    hooked = 1;
    av_say("avflash_fix: hooked AVFlashlight hasFlashlight=1 init-wrap (cls=%p hasM=%p initM=%p orig_init=%p)",
        (void *)cls, (void *)hm, (void *)im, (void *)orig_init);
}

static void *
hook_thread(void *arg)
{
    (void)arg;
    for (int i = 0; i < 200 && !hooked; i++) {
        if (i == 0 || i == 25) {
            dlopen("/System/Library/PrivateFrameworks/AVFCapture.framework/AVFCapture", RTLD_LAZY);
            dlopen("/System/Library/Frameworks/AVFoundation.framework/AVFoundation", RTLD_LAZY);
        }
        do_hook();
        if (!hooked) usleep(100000);
    }
    return NULL;
}

__attribute__((constructor))
static void
avflash_fix_ctor(void)
{
    const char *prog = getprogname();
    av_say("avflash_fix: loaded into %s", prog ? prog : "?");
    do_hook();
    if (!hooked) {
        pthread_t t;
        if (pthread_create(&t, NULL, hook_thread, NULL) == 0) {
            pthread_detach(t);
        }
    }
}
