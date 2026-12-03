// OpenROYALE ImGui overlay — injection + rendering.
//
// Loaded into the game process (as a DT_NEEDED of the companion shim). On load
// it starts a thread that GOT-hooks eglSwapBuffers across every loaded module
// (libg.so imports it via the PLT, so its slot gets patched). The hook draws a
// Dear ImGui HUD each presented frame and then calls the real eglSwapBuffers.
//
// Built for GLES2 (ImGui's ES2 backend path: "#version 100", no VAOs) so it
// renders on both GLES2 and GLES3 contexts — a GLES3-only build drew nothing on
// a GLES2 game context (no crash, no pixels). Logs heavily to logcat tag
// "ORoyaleOverlay" so a device run shows exactly how far it got.

#include <EGL/egl.h>
#include <GLES2/gl2.h>
#include <dlfcn.h>
#include <fcntl.h>
#include <pthread.h>
#include <time.h>
#include <unistd.h>

#include <atomic>
#include <cstdarg>
#include <cstdio>
#include <mutex>

#include <android/log.h>

#include "got_hook.h"
#include "imgui.h"
#include "backends/imgui_impl_opengl3.h"

// Persistent log: logcat gets flooded by the ROM (dumpsys spam) and rotates, so
// also append to /data/data/<pkg>/oroyale_overlay.log (readable by the root
// injector). got_hook.cpp calls ORoyaleFileLog too, so the file captures the
// whole timeline up to a crash.
extern "C" void ORoyaleFileLog(const char* line) {
  static std::atomic<int> s_fd{-2};
  int fd = s_fd.load();
  if (fd == -2) {
    int want = -1, cf = open("/proc/self/cmdline", O_RDONLY);
    if (cf >= 0) {
      char cmd[256] = {0};
      ssize_t r = read(cf, cmd, sizeof cmd - 1);
      close(cf);
      if (r > 0) {
        char path[400];
        snprintf(path, sizeof path, "/data/data/%s/oroyale_overlay.log", cmd);
        want = open(path, O_WRONLY | O_CREAT | O_APPEND, 0644);
      }
    }
    int expected = -2;
    if (!s_fd.compare_exchange_strong(expected, want)) {
      if (want >= 0) close(want);
      fd = s_fd.load();
    } else {
      fd = want;
    }
  }
  if (fd >= 0) dprintf(fd, "%s\n", line);
}

static void olog(const char* fmt, ...) {
  char buf[512];
  va_list ap;
  va_start(ap, fmt);
  vsnprintf(buf, sizeof buf, fmt, ap);
  va_end(ap);
  __android_log_print(ANDROID_LOG_INFO, "ORoyaleOverlay", "%s", buf);
  ORoyaleFileLog(buf);
}
#define LOGI(...) olog(__VA_ARGS__)
#define LOGW(...) olog(__VA_ARGS__)

