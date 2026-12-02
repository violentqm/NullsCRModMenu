// Forwarding shim that replaces OpenROYALE's libscid_sdk.so.
//
// The game's libg.so has `DT_NEEDED libscid_sdk.so`. The injector renames the
// real library to libscid_sdk.so.orig and drops this shim in its place, which:
//   * forwards every SCID symbol libg imports — the real SDK is pulled in as
//     libscid_sdk.so.orig via our DT_NEEDED (added with patchelf), and a
//     distinct SONAME (libscidshim.so) keeps the linker from treating the two
//     as the same library and dropping .orig;
//   * loads our overlay — clashserverlua.so is also a DT_NEEDED;
//   * forwards JNI_OnLoad to the real SDK. The app loads libscid_sdk.so through
//     System.loadLibrary, so the Java runtime calls OUR JNI_OnLoad. The real
//     SCID SDK registers its native methods / caches classes in its own
//     JNI_OnLoad; if we don't call it, the game later invokes a JNI method on a
//     class that was never cached and ART aborts ("java_class == null in
//     GetStaticMethodID"). We resolve the real library beside us (.orig) and
//     chain to its JNI_OnLoad on the same (class-loader-bearing) thread.

#include <android/log.h>
#include <dlfcn.h>
#include <fcntl.h>
#include <jni.h>
#include <stdarg.h>
#include <stdio.h>
#include <unistd.h>

// Log to logcat and to /data/data/<pkg>/oroyale_overlay.log (same file the
// overlay uses), so the timeline survives logcat rotation.
static void slog(const char* fmt, ...) {
  char buf[512];
  va_list ap;
  va_start(ap, fmt);
  vsnprintf(buf, sizeof buf, fmt, ap);
  va_end(ap);
  __android_log_print(ANDROID_LOG_INFO, "ORoyaleOverlay", "%s", buf);
  int cf = open("/proc/self/cmdline", O_RDONLY);
  if (cf >= 0) {
    char cmd[256] = {0};
    ssize_t r = read(cf, cmd, sizeof cmd - 1);
    close(cf);
    if (r > 0) {
      char path[400];
      snprintf(path, sizeof path, "/data/data/%s/oroyale_overlay.log", cmd);
      int fd = open(path, O_WRONLY | O_CREAT | O_APPEND, 0644);
      if (fd >= 0) { dprintf(fd, "%s\n", buf); close(fd); }
    }
  }
}

__attribute__((visibility("default"))) jint JNI_OnLoad(JavaVM* vm, void* reserved) {
  slog("scid shim: JNI_OnLoad entered");
  Dl_info info;
  if (dladdr((void*)JNI_OnLoad, &info) && info.dli_fname) {
    char orig[1024];
    snprintf(orig, sizeof orig, "%s.orig", info.dli_fname);  // libscid_sdk.so.orig, same dir
    void* h = dlopen(orig, RTLD_NOW | RTLD_NOLOAD);          // already loaded via DT_NEEDED
    if (!h) h = dlopen(orig, RTLD_NOW);
    if (h) {
      typedef jint (*onload_t)(JavaVM*, void*);
      onload_t real = (onload_t)dlsym(h, "JNI_OnLoad");
      if (real) {
        slog("scid shim: forwarding JNI_OnLoad to %s", orig);
        jint v = real(vm, reserved);
        slog("scid shim: real JNI_OnLoad returned %d", (int)v);
        return v >= JNI_VERSION_1_6 ? v : JNI_VERSION_1_6;
      }
      slog("scid shim: real SDK has no JNI_OnLoad (ok)");
    } else {
      slog("scid shim: could not open %s: %s", orig, dlerror());
    }
  }
  return JNI_VERSION_1_6;
}
