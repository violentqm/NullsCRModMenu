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

Usage: patch_menu.py <in.so> <out.so>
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
    adrp x9, {0x10C000:#x}
    ldr  x10, [x9, #0x230]      // camera capture time (ms)
    cbz  x10, fallback
    adrp x11, {0x109000:#x}
    ldr  x11, [x11, #0x5a8]     // last battle elixir tick (ms)
    cbz  x11, fallback
    subs x11, x11, x10
    cneg x11, x11, mi
    cmp  x11, #0x7d0            // both within 2 s -> camera belongs to this battle
    b.ge fallback
    ldr  s0, [x9, #0x238]       // camera m0 (x scale)
    fcmp s0, #0.0
    b.eq fallback
    cset w3, gt                 // m0 > 0 -> P1, m0 < 0 -> P0
    adrp x4, {EMPTY_STR & ~0xFFF:#x}
    add  x4, x4, #{EMPTY_STR & 0xFFF:#x}
    b    {FMT_TAIL:#x}
fallback:
    cmp  w20, #2                // original instruction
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
    adrp x22, {COLLAPSED & ~0xFFF:#x}
    ldrb w8, [x22, #{PANIC & 0xFFF:#x}]
    strb w8, [x22, #{ALPHA_PUSHED & 0xFFF:#x}]
    cbz  w8, nopanic
    mov  w0, #1                  // panic: fold the menu,
    mov  w1, #1                  // ImGuiCond_Always
    bl   {F_SETNXTCOL:#x}
    movi d0, #0                  // draw it fully transparent
    mov  w0, #0                  // ImGuiStyleVar_Alpha
    bl   {F_PUSHVAR1:#x}
    {movw("w8", MENU_NOINPUT)}
    orr  w21, w21, w8            // and let touches pass through
nopanic:
    ldrb w8, [x22, #{COLLAPSED & 0xFFF:#x}]
    cbz  w8, plain
    mov  w0, #12                 // ImGuiCol_TitleBgCollapsed
    {movw("w1", COL_BG)}
    bl   {F_PUSHCOL:#x}
    mov  w0, #11                 // ImGuiCol_TitleBgActive
    {movw("w1", COL_BG)}
    bl   {F_PUSHCOL:#x}
    mov  w0, #0                  // ImGuiCol_Text
    {movw("w1", COL_TEXT)}
    bl   {F_PUSHCOL:#x}
    mov  w0, #5                  // ImGuiCol_Border
    {movw("w1", COL_BORDER)}
    bl   {F_PUSHCOL:#x}
    adrp x0, {{LABEL_PAGE}}
    add  x0, x0, {{LABEL_OFF}}
    mov  x1, x20
    mov  w2, w21
    bl   {F_BEGIN:#x}
    mov  w19, w0
    mov  w0, #4
    bl   {F_POPCOL:#x}
    b    after
plain:
    mov  x0, x19
    mov  x1, x20
    mov  w2, w21
    bl   {F_BEGIN:#x}
    mov  w19, w0
after:
    bl   {CAVE_B:#x}             // panic button next to the toggle
    eor  w8, w19, #1
    and  w8, w8, #1
    strb w8, [x22, #{COLLAPSED & 0xFFF:#x}]
    tbnz w19, #0, done           // open -> leave size to auto-resize
    bl   {F_GETIO:#x}
    ldp  s0, s1, [x0, #8]        // DisplaySize
    fminnm s0, s0, s1
    {movw("w8", WIDTH_FRAC)}
    fmov s1, w8
    fmul s0, s0, s1
    str  s0, [sp, #0x30]
    str  wzr, [sp, #0x34]
    add  x0, sp, #0x30
    mov  w1, #0
    bl   {F_SETWSIZE:#x}
done:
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
    stp  x29, x30, [sp, #-0x60]!
    mov  x29, sp
    stp  x19, x20, [sp, #0x10]
    stp  d8, d9, [sp, #0x20]
    stp  d10, d11, [sp, #0x30]
    fmov s0, #1.0
    mov  w0, #0                 // ImGuiStyleVar_Alpha = 1 for the button
    bl   {F_PUSHVAR1:#x}
    adrp x8, {0x11B000:#x}
    ldr  x8, [x8, #0xc88]       // GImGui
    ldr  x19, [x8, #0x13a8]     // CurrentWindow (the menu)
    ldr  s8, [x8, #0x10c0]      // FontSize
    {movw("w9", 0x3FCCCCCD)}
    fmov s1, w9
    fmul s8, s8, s1             // h = 1.6 * FontSize
    ldp  s9, s10, [x19, #0x28]  // menu Pos
    ldr  s11, [x19, #0x30]      // menu Size.x
    ldr  s3, [x8, #0x10]        // io.DisplaySize.x
    fmov s0, #0.25
    fmul s0, s8, s0             // gap
    fadd s1, s9, s11
    fadd s1, s1, s0             // right of the toggle
    fadd s4, s1, s8
    fcmp s4, s3
    b.le pos_ok
    fsub s1, s9, s8
    fsub s1, s1, s0             // no room: left of it
    movi d4, #0
    fmaxnm s1, s1, s4
pos_ok:
    stp  s1, s10, [sp, #0x40]
    str  xzr, [sp, #0x48]       // pivot / zero padding
    add  x0, sp, #0x40
    mov  w1, #1                 // ImGuiCond_Always
    add  x2, sp, #0x48
    bl   {F_SETNXTPOS:#x}
    mov  w0, #2                 // ImGuiStyleVar_WindowPadding
    add  x1, sp, #0x48
    bl   {F_PUSHVAR2:#x}
    adrp x0, {{PNAME_PAGE}}
    add  x0, x0, {{PNAME_OFF}}
    mov  x1, xzr
    {movw("w2", PANIC_FLAGS)}
    bl   {F_BEGIN:#x}
    cbz  w0, pb_end
    adrp x9, {H(PANIC)}
    ldrb w9, [x9, {L(PANIC)}]
    {movw("w19", COL_BG)}
    cbz  w9, col_ok
    {movw("w19", COL_PANIC_ON)}
col_ok:
    mov  w0, #21                // Button
    mov  w1, w19
    bl   {F_PUSHCOL:#x}
    mov  w0, #22                // ButtonHovered
    mov  w1, w19
    bl   {F_PUSHCOL:#x}
    mov  w0, #23                // ButtonActive
    mov  w1, w19
    bl   {F_PUSHCOL:#x}
    mov  w0, #0                 // Text
    {movw("w1", COL_TEXT)}
    bl   {F_PUSHCOL:#x}
    stp  s8, s8, [sp, #0x50]
    adrp x0, {{PLABEL_PAGE}}
    add  x0, x0, {{PLABEL_OFF}}
    add  x1, sp, #0x50
    mov  w2, #0
    bl   {F_BUTTONEX:#x}
    mov  w20, w0
    mov  w0, #4
    bl   {F_POPCOL:#x}
    tbz  w20, #0, pb_end
    adrp x9, {H(PANIC)}
    ldrb w10, [x9, {L(PANIC)}]
    eor  w10, w10, #1
    strb w10, [x9, {L(PANIC)}]
pb_end:
    bl   {F_END:#x}
    mov  w0, #2                 // WindowPadding, Alpha
    bl   {F_POPVAR:#x}
    ldp  d10, d11, [sp, #0x30]
    ldp  d8, d9, [sp, #0x20]
    ldp  x19, x20, [sp, #0x10]
    ldp  x29, x30, [sp], #0x60
    ret
"""
PNAME  = b"##panic\0"
PLABEL = b"P##panicbtn\0"

def dis1(buf, addr):
    i = next(cs.disasm(buf[addr:addr+4], addr))
    return f"{i.mnemonic} {i.op_str}"

def main(src, dst):
    buf = bytearray(open(src, "rb").read())
    for a, want in EXPECT.items():
        got = dis1(buf, a)
        if got != want:
            sys.exit(f"unexpected code at {a:#x}: {got!r} (want {want!r}) - wrong/already patched file?")
    patches = [
        (SKIP_FROM,   asm(f"b {SKIP_TO:#x}", SKIP_FROM)),
        (DETECT_HOOK, asm(f"b {CAVE:#x}", DETECT_HOOK)),
        (CAVE,        asm(CAVE_SRC, CAVE)),
        (BEGIN_CALL,  asm(f"bl {BEGIN_WRAP:#x}", BEGIN_CALL)),
    ]
    import struct
    def fill(src, **kw):
        for k, v in kw.items():
            src = src.replace("{%s_PAGE}" % k, H(v)).replace("{%s_OFF}" % k, L(v))
        return src
    n = len(asm(fill(WRAP_SRC, LABEL=BEGIN_WRAP), BEGIN_WRAP))
    label = BEGIN_WRAP + n
    wrap = asm(fill(WRAP_SRC, LABEL=label), BEGIN_WRAP)
    assert len(wrap) == n
    patches.append((BEGIN_WRAP, wrap))
    buf[label:label+len(LABEL)] = LABEL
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

    # recolour the menu's on/off toggle buttons (movz/movk immediate pairs)
    ins = list(cs.disasm(bytes(buf[0x3E400:0x66000]), 0x3E400))  # mod code
    recol = {k: 0 for k in TOGGLE_COLORS}
    for i, x in enumerate(ins):
        if x.mnemonic != "mov" or not x.op_str.startswith("w"):
            continue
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
                if old in TOGGLE_COLORS:
                    new = TOGGLE_COLORS[old]
                    patches.append((x.address, asm(f"movz {reg}, #{new & 0xFFFF:#x}", x.address)))
                    patches.append((y.address, asm(f"movk {reg}, #{new >> 16:#x}, lsl #16", y.address)))
                    recol[old] += 1
                break
            if y.op_str.startswith(reg + ",") or y.op_str.startswith(reg + " "):
                break
    print("recoloured:", {hex(k): v for k, v in recol.items()})
    assert all(v >= 19 for v in recol.values()), recol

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

    def cave_b_src(pn, pl):
        return (CAVE_B_SRC.replace("{PNAME_PAGE}", H(pn)).replace("{PNAME_OFF}", L(pn))
                          .replace("{PLABEL_PAGE}", H(pl)).replace("{PLABEL_OFF}", L(pl)))
    n = len(asm(cave_b_src(CAVE_B, CAVE_B), CAVE_B))
    pname, plabel = CAVE_B + n, CAVE_B + n + len(PNAME)
    cave_b = asm(cave_b_src(pname, plabel), CAVE_B)
    assert len(cave_b) == n
    assert plabel + len(PLABEL) <= CAVE_C_END, hex(plabel + len(PLABEL))
    patches.append((CAVE_B, cave_b))
    buf[pname:pname+len(PNAME)] = PNAME
    buf[plabel:plabel+len(PLABEL)] = PLABEL
    for a, code in patches:
        buf[a:a+len(code)] = code
        for i in cs.disasm(code, a):
            print(f"  {i.address:x}: {i.mnemonic} {i.op_str}")
        print()
    open(dst, "wb").write(buf)
    print("sha256", hashlib.sha256(buf).hexdigest(), dst)

if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
