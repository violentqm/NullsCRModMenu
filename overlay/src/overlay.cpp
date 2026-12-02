// OpenROYALE ImGui overlay — milestone 1: injection + rendering proof.
//
// This library is loaded into the game process (added as a DT_NEEDED of
// libg.so by the repackaging step). On load it starts a short-lived thread
// that installs a GOT hook on eglSwapBuffers across every loaded module. The
// hook draws a Dear ImGui HUD each presented frame and then calls the real
// eglSwapBuffers.
//
// There is NO touch input yet (see docs/ARCHITECTURE.md, "Input"): this build
// exists to confirm, on a real device, that our code is injected and that we
// can draw over the Flutter-owned GL surface. Interaction comes next.

#include <EGL/egl.h>
#include <GLES3/gl3.h>
#include <dlfcn.h>
#include <pthread.h>
#include <time.h>
#include <unistd.h>

#include <atomic>

#include <android/log.h>

#include "got_hook.h"
#include "imgui.h"
#include "backends/imgui_impl_opengl3.h"

#define LOGI(...) __android_log_print(ANDROID_LOG_INFO, "ORoyaleOverlay", __VA_ARGS__)

namespace {

using PFN_eglSwapBuffers = EGLBoolean (*)(EGLDisplay, EGLSurface);
void* g_real_swap = nullptr;  // real eglSwapBuffers (set by the hooker)

std::atomic<bool> g_imgui_ready{false};
double g_last_time = 0.0;

double NowSeconds() {
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return ts.tv_sec + ts.tv_nsec / 1e9;
}

void InitImGuiOnce() {
  if (g_imgui_ready.load()) return;
  IMGUI_CHECKVERSION();
  ImGui::CreateContext();
  ImGuiIO& io = ImGui::GetIO();
  io.IniFilename = nullptr;   // don't try to read/write imgui.ini in the app sandbox
  io.LogFilename = nullptr;
  io.BackendPlatformName = "openroyale_overlay";
  ImGui::StyleColorsDark();
  // GLES 3.0 shaders.
  ImGui_ImplOpenGL3_Init("#version 300 es");
  g_last_time = NowSeconds();
  g_imgui_ready.store(true);
  LOGI("ImGui initialized (GL_VERSION=%s)", glGetString(GL_VERSION));
}

void DrawHud(float w, float h) {
  ImGuiIO& io = ImGui::GetIO();

  // Unmissable confirmation banner, top-center, click-through.
  ImGui::SetNextWindowPos(ImVec2(w * 0.5f, 8.0f), ImGuiCond_Always, ImVec2(0.5f, 0.0f));
  ImGui::SetNextWindowBgAlpha(0.55f);
  ImGuiWindowFlags flags = ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_NoInputs |
                           ImGuiWindowFlags_NoNav | ImGuiWindowFlags_AlwaysAutoResize |
                           ImGuiWindowFlags_NoSavedSettings | ImGuiWindowFlags_NoFocusOnAppearing;
  if (ImGui::Begin("##oroyale_hud", nullptr, flags)) {
    ImGui::TextColored(ImVec4(0.49f, 0.36f, 1.0f, 1.0f), "OpenROYALE overlay");
    ImGui::SameLine();
    ImGui::Text(" | %.0f FPS  %.0fx%.0f", io.Framerate, w, h);
  }
  ImGui::End();
}

EGLBoolean HookedSwap(EGLDisplay dpy, EGLSurface surf) {
  InitImGuiOnce();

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

  return reinterpret_cast<PFN_eglSwapBuffers>(g_real_swap)(dpy, surf);
}

void* InstallerThread(void*) {
  // Capture the genuine eglSwapBuffers to chain to.
  g_real_swap = dlsym(RTLD_NEXT, "eglSwapBuffers");
  if (!g_real_swap) g_real_swap = dlsym(RTLD_DEFAULT, "eglSwapBuffers");

  // Libraries (libflutter, libg, ...) load at different times during startup,
  // so re-scan for a while to catch slots that appear late.
  for (int i = 0; i < 60; ++i) {
    gothook::HookAllModules("eglSwapBuffers", reinterpret_cast<void*>(&HookedSwap),
                            &g_real_swap, "libmodmenu.so");
    usleep(500 * 1000);  // 0.5s
  }
  LOGI("installer thread done");
  return nullptr;
}

}  // namespace

__attribute__((constructor)) static void OnLoad() {
  LOGI("libmodmenu loaded; starting installer");
  pthread_t t;
  if (pthread_create(&t, nullptr, &InstallerThread, nullptr) == 0)
    pthread_detach(t);
}
