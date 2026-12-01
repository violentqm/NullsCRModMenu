#!/usr/bin/env python3
"""
Patch clashserverlua.so (the ImGui mod menu in Nulls v16) in place.

Only the menu library is touched; libg.so / classes.dex (server
communication) are never modified.

Changes
  1. Remove the "Freeze enemy", "Free cards", "Auto play" (with its Slot Y
     panel) and "Elixir speed" controls from the menu. Their toggles live in
     .bss and are only ever set by those buttons, so with the buttons gone
     the features stay off.
  2. Fix Auto detection of "Me:" (P0 / P1). The original heuristic depends on
     a "top bar" counter (0x11bc30) that the library resets but never
     increments, and on one player's elixir ticking far more often than the
     other's, so it rarely resolves. Auto mode now reads the orientation of
     the battle camera that the menu already captures every frame
     (m0 at 0x10c238, timestamp at 0x10c230): m0 > 0 -> P1, m0 < 0 -> P0.
     This is the same rule the library already uses elsewhere for Auto
     "Flip labels", so Auto Me and Auto Flip labels now agree. If no fresh
     camera sample exists, it falls back to the old heuristic.
     Auto "Flip labels" is derived from the detected player, so fixing
     detection fixes Auto flip too.
  3. Restyle the menu toggle (the collapsed "Elixir" window title bar): while
     collapsed it is a medium-sized, ~70% transparent grey-white bar with
     faint "Menu" text, about 22% of the screen's short side wide. Tap the
     arrow (or double-tap the bar) to open it as before.
  4. Panic toggle: a small square "P" button right next to the menu toggle
     (right of it, or left if there is no room). Tapping it hides every
     overlay the menu draws (labels, HUD, previews, landing points, debug
     text, ...) by emptying ImGui's foreground draw list just before
     Render(); tapping again shows them. The button tints red while panic is
     on. Game tracking keeps running, so features resume instantly.
  5. Fix the menu disappearing after leaving and returning to the game.
     The eglSwapBuffers hook remembered the first EGL surface and skipped
     every other one; Android makes a new surface when the app returns, so
     the menu never drew again. Now, if the remembered surface hasn't been
     presented for over 1 s, the hook adopts the new one. When the GL context
     itself is new, the old GL object names are cleared before the OpenGL
     backend shuts down, so it no longer deletes the game's own textures or
     buffers that reuse those names in the new context.
  6. Panic also hides the menu itself: while panic is on the menu window is
     folded, drawn fully transparent and ignores touches, so only the faint
     panic button is left. Overlays the menu draws (Preview, Show, HUD)
     don't depend on whether the menu is open, so closing it with the toggle
     keeps them on screen; only panic hides them.
  7. Modern theme: dark translucent panel, violet accent, softer rounding
     and spacing (style written just before the menu's ScaleAllSizes), and
     the 19 on/off toggle buttons recoloured (white-tint off, violet on,
     soft violet outline instead of gold).

Usage: patch_menu.py <in.so> <out.so> [--package nulls.rel.free]
  --package  build the menu for another app package (default nullsroyale.rel.free);
             changes where it keeps settings and its crash log
Requires: pip install keystone-engine capstone
"""
import hashlib, sys
from keystone import Ks, KS_ARCH_ARM64, KS_MODE_LITTLE_ENDIAN
from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM

ORIG_SHA256 = "83809853d93505f6b59ced4c632b48f0c428ca36c2752665959caa03014f0097"  # informational

ks = Ks(KS_ARCH_ARM64, KS_MODE_LITTLE_ENDIAN)
cs = Cs(CS_ARCH_ARM64, CS_MODE_ARM)

def asm(src, addr):
    enc, _ = ks.asm(src, addr)
    return bytes(enc)

# .text is mapped at vaddr == file offset in this library.
SKIP_FROM   = 0x4790C   # start of "Freeze enemy" button block
SKIP_TO     = 0x4A860   # start of "Map" row (after "Elixir speed")
DETECT_HOOK = 0x468D4   # entry of the old P0/P1 heuristic (auto mode, unresolved)
# Camera-based Auto Me detection. OFF: on a device it made the game crash on
# entering a battle (it most likely picks the wrong side, e.g. from a stale
# loading-screen camera, and the menu then hooks the wrong player's data).
# Setting Me: P0 / P1 by hand is unaffected.
ENABLE_CAMERA_AUTO_ME = True
# v1 picked a side from the first camera sample of a battle, which can still be
# the loading screen's camera, and crashed on entering battles. Now: wait 2 s
# into the battle, use only camera samples captured during it, collect 60 new
# samples and decide only if >= 90 % agree (otherwise start over). Until then
# Auto stays unresolved, exactly like the original menu.
AUTO_STATE  = 0x121F20  # +0 battle id, +8 battle start ms, +0x10 pos/neg counts, +0x18 last camera ms
AUTO_DELAY_MS = 2000
AUTO_SAMPLES  = 60

# Root cause of Auto Me never resolving (in the original menu too): the elixir
# hook stores the component pointer exactly as the game passes it, including
# Android's heap pointer tag in the top byte, while the menu compares those
# slots with *untagged* component pointers. Strip the tag after calling the
# original function (the game still gets the tagged pointer).
ELIXIR_HOOK_TAG = 0x66CC4   # "adrp x8, #0x11b000" right after the original call

# Preview / deck viewer (HUD at 0x563A4..0x57DC0) colours -> menu theme
# On-screen crash report: on the first frame, read the menu's own crash log
# (written by its signal handler) and, if there is one, show it in a small
# panel at the top-left until "Hide" is tapped. Hide also empties the file so
# it only comes back after a new crash.
CRASH_STATE = 0x121F04  # 0 = not loaded, 1 = showing, 2 = nothing to show
CRASH_BUF   = 0x10BBFC  # the menu's own LAST CRASH buffer (0x383 bytes)
CRASH_PATH  = b"/data/data/nullsroyale.rel.free/hud/crash.txt\0"
F_FOPEN, F_FSEEK, F_FTELL, F_FREAD, F_FCLOSE = 0xF5CD0, 0xF5E40, 0xF5E50, 0xF5E60, 0xF5D10
F_TEXT      = 0xC77C4   # ImGui::Text(fmt, ...)
CRASH_FLAGS = 0xC1167   # NoTitleBar|NoResize|NoMove|NoCollapse|AlwaysAutoResize|NoSavedSettings|NoFocusOnAppearing|NoNav

