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
BEGIN_WRAP  = 0x47960   # new wrapper (more reused dead code)
F_BEGIN     = 0x7C9F8   # ImGui::Begin(name, p_open, flags)
F_PUSHCOL   = 0x6F464   # ImGui::PushStyleColor(idx, ImU32)
F_POPCOL    = 0x6F57C   # ImGui::PopStyleColor(count)
F_GETIO     = 0x76590   # ImGui::GetIO()
F_SETWSIZE  = 0x868D0   # ImGui::SetWindowSize(const ImVec2&, cond)
COLLAPSED   = 0x121F00  # flag: menu was collapsed last frame (zero page past .bss)

# ImU32 colours are 0xAABBGGRR
COL_BG      = 0x4DE6E6E6  # grey-white, alpha 0.30 (70% transparent)
COL_TEXT    = 0x66F2F2F2  # faint text / arrow
COL_BORDER  = 0x26FFFFFF  # very faint outline
WIDTH_FRAC  = 0x3E6147AE  # 0.22f of the screen's short side

EXPECT = {
    BEGIN_CALL:  "bl #0x7c9f8",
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
    adr  x0, label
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
label:
"""
LABEL = b"Menu###Elixir\0"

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
    wrap = asm(WRAP_SRC, BEGIN_WRAP)
    assert CAVE + len(patches[2][1]) <= BEGIN_WRAP
    patches.append((BEGIN_WRAP, wrap))
    assert BEGIN_WRAP + len(wrap) + len(LABEL) <= 0x47B4C
    buf[BEGIN_WRAP+len(wrap):BEGIN_WRAP+len(wrap)+len(LABEL)] = LABEL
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
