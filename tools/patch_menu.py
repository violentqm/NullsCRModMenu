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

EXPECT = {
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
    ]
    assert CAVE + len(patches[2][1]) <= 0x47B4C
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