# Performance: the library-base lookup (dl_iterate_phdr over every loaded
# library, /proc/self/maps as fallback) ran several times per frame and never
# cached. Cache the last (name pointer -> base) result; base 0 isn't cached.
F_LIBBASE   = 0x443F4
LIBBASE_CACHE = 0x121F30  # +0 name pointer, +8 base

HUD_RANGE = (0x563A4, 0x57DC0)
HUD_COLORS = {
    0xE81E100C: 0xED17110F,  # panel background
    0xF0465C18: 0xA6FF5C7C,  # "YOUR HAND" header (was green)  -> violet
    0xF0302468: 0xA6FF7C5C,  # "ENEMY HAND" header (was red)   -> indigo
    0x4696E6FF: 0x14FFFFFF,  # header highlight gradient (was yellow)
    0x0096E6FF: 0x00FFFFFF,
    0x4646C8FF: 0x00FF5C7C,  # outer glow (was gold)            -> removed
    0xEB54C4F0: 0x2EFFFFFF,  # border (was gold)                -> soft white
    0xEB340C28: 0xEB241A1A,  # card tile background
    0xD22D1419: 0xD2241A1A,
    0xC814050A: 0xC8130F0D,
    0xC81E0614: 0xC8171111,
    0xBE261612: 0xBE241A1A,
    # cleaner look
    0x4E6E6B28: 0x59000000,  # teal text shadow                -> soft black
    0xFFE63CD7: 0xE6FF5C7C,  # bright purple fill               -> violet
    0xDCEB96DC: 0x40FFFFFF,  # lavender outline                 -> subtle white
    0xFFEBC8BE: 0xFFF5F0F0,  # lavender text                    -> near white
    0xEB784628: 0x66784628,  # rarity frames: same hues, much softer
    0xEB146482: 0x66146482,
    0xEB145096: 0x66145096,
    0xEB8C235F: 0x668C235F,
    0xEB786E19: 0x66786E19,
    0xFFD634C4: 0xFFFF5C7C,  # purple badge                     -> violet
    0xFFFA78EC: 0xFFFF8FA6,  # pink badge                       -> light violet
}
CAVE        = 0x47910   # dead code after SKIP_FROM, reused for new detection
FMT_TAIL    = 0x45EE4   # stores w3 -> detected player (0x108f80), x4 = suffix
EMPTY_STR   = 0xF8F4    # ""

BEGIN_CALL  = 0x46B3C   # bl ImGui::Begin for the main menu window
CAVE_C      = 0x93000   # ImGui::ShowMetricsWindow + debug tools: compiled in, never called
CAVE_C_END  = 0x95000
BEGIN_WRAP  = CAVE_C    # menu Begin() wrapper
F_BEGIN     = 0x7C9F8   # ImGui::Begin(name, p_open, flags)
F_PUSHCOL   = 0x6F464   # ImGui::PushStyleColor(idx, ImU32)
F_POPCOL    = 0x6F57C   # ImGui::PopStyleColor(count)
F_GETIO     = 0x76590   # ImGui::GetIO()
F_SETWSIZE  = 0x869C8   # ImGui::SetWindowSize(const ImVec2&, cond)  (0x868D0 is SetWindowPos)
F_SETNXTPOS = 0x86C6C   # ImGui::SetNextWindowPos(const ImVec2&, cond, const ImVec2& pivot)
F_END       = 0x81B2C   # ImGui::End()
F_BUTTONEX  = 0xC84D0   # ImGui::ButtonEx(label, const ImVec2& size, flags)
F_PUSHVAR2  = 0x6FB10   # ImGui::PushStyleVar(idx, const ImVec2&)
F_POPVAR    = 0x6FBD8   # ImGui::PopStyleVar(count)
F_FGDL      = 0x76344   # ImGui::GetForegroundDrawList()
F_RENDER    = 0x82148   # ImGui::Render()
F_NOW       = 0xF5D20   # std::chrono::steady_clock::now() (ns)
F_GL3_SHUT  = 0xEC784   # ImGui_ImplOpenGL3_Shutdown()

RENDER_CALL = 0x41790   # bl ImGui::Render in the per-frame driver
SURF_HOOK   = 0x40BB8   # eglSwapBuffers hook: "ldr x8, [x22, #0x378]" (saved surface)
SHUT_CALL   = 0x40C84   # bl ImGui_ImplOpenGL3_Shutdown on GL context change
CAVE_A      = 0x47A68   # surface fix, GL fix, panic wipe
CAVE_B      = 0x94000   # panic button UI (inside cave C)
PANIC       = 0x121F01  # panic flag
LASTSWAP    = 0x121F08  # steady_clock ns of last swap on the remembered surface

PANIC_FLAGS = 0xC11EF   # NoTitleBar|NoResize|NoMove|NoScrollbar|NoCollapse|AlwaysAutoResize|NoBackground|NoSavedSettings|NoFocusOnAppearing|NoNav
COL_PANIC_ON = 0x4D5A5AE6  # reddish, alpha 0.30
ALPHA_PUSHED = 0x121F02 # menu Alpha=0 pushed this frame (popped after End)
MENU_OPEN   = 0x121F03  # menu shown (toggled by the Menu button; starts hidden)
COL_OPEN    = 0x66E6E6E6  # Menu button while the menu is open (alpha 0.40)
BTN_H       = 0x3FE66666  # button height = 1.8 * FontSize
MENU_W      = 0x40266666  # Menu button width = 2.6 * height
PANIC_DX    = 0x40366666  # panic button sits 2.85 * height left of the corner
PANIC_LEFT  = 0x40766666  # its left edge: 3.85 * height left of the corner
CTRL_RECT   = 0x121F10  # x0,y0,x1,y1 of the buttons, read by the touch hook
TOUCH_A     = 0x42730   # touch hook #1: "adrp x8, #0x109000" before the menu-rect test
TOUCH_A_HIT = 0x42990   # -> swallow the touch (game doesn't get it)
TOUCH_B     = 0x42B2C   # touch hook #2: "adrp x9, #0x109000" before the menu-rect test
TOUCH_B_HIT = 0x42C6C
END_CALL    = 0x4B264   # bl ImGui::End for the menu window
SCALE_CALL  = 0x40E1C   # bl ImGuiStyle::ScaleAllSizes after the menu's style setup
F_SCALE     = 0x6A6AC   # ImGuiStyle::ScaleAllSizes(this, float)
F_PUSHVAR1  = 0x6F8AC   # ImGui::PushStyleVar(idx, float)
F_SETNXTCOL = 0x86D54   # ImGui::SetNextWindowCollapsed(bool, cond)
MENU_NOINPUT = 0xC0200  # NoMouseInputs | NoNav