namespace {

using PFN_eglSwapBuffers = EGLBoolean (*)(EGLDisplay, EGLSurface);
void* g_real_swap = nullptr;  // real eglSwapBuffers (set by the hooker)

std::atomic<bool> g_imgui_ready{false};
std::atomic<bool> g_init_failed{false};
std::atomic<long> g_frames{0};
std::atomic<bool> g_warned_ctx{false};
double g_last_time = 0.0;

// Bind to the single GL context we initialize on. The game presents from more
// than one context/thread (loader + main); ImGui and its GL objects are not
// shareable across contexts, so we draw only on the bound one and pass every
// other swap straight through. The mutex serializes in case our hook is ever
// entered concurrently.
EGLContext g_ctx = EGL_NO_CONTEXT;
std::mutex g_mtx;

double NowSeconds() {
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return ts.tv_sec + ts.tv_nsec / 1e9;
}

void InitImGuiOnce() {
  if (g_imgui_ready.load() || g_init_failed.load()) return;
  LOGI("first hooked swap; GL_VERSION=%s GL_RENDERER=%s",
       (const char*)glGetString(GL_VERSION), (const char*)glGetString(GL_RENDERER));
  IMGUI_CHECKVERSION();
  ImGui::CreateContext();
  ImGuiIO& io = ImGui::GetIO();
  io.IniFilename = nullptr;
  io.LogFilename = nullptr;
  io.BackendPlatformName = "openroyale_overlay";
  ImGui::StyleColorsDark();
  // ES2-compatible shaders; works on ES2 and ES3 contexts alike.
  bool ok = ImGui_ImplOpenGL3_Init("#version 100");
  if (!ok) {
    LOGW("ImGui_ImplOpenGL3_Init failed");
    g_init_failed.store(true);
    return;
  }
  g_last_time = NowSeconds();
  g_imgui_ready.store(true);
  LOGI("ImGui initialized OK (GLES2 backend)");
}

void DrawHud(float w, float h) {
  ImGuiIO& io = ImGui::GetIO();

  // Guaranteed-visible marker drawn straight into the foreground draw list,
  // independent of any window logic: a violet bar + label across the top.
  ImDrawList* fg = ImGui::GetForegroundDrawList();
  fg->AddRectFilled(ImVec2(0, 0), ImVec2(w, 6.0f), IM_COL32(124, 92, 255, 255));
  fg->AddText(ImVec2(10, 10), IM_COL32(255, 255, 255, 255), "OpenROYALE overlay");

  // Status window (no input yet).
  ImGui::SetNextWindowPos(ImVec2(w * 0.5f, 26.0f), ImGuiCond_Always, ImVec2(0.5f, 0.0f));
  ImGui::SetNextWindowBgAlpha(0.65f);
  ImGuiWindowFlags flags = ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_NoInputs |
                           ImGuiWindowFlags_NoNav | ImGuiWindowFlags_AlwaysAutoResize |
                           ImGuiWindowFlags_NoSavedSettings | ImGuiWindowFlags_NoFocusOnAppearing;
  if (ImGui::Begin("##oroyale_hud", nullptr, flags)) {
    ImGui::Text("overlay active  |  %.0f FPS  %.0fx%.0f", io.Framerate, w, h);
  }
  ImGui::End();
}

EGLBoolean HookedSwap(EGLDisplay dpy, EGLSurface surf) {
  long n = g_frames.fetch_add(1);
  if (n == 0) LOGI("HookedSwap first call");
  EGLContext cur = eglGetCurrentContext();

  {
    std::lock_guard<std::mutex> lk(g_mtx);
    // Initialize once, on the first swap that has a real current context.
    if (!g_imgui_ready.load() && !g_init_failed.load() && cur != EGL_NO_CONTEXT) {
      InitImGuiOnce();
      if (g_imgui_ready.load()) { g_ctx = cur; LOGI("bound to EGLContext %p", cur); }
    }
    if (g_imgui_ready.load() && cur == g_ctx && cur != EGL_NO_CONTEXT) {
      EGLint w = 0, h = 0;
      eglQuerySurface(dpy, surf, EGL_WIDTH, &w);
      eglQuerySurface(dpy, surf, EGL_HEIGHT, &h);
      if (w > 0 && h > 0) {
        ImGuiIO& io = ImGui::GetIO();
        io.DisplaySize = ImVec2((float)w, (float)h);
        double now = NowSeconds();
        io.DeltaTime = (float)(now - g_last_time > 0 ? now - g_last_time : 1.0 / 60.0);
        g_last_time = now;
        ImGui_ImplOpenGL3_NewFrame();
        ImGui::NewFrame();
        DrawHud((float)w, (float)h);
        ImGui::Render();
        ImGui_ImplOpenGL3_RenderDrawData(ImGui::GetDrawData());
      }
    } else if (g_imgui_ready.load() && cur != g_ctx && !g_warned_ctx.exchange(true)) {
      LOGI("not drawing on other EGLContext %p (bound %p)", cur, g_ctx);
    }
  }
  return reinterpret_cast<PFN_eglSwapBuffers>(g_real_swap)(dpy, surf);
}

void* InstallerThread(void*) {
  g_real_swap = dlsym(RTLD_NEXT, "eglSwapBuffers");
  if (!g_real_swap) g_real_swap = dlsym(RTLD_DEFAULT, "eglSwapBuffers");
  LOGI("installer start; real eglSwapBuffers=%p", g_real_swap);

  // Re-scan for ~60 s: libg/libflutter load at different times during startup.
  int total = 0;
  for (int i = 0; i < 120; ++i) {
    int n = gothook::HookAllModules("eglSwapBuffers", reinterpret_cast<void*>(&HookedSwap),
                                    &g_real_swap, "clashserverlua.so");
    n += gothook::HookAllModules("eglSwapBuffersWithDamageKHR", reinterpret_cast<void*>(&HookedSwap),
                                 &g_real_swap, "clashserverlua.so");
    if (n) { total += n; LOGI("installed %d hook slot(s) this pass (total %d)", n, total); }
    usleep(500 * 1000);
  }
  LOGI("installer done; total slots=%d, frames seen=%ld", total, g_frames.load());
  return nullptr;
}

}  // namespace

__attribute__((constructor)) static void OnLoad() {
  LOGI("libmodmenu/clashserverlua loaded; starting installer");
  pthread_t t;
  if (pthread_create(&t, nullptr, &InstallerThread, nullptr) == 0)
    pthread_detach(t);
}