# Toggle-button palette (ImU32 0xAABBGGRR): old -> new
TOGGLE_COLORS = {
    0xEB5C382C: 0x14FFFFFF,  # off
    0xF584523E: 0x24FFFFFF,  # off hovered
    0xFFC87856: 0x38FFFFFF,  # off pressed
    0xFF6E9612: 0xD9FF5C7C,  # on   (violet #7C5CFF)
    0xFF84B41C: 0xE6FF748F,  # on hovered
    0xFF58780C: 0xFFF04666,  # on pressed
    0xE65AC8F0: 0x8CFDB5C4,  # outline of "on" buttons (was gold)
}

# Theme: ImGuiStyle float fields (offsets for Dear ImGui 1.91.9), pre-scale
STYLE_FLOATS = [
    (0x08, 12.0), (0x0C, 12.0),   # WindowPadding
    (0x10, 14.0),                 # WindowRounding
    (0x14, 1.0),                  # WindowBorderSize
    (0x30, 10.0), (0x34, 1.0),    # ChildRounding, ChildBorderSize
    (0x38, 10.0), (0x3C, 1.0),    # PopupRounding, PopupBorderSize
    (0x40, 10.0), (0x44, 6.0),    # FramePadding
    (0x48, 9.0), (0x4C, 0.0),     # FrameRounding, FrameBorderSize
    (0x50, 8.0), (0x54, 7.0),     # ItemSpacing
    (0x58, 6.0), (0x5C, 5.0),     # ItemInnerSpacing
    (0x78, 8.0), (0x7C, 8.0),     # ScrollbarSize, ScrollbarRounding
    (0x80, 10.0), (0x84, 8.0),    # GrabMinSize, GrabRounding
    (0xC8, 1.0),                  # SeparatorTextBorderSize
]
A = (0.486, 0.361, 1.0)  # accent #7C5CFF
STYLE_COLORS = [  # ImGuiCol_ 0..32, RGBA
    (0.94, 0.95, 0.98, 1.00),  # Text
    (0.52, 0.54, 0.62, 1.00),  # TextDisabled
    (0.06, 0.065, 0.09, 0.93), # WindowBg
    (1.0, 1.0, 1.0, 0.03),     # ChildBg
    (0.08, 0.085, 0.11, 0.97), # PopupBg
    (1.0, 1.0, 1.0, 0.08),     # Border
    (0.0, 0.0, 0.0, 0.0),      # BorderShadow
    (1.0, 1.0, 1.0, 0.06),     # FrameBg
    (1.0, 1.0, 1.0, 0.10),     # FrameBgHovered
    (*A, 0.35),                # FrameBgActive
    (0.06, 0.065, 0.09, 0.95), # TitleBg
    (0.09, 0.09, 0.13, 0.98),  # TitleBgActive
    (0.06, 0.065, 0.09, 0.60), # TitleBgCollapsed
    (0.08, 0.085, 0.11, 1.0),  # MenuBarBg
    (0.0, 0.0, 0.0, 0.0),      # ScrollbarBg
    (1.0, 1.0, 1.0, 0.12),     # ScrollbarGrab
    (1.0, 1.0, 1.0, 0.20),     # ScrollbarGrabHovered
    (*A, 0.80),                # ScrollbarGrabActive
    (0.66, 0.58, 1.0, 1.0),    # CheckMark
    (*A, 0.90),                # SliderGrab
    (0.66, 0.58, 1.0, 1.0),    # SliderGrabActive
    (1.0, 1.0, 1.0, 0.07),     # Button
    (1.0, 1.0, 1.0, 0.13),     # ButtonHovered
    (*A, 0.65),                # ButtonActive
    (*A, 0.22),                # Header
    (*A, 0.32),                # HeaderHovered
    (*A, 0.48),                # HeaderActive
    (1.0, 1.0, 1.0, 0.08),     # Separator
    (*A, 0.50),                # SeparatorHovered
    (*A, 0.90),                # SeparatorActive
    (1.0, 1.0, 1.0, 0.05),     # ResizeGrip
    (*A, 0.45),                # ResizeGripHovered
    (*A, 0.85),                # ResizeGripActive
]
COLLAPSED   = 0x121F00  # flag: menu was collapsed last frame (zero page past .bss)

# ImU32 colours are 0xAABBGGRR
COL_BG      = 0x4DE6E6E6  # grey-white, alpha 0.30 (70% transparent)
COL_TEXT    = 0x66F2F2F2  # faint text / arrow
COL_BORDER  = 0x26FFFFFF  # very faint outline
WIDTH_FRAC  = 0x3E6147AE  # 0.22f of the screen's short side

EXPECT = {
    BEGIN_CALL:  "bl #0x7c9f8",
    RENDER_CALL: "bl #0x82148",
    SURF_HOOK:   "ldr x8, [x22, #0x378]",
    SHUT_CALL:   "bl #0xec784",
    SKIP_FROM:   "adrp x24, #0x104000",
    DETECT_HOOK: "cmp w20, #2",
    CAVE:        "mov w9, #0x382c",
}

CAVE_SRC = f"""
    adrp x9, {AUTO_STATE & ~0xFFF:#x}
    add  x9, x9, #{AUTO_STATE & 0xFFF:#x}
    adrp x10, {0x10C000:#x}
    ldr  x11, [x10, #0x6d0]      // battle id
    adrp x13, {0x109000:#x}
    ldr  x13, [x13, #0x5a8]      // last battle elixir tick (ms)
    cbz  x13, fallback
    ldr  x12, [x9]
    cmp  x11, x12
    b.eq same
    str  x11, [x9]               // new battle: reset
    str  x13, [x9, #8]
    str  xzr, [x9, #0x10]
    str  xzr, [x9, #0x18]
    b    fallback
same:
    ldr  x12, [x9, #8]           // battle start
    ldr  x14, [x10, #0x230]      // camera capture time
    cbz  x14, fallback
    ldr  x15, [x9, #0x18]
    cmp  x14, x15
    b.eq fallback                // no new camera sample
    str  x14, [x9, #0x18]
    sub  x15, x14, x12
    cmp  x15, #{AUTO_DELAY_MS}
    b.lt fallback                // captured too early (loading screen)
    subs x15, x13, x14
    cneg x15, x15, mi
    cmp  x15, #{AUTO_DELAY_MS}
    b.ge fallback                // camera not live
    ldr  s0, [x10, #0x238]       // camera m0
    fcmp s0, #0.0
    b.eq fallback
    cset w17, gt
    ldp  w15, w16, [x9, #0x10]
    add  w15, w15, w17
    eor  w17, w17, #1
    add  w16, w16, w17
    stp  w15, w16, [x9, #0x10]
    add  w17, w15, w16
    cmp  w17, #{AUTO_SAMPLES}
    b.lt fallback
    mov  w12, #9
    mul  w12, w17, w12           // 90 % of samples, x10
    mov  w14, #10
    mul  w11, w15, w14
    cmp  w11, w12
    b.ge pick1
    mul  w11, w16, w14
    cmp  w11, w12
    b.ge pick0
    str  xzr, [x9, #0x10]        // no clear answer: sample again
    b    fallback
pick1:
    mov  w3, #1                  // m0 > 0 -> P1
    b    pick
pick0:
    mov  w3, #0                  // m0 < 0 -> P0
pick:
    adrp x4, {EMPTY_STR & ~0xFFF:#x}
    add  x4, x4, #{EMPTY_STR & 0xFFF:#x}
    b    {FMT_TAIL:#x}
fallback:
    cmp  w20, #2                 // original instruction
    b    {DETECT_HOOK + 4:#x}
"""

def movw(reg, v):
    return f"movz {reg}, #{v & 0xFFFF:#x}\n    movk {reg}, #{v >> 16:#x}, lsl #16"

WRAP_SRC = f"""
    stp  x29, x30, [sp, #-0x40]!
    mov  x29, sp
    stp  x19, x20, [sp, #0x10]
    stp  x21, x22, [sp, #0x20]
    mov  x19, x0
    mov  x20, x1
    mov  w21, w2
    adrp x22, {PANIC & ~0xFFF:#x}
    ldrb w8, [x22, #{PANIC & 0xFFF:#x}]
    ldrb w9, [x22, #{MENU_OPEN & 0xFFF:#x}]
    eor  w9, w9, #1
    orr  w8, w8, w9              // hidden = panic || !open
    strb w8, [x22, #{ALPHA_PUSHED & 0xFFF:#x}]
    cbz  w8, visible
    mov  w0, #1                  // hidden: fold it,
    mov  w1, #1                  // ImGuiCond_Always
    bl   {F_SETNXTCOL:#x}
    movi d0, #0                  // draw nothing,
    mov  w0, #0                  // ImGuiStyleVar_Alpha
    bl   {F_PUSHVAR1:#x}
    {movw("w8", MENU_NOINPUT)}
    orr  w21, w21, w8            // and let touches through
    b    go
visible:
    mov  w0, #0                  // shown: always expanded
    mov  w1, #1
    bl   {F_SETNXTCOL:#x}
    orr  w21, w21, #0x20         // ImGuiWindowFlags_NoCollapse
go:
    mov  x0, x19
    mov  x1, x20
    mov  w2, w21
    bl   {F_BEGIN:#x}
    mov  w19, w0
    bl   {CAVE_B:#x}             // Menu + panic buttons, bottom-right
    mov  w0, w19
    ldp  x21, x22, [sp, #0x20]
    ldp  x19, x20, [sp, #0x10]
    ldp  x29, x30, [sp], #0x40
    ret
"""

END_SRC = f"""
    stp  x29, x30, [sp, #-0x10]!
    mov  x29, sp
    bl   {F_END:#x}
    adrp x8, {ALPHA_PUSHED & ~0xFFF:#x}
    ldrb w9, [x8, #{ALPHA_PUSHED & 0xFFF:#x}]
    cbz  w9, end_out
    strb wzr, [x8, #{ALPHA_PUSHED & 0xFFF:#x}]
    mov  w0, #1
    bl   {F_POPVAR:#x}
end_out:
    ldp  x29, x30, [sp], #0x10
    ret
"""

STYLE_SRC = f"""
    stp  x29, x30, [sp, #-0x20]!
    mov  x29, sp
    str  d8, [sp, #0x10]
    fmov s8, s0                  // x0 = ImGuiStyle*, s0 = scale
    adrp x1, {{TBL_PAGE}}
    add  x1, x1, {{TBL_OFF}}
st_loop:
    ldp  w2, w3, [x1], #8
    cmn  w2, #1
    b.eq st_cols
    str  w3, [x0, x2]
    b    st_loop
st_cols:
    add  x2, x0, #0xfc           // Colors[0]
    mov  w3, #{len(STYLE_COLORS)}
st_col:
    ldr  q0, [x1], #16
    str  q0, [x2], #16
    subs w3, w3, #1
    b.ne st_col
    fmov s0, s8
    ldr  d8, [sp, #0x10]
    ldp  x29, x30, [sp], #0x20
    b    {F_SCALE:#x}
"""

LABEL = b"Menu###Elixir\0"

def H(a): return f"{a & ~0xFFF:#x}"
def L(a): return f"#{a & 0xFFF:#x}"

SURF_SRC = f"""
surf:                           // entered from the swap hook, x0 = current context
    mov  x21, x0
    ldr  x8, [x22, #0x378]      // remembered surface
    cbz  x8, go
    cmp  x19, x8
    b.eq same
    bl   {F_NOW:#x}
    adrp x9, {H(LASTSWAP)}
    ldr  x10, [x9, {L(LASTSWAP)}]
    sub  x10, x0, x10
    movz x11, #0xca00
    movk x11, #0x3b9a, lsl #16  // 1 s
    cmp  x10, x11
    b.lt pass
    str  x19, [x22, #0x378]     // old surface is gone: adopt the new one
    str  x0, [x9, {L(LASTSWAP)}]
    b    go
same:
    bl   {F_NOW:#x}
    adrp x9, {H(LASTSWAP)}
    str  x0, [x9, {L(LASTSWAP)}]
go:
    mov  x0, x21
    b    {0x40C0C:#x}
pass:
    b    {0x40BC8:#x}
"""

GLFIX_SRC = f"""                          // new GL context: forget old GL names, then shut down
    stp  x29, x30, [sp, #-0x10]!
    mov  x29, sp
    bl   {F_GETIO:#x}
    ldr  x8, [x0, #0xa0]        // OpenGL3 backend data
    cbz  x8, gl_out
    str  wzr, [x8, #0x2c]       // FontTexture
    str  wzr, [x8, #0x30]       // ShaderHandle
    str  xzr, [x8, #0x48]       // VboHandle, ElementsHandle
gl_out:
    ldp  x29, x30, [sp], #0x10
    b    {F_GL3_SHUT:#x}
"""

WIPE_SRC = f"""                           // before Render(): panic -> empty foreground list
    stp  x29, x30, [sp, #-0x10]!
    mov  x29, sp
    adrp x8, {H(PANIC)}
    ldrb w9, [x8, {L(PANIC)}]
    cbz  w9, wp_out
    adrp x8, {0x11B000:#x}
    ldr  x8, [x8, #0xc88]       // GImGui
    cbz  x8, wp_out
    ldr  w9, [x8, #0x1ee0]      // Viewports.Size
    cmp  w9, #1
    b.lt wp_out
    ldr  x9, [x8, #0x1ee8]
    ldr  x9, [x9]               // Viewports[0]
    ldr  x10, [x9, #0x48]       // BgFgDrawLists[1]
    cbz  x10, wp_out
    mov  w10, #-1
    str  w10, [x9, #0x3c]       // BgFgDrawListsLastFrame[1] = -1
    bl   {F_FGDL:#x}            // -> list is reset to empty
wp_out:
    ldp  x29, x30, [sp], #0x10
    b    {F_RENDER:#x}
"""

CAVE_B_SRC = f"""
    stp  x29, x30, [sp, #-0x80]!
    mov  x29, sp
    stp  x19, x20, [sp, #0x10]
    stp  x21, x22, [sp, #0x20]
    stp  d8, d9, [sp, #0x30]
    stp  d10, d11, [sp, #0x40]
    fmov s0, #1.0
    mov  w0, #0                  // Alpha = 1 (menu may be pushing 0)
    bl   {F_PUSHVAR1:#x}
    str  xzr, [sp, #0x68]
    mov  w0, #2                  // WindowPadding = 0,0
    add  x1, sp, #0x68
    bl   {F_PUSHVAR2:#x}
    adrp x8, {0x11B000:#x}
    ldr  x8, [x8, #0xc88]        // GImGui
    ldr  s8, [x8, #0x10c0]       // FontSize
    {movw("w9", BTN_H)}
    fmov s1, w9
    fmul s8, s8, s1              // h
    ldp  s9, s10, [x8, #0x10]    // io.DisplaySize
    fmov s0, #0.5
    fmul s11, s8, s0             // margin
    fsub s9, s9, s11
    fsub s10, s10, s11           // bottom-right anchor
    fmov s0, #1.0
    stp  s0, s0, [sp, #0x58]     // pivot (1,1)
    adrp x22, {PANIC & ~0xFFF:#x}
    ldrb w20, [x22, #{PANIC & 0xFFF:#x}]
    fmov s0, #0.25
    fmul s4, s8, s0              // slack
    {movw("w9", PANIC_LEFT)}
    fmov s0, w9
    fmul s0, s8, s0
    fsub s0, s9, s0
    fsub s0, s0, s4              // x0
    fsub s1, s10, s8
    fsub s1, s1, s4              // y0
    fadd s3, s10, s4             // y1
    fadd s2, s9, s4              // x1
    cbz  w20, r_ok
    {movw("w9", PANIC_DX)}
    fmov s5, w9
    fmul s5, s8, s5
    fsub s2, s9, s5
    fadd s2, s2, s4              // panic: only the panic button
r_ok:
    adrp x9, {CTRL_RECT & ~0xFFF:#x}
    add  x9, x9, #{CTRL_RECT & 0xFFF:#x}
    stp  s0, s1, [x9]
    stp  s2, s3, [x9, #8]
    cbnz w20, panic_btn          // panic: no Menu button

    stp  s9, s10, [sp, #0x50]
    add  x0, sp, #0x50
    mov  w1, #1
    add  x2, sp, #0x58
    bl   {F_SETNXTPOS:#x}
    adrp x0, {{S0_PAGE}}
    add  x0, x0, {{S0_OFF}}
    mov  x1, xzr
    {movw("w2", PANIC_FLAGS)}
    bl   {F_BEGIN:#x}
    cbz  w0, mt_end
    ldrb w9, [x22, #{MENU_OPEN & 0xFFF:#x}]
    {movw("w19", COL_BG)}
    cbz  w9, mt_col
    {movw("w19", COL_OPEN)}
mt_col:
    mov  w0, #21
    mov  w1, w19
    bl   {F_PUSHCOL:#x}
    mov  w0, #22
    mov  w1, w19
    bl   {F_PUSHCOL:#x}
    mov  w0, #23
    mov  w1, w19
    bl   {F_PUSHCOL:#x}
    mov  w0, #0
    {movw("w1", COL_TEXT)}
    bl   {F_PUSHCOL:#x}
    {movw("w9", MENU_W)}
    fmov s0, w9
    fmul s0, s8, s0
    stp  s0, s8, [sp, #0x60]
    adrp x0, {{S1_PAGE}}
    add  x0, x0, {{S1_OFF}}
    add  x1, sp, #0x60
    mov  w2, #0
    bl   {F_BUTTONEX:#x}
    mov  w21, w0
    mov  w0, #4
    bl   {F_POPCOL:#x}
    tbz  w21, #0, mt_end
    ldrb w9, [x22, #{MENU_OPEN & 0xFFF:#x}]
    eor  w9, w9, #1
    strb w9, [x22, #{MENU_OPEN & 0xFFF:#x}]
mt_end:
    bl   {F_END:#x}

panic_btn:
    {movw("w9", PANIC_DX)}
    fmov s0, w9
    fmul s0, s8, s0
    fsub s0, s9, s0              // left of the Menu button
    stp  s0, s10, [sp, #0x50]
    add  x0, sp, #0x50
    mov  w1, #1
    add  x2, sp, #0x58
    bl   {F_SETNXTPOS:#x}
    adrp x0, {{S2_PAGE}}
    add  x0, x0, {{S2_OFF}}
    mov  x1, xzr
    {movw("w2", PANIC_FLAGS)}
    bl   {F_BEGIN:#x}
    cbz  w0, pb_end
    {movw("w19", COL_BG)}
    cbz  w20, pb_col
    {movw("w19", COL_PANIC_ON)}
pb_col:
    mov  w0, #21
    mov  w1, w19
    bl   {F_PUSHCOL:#x}
    mov  w0, #22
    mov  w1, w19
    bl   {F_PUSHCOL:#x}
    mov  w0, #23
    mov  w1, w19
    bl   {F_PUSHCOL:#x}
    mov  w0, #0
    {movw("w1", COL_TEXT)}
    bl   {F_PUSHCOL:#x}
    stp  s8, s8, [sp, #0x60]
    adrp x0, {{S3_PAGE}}
    add  x0, x0, {{S3_OFF}}
    add  x1, sp, #0x60
    mov  w2, #0
    bl   {F_BUTTONEX:#x}
    mov  w21, w0
    mov  w0, #4
    bl   {F_POPCOL:#x}
    tbz  w21, #0, pb_end
    ldrb w9, [x22, #{PANIC & 0xFFF:#x}]
    eor  w9, w9, #1
    strb w9, [x22, #{PANIC & 0xFFF:#x}]
pb_end:
    bl   {F_END:#x}
    bl   {{CRASH_UI}}               // crash report panel (if any)
    mov  w0, #2                  // WindowPadding, Alpha
    bl   {F_POPVAR:#x}
    ldp  d10, d11, [sp, #0x40]
    ldp  d8, d9, [sp, #0x30]
    ldp  x21, x22, [sp, #0x20]
    ldp  x19, x20, [sp, #0x10]
    ldp  x29, x30, [sp], #0x80
    ret
"""
def touch_src(reg, hit, back):
    # x = s9, y = s8; only {reg} and s0 are touched
    r = CTRL_RECT
    chk = []
    for off, cond in ((0, "b.lt"), (8, "b.hi")):
        chk.append(f"ldr s0, [{reg}, #{off:#x}]\n    fcmp s9, s0\n    {cond} miss")
    for off, cond in ((4, "b.lt"), (12, "b.hi")):
        chk.append(f"ldr s0, [{reg}, #{off:#x}]\n    fcmp s8, s0\n    {cond} miss")
    body = "\n    ".join(chk)
    return f"""
    adrp {reg}, {r & ~0xFFF:#x}
    add  {reg}, {reg}, #{r & 0xFFF:#x}
    {body}
    b    {hit:#x}
miss:
    adrp {reg}, {0x109000:#x}
    b    {back:#x}
"""

CRASH_STRS = [CRASH_PATH, b"rb\0", b"wb\0", b"##lastcrash\0",
              b"Last crash - screenshot this and send it:\0", b"%s\0", b"Hide##crash\0"]

CRASH_SRC = f"""
    stp  x29, x30, [sp, #-0x50]!
    mov  x29, sp
    stp  x19, x20, [sp, #0x10]
    str  d8, [sp, #0x20]
    adrp x19, {CRASH_STATE & ~0xFFF:#x}
    ldrb w8, [x19, #{CRASH_STATE & 0xFFF:#x}]
    cmp  w8, #2
    b.eq cr_out
    cbnz w8, cr_show
    adrp x0, {{C0_PAGE}}
    add  x0, x0, {{C0_OFF}}
    adrp x1, {{C1_PAGE}}
    add  x1, x1, {{C1_OFF}}
    bl   {F_FOPEN:#x}
    cbz  x0, cr_none
    mov  x20, x0
    mov  x1, xzr
    mov  w2, #2                  // SEEK_END
    bl   {F_FSEEK:#x}
    mov  x0, x20
    bl   {F_FTELL:#x}
    subs x1, x0, #0x352
    csel x1, x1, xzr, gt         // last 0x352 bytes
    mov  x0, x20
    mov  w2, #0
    bl   {F_FSEEK:#x}
    adrp x0, {CRASH_BUF & ~0xFFF:#x}
    add  x0, x0, #{CRASH_BUF & 0xFFF:#x}
    mov  x1, #1
    mov  x2, #0x382
    mov  x3, x20
    bl   {F_FREAD:#x}
    adrp x8, {CRASH_BUF & ~0xFFF:#x}
    add  x8, x8, #{CRASH_BUF & 0xFFF:#x}
    strb wzr, [x8, x0]
    mov  x0, x20
    bl   {F_FCLOSE:#x}
    adrp x8, {CRASH_BUF & ~0xFFF:#x}
    ldrb w9, [x8, #{CRASH_BUF & 0xFFF:#x}]
    cbz  w9, cr_none
    mov  w9, #1
    strb w9, [x19, #{CRASH_STATE & 0xFFF:#x}]
    b    cr_show
cr_none:
    mov  w9, #2
    strb w9, [x19, #{CRASH_STATE & 0xFFF:#x}]
    b    cr_out
cr_show:
    adrp x8, {0x11B000:#x}
    ldr  x8, [x8, #0xc88]
    ldr  s8, [x8, #0x10c0]       // FontSize
    fmov s0, #0.5
    fmul s8, s8, s0
    stp  s8, s8, [sp, #0x30]     // pos
    str  xzr, [sp, #0x38]        // pivot
    add  x0, sp, #0x30
    mov  w1, #1
    add  x2, sp, #0x38
    bl   {F_SETNXTPOS:#x}
    stp  s8, s8, [sp, #0x40]
    mov  w0, #2                  // WindowPadding
    add  x1, sp, #0x40
    bl   {F_PUSHVAR2:#x}
    adrp x0, {{C3_PAGE}}
    add  x0, x0, {{C3_OFF}}
    mov  x1, xzr
    {movw("w2", CRASH_FLAGS)}
    bl   {F_BEGIN:#x}
    cbz  w0, cr_end
    adrp x0, {{C4_PAGE}}
    add  x0, x0, {{C4_OFF}}
    bl   {F_TEXT:#x}
    adrp x0, {{C5_PAGE}}
    add  x0, x0, {{C5_OFF}}
    adrp x1, {CRASH_BUF & ~0xFFF:#x}
    add  x1, x1, #{CRASH_BUF & 0xFFF:#x}
    bl   {F_TEXT:#x}
    str  xzr, [sp, #0x48]        // auto size
    adrp x0, {{C6_PAGE}}
    add  x0, x0, {{C6_OFF}}
    add  x1, sp, #0x48
    mov  w2, #0
    bl   {F_BUTTONEX:#x}
    tbz  w0, #0, cr_end
    mov  w9, #2                  // hide, and empty the log
    strb w9, [x19, #{CRASH_STATE & 0xFFF:#x}]
    adrp x0, {{C0_PAGE}}
    add  x0, x0, {{C0_OFF}}
    adrp x1, {{C2_PAGE}}
    add  x1, x1, {{C2_OFF}}
    bl   {F_FOPEN:#x}
    cbz  x0, cr_end
    bl   {F_FCLOSE:#x}
cr_end:
    bl   {F_END:#x}
    mov  w0, #1
    bl   {F_POPVAR:#x}
cr_out:
    ldr  d8, [sp, #0x20]
    ldp  x19, x20, [sp, #0x10]
    ldp  x29, x30, [sp], #0x50
    ret
"""

CTRL_STRS = [b"##menutoggle\0", b"Menu##menutgl\0", b"##panic\0", b"P##panicbtn\0"]


def dis1(buf, addr):
    i = next(cs.disasm(buf[addr:addr+4], addr))
    return f"{i.mnemonic} {i.op_str}"

# The menu keeps its settings and crash log in /data/data/<package>/hud. The
# folder name is stored XOR-scrambled (key (i*31 + 0x7d) & 0xff, 0x23 bytes)
# at 0x21654. Re-scramble it to build the menu for another package.
HUD_DIR_ADDR = 0x21654
HUD_DIR_LEN  = 0x23
DEFAULT_PACKAGE = "nullsroyale.rel.free"

def set_package(buf, package):
    old = bytes(buf[HUD_DIR_ADDR + i] ^ ((i * 31 + 0x7D) & 0xFF) for i in range(HUD_DIR_LEN))
    assert old == b"/data/data/nullsroyale.rel.free/hud", old
    new = f"/data/data/{package}/hud".encode()
    assert len(new) <= HUD_DIR_LEN, f"package name too long: {package}"
    new = new.ljust(HUD_DIR_LEN, b"\0")
    for i, ch in enumerate(new):
        buf[HUD_DIR_ADDR + i] = ch ^ ((i * 31 + 0x7D) & 0xFF)

def main(src, dst, package=DEFAULT_PACKAGE):
    global CRASH_STRS
    CRASH_STRS = [f"/data/data/{package}/hud/crash.txt".encode() + b"\0"] + CRASH_STRS[1:]
    buf = bytearray(open(src, "rb").read())
    for a, want in EXPECT.items():
        got = dis1(buf, a)
        if got != want:
            sys.exit(f"unexpected code at {a:#x}: {got!r} (want {want!r}) - wrong/already patched file?")
    patches = [
        (SKIP_FROM,   asm(f"b {SKIP_TO:#x}", SKIP_FROM)),
    ] + ([
        (DETECT_HOOK, asm(f"b {CAVE:#x}", DETECT_HOOK)),
        (CAVE,        asm(CAVE_SRC, CAVE)),
    ] if ENABLE_CAMERA_AUTO_ME else []) + [
        (BEGIN_CALL,  asm(f"bl {BEGIN_WRAP:#x}", BEGIN_CALL)),
    ]
    import struct
    def fill(src, **kw):
        for k, v in kw.items():
            src = src.replace("{%s_PAGE}" % k, H(v)).replace("{%s_OFF}" % k, L(v))
        return src
    wrap = asm(WRAP_SRC, BEGIN_WRAP)
    patches.append((BEGIN_WRAP, wrap))
    label = BEGIN_WRAP + len(wrap)
    LABEL = b""
    c = (label + len(LABEL) + 15) & ~15
    endw = asm(END_SRC, c)
    patches.append((c, endw))
    patches.append((END_CALL, asm(f"bl {c:#x}", END_CALL)))
    c = (c + len(endw) + 15) & ~15
    n = len(asm(fill(STYLE_SRC, TBL=c), c))
    tbl = (c + n + 15) & ~15
    style = asm(fill(STYLE_SRC, TBL=tbl), c)
    patches.append((c, style))
    patches.append((SCALE_CALL, asm(f"bl {c:#x}", SCALE_CALL)))
    data = b"".join(struct.pack("<If", o, v) for o, v in STYLE_FLOATS) + struct.pack("<II", 0xFFFFFFFF, 0)
    data += b"".join(struct.pack("<4f", *col) for col in STYLE_COLORS)
    buf[tbl:tbl+len(data)] = data
    assert tbl + len(data) <= CAVE_B, hex(tbl + len(data))

    def recolour(lo_addr, hi_addr, table):
        ins = list(cs.disasm(bytes(buf[lo_addr:hi_addr]), lo_addr))
        done = {k: 0 for k in table}
        for i, x in enumerate(ins):
            if x.mnemonic != "mov" or not x.op_str.startswith("w"):
                continue
            if 0x4790C <= x.address < 0x47B4C or 0x4A6F8 <= x.address < 0x4A860:
                continue  # dead code reused for patches
            reg, _, imm = x.op_str.partition(", #")
            try:
                lo = int(imm, 0)
            except ValueError:
                continue
            if lo > 0xFFFF:
                continue
            for y in ins[i+1:i+24]:
                if y.mnemonic == "movk" and y.op_str.startswith(reg + ",") and y.op_str.endswith("lsl #16"):
                    hi = int(y.op_str.split("#")[1].split(",")[0], 0)
                    old = (hi << 16) | lo
                    if old in table:
                        new = table[old]
                        patches.append((x.address, asm(f"movz {reg}, #{new & 0xFFFF:#x}", x.address)))
                        patches.append((y.address, asm(f"movk {reg}, #{new >> 16:#x}, lsl #16", y.address)))
                        done[old] += 1
                    break
                if y.op_str.startswith(reg + ",") or y.op_str.startswith(reg + " "):
                    break
        return done

    recol = recolour(0x3E400, 0x66000, TOGGLE_COLORS)
    print("recoloured toggles:", {hex(k): v for k, v in recol.items()})
    assert all(v >= 17 for v in recol.values()), recol  # 17 live toggles
    hud = recolour(*HUD_RANGE, HUD_COLORS)
    print("recoloured HUD:", {hex(k): v for k, v in hud.items()})
    assert all(v >= 1 for v in hud.values()), hud

    a = CAVE_A
    chunks = {}
    for name, src in (("surf", SURF_SRC), ("glfix", GLFIX_SRC), ("wipe", WIPE_SRC)):
        code = asm(src, a)
        chunks[name] = a
        patches.append((a, code))
        a += len(code)
    assert a <= 0x47B4C, hex(a)
    patches.append((SURF_HOOK,   asm(f"b {chunks['surf']:#x}", SURF_HOOK)))
    patches.append((SHUT_CALL,   asm(f"bl {chunks['glfix']:#x}", SHUT_CALL)))
    patches.append((RENDER_CALL, asm(f"bl {chunks['wipe']:#x}", RENDER_CALL)))

    # crash panel goes right after the elixir-hook fix (placed later); reserve its address first
    CRASH_UI = 0x94800
    def cave_b_src(addrs):
        return fill(CAVE_B_SRC, **{f"S{i}": v for i, v in enumerate(addrs)}).replace("{CRASH_UI}", f"{CRASH_UI:#x}")
    n = len(asm(cave_b_src([CAVE_B] * len(CTRL_STRS)), CAVE_B))
    addrs, p = [], CAVE_B + n
    for t in CTRL_STRS:
        addrs.append(p); p += len(t)
    cave_b = asm(cave_b_src(addrs), CAVE_B)
    assert len(cave_b) == n and p <= CAVE_C_END
    patches.append((CAVE_B, cave_b))
    for a_, t in zip(addrs, CTRL_STRS):
        buf[a_:a_+len(t)] = t
    # touches on the buttons go to the menu only, not the game
    p = (p + 15) & ~15
    for site, reg, hit in ((TOUCH_A, "x8", TOUCH_A_HIT), (TOUCH_B, "x9", TOUCH_B_HIT)):
        assert dis1(buf, site) == f"adrp {reg}, #0x109000", dis1(buf, site)
        code = asm(touch_src(reg, hit, site + 4), p)
        patches.append((p, code))
        patches.append((site, asm(f"b {p:#x}", site)))
        p += len(code)
    assert dis1(buf, ELIXIR_HOOK_TAG) == "adrp x8, #0x11b000", dis1(buf, ELIXIR_HOOK_TAG)
    code = asm(f"""
    and  x21, x21, #0xffffffffffffff
    adrp x8, {0x11B000:#x}
    b    {ELIXIR_HOOK_TAG + 4:#x}
""", p)
    patches.append((p, code))
    patches.append((ELIXIR_HOOK_TAG, asm(f"b {p:#x}", ELIXIR_HOOK_TAG)))
    p += len(code)
    assert p <= CRASH_UI, hex(p)

    def crash_src(addrs):
        return fill(CRASH_SRC, **{f"C{i}": v for i, v in enumerate(addrs)})
    n = len(asm(crash_src([CRASH_UI] * len(CRASH_STRS)), CRASH_UI))
    addrs, q = [], CRASH_UI + n
    for t in CRASH_STRS:
        addrs.append(q); q += len(t)
    code = asm(crash_src(addrs), CRASH_UI)
    assert len(code) == n and q <= CAVE_C_END
    patches.append((CRASH_UI, code))
    for a_, t in zip(addrs, CRASH_STRS):
        buf[a_:a_+len(t)] = t

    # cached library-base lookup
    q = (q + 15) & ~15
    assert dis1(buf, F_LIBBASE) == "stp x29, x30, [sp, #-0x30]!", dis1(buf, F_LIBBASE)
    tramp = q
    code_t = asm(f"stp x29, x30, [sp, #-0x30]!\n b {F_LIBBASE + 4:#x}", tramp)
    patches.append((tramp, code_t))
    q += len(code_t)
    cache = q
    code_c = asm(f"""
    adrp x9, {LIBBASE_CACHE & ~0xFFF:#x}
    add  x9, x9, #{LIBBASE_CACHE & 0xFFF:#x}
    ldp  x10, x11, [x9]
    cmp  x10, x0
    b.ne lb_miss
    cbz  x11, lb_miss
    mov  x0, x11
    ret
lb_miss:
    stp  x29, x30, [sp, #-0x20]!
    mov  x29, sp
    str  x19, [sp, #0x10]
    mov  x19, x0
    bl   {tramp:#x}
    cbz  x0, lb_out
    adrp x9, {LIBBASE_CACHE & ~0xFFF:#x}
    add  x9, x9, #{LIBBASE_CACHE & 0xFFF:#x}
    str  xzr, [x9, #8]
    str  x19, [x9]
    str  x0, [x9, #8]
lb_out:
    ldr  x19, [sp, #0x10]
    ldp  x29, x30, [sp], #0x20
    ret
""", cache)
    patches.append((cache, code_c))
    patches.append((F_LIBBASE, asm(f"b {cache:#x}", F_LIBBASE)))
    q += len(code_c)
    assert q <= CAVE_C_END
    for a, code in patches:
        buf[a:a+len(code)] = code
        for i in cs.disasm(code, a):
            print(f"  {i.address:x}: {i.mnemonic} {i.op_str}")
        print()
    if package != DEFAULT_PACKAGE:
        set_package(buf, package)
    open(dst, "wb").write(buf)
    print("sha256", hashlib.sha256(buf).hexdigest(), dst)

if __name__ == "__main__":
    args = sys.argv[1:]
    package = DEFAULT_PACKAGE
    if "--package" in args:
        i = args.index("--package")
        package = args[i + 1]
        del args[i:i + 2]
    if len(args) != 2:
        sys.exit(__doc__)
    main(args[0], args[1], package)
