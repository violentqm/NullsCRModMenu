#!/usr/bin/env python3
"""Inject the overlay into libg.so by hijacking a spare DT_NEEDED entry.

OpenROYALE's libg.so has no free DT_NULL slot in .dynamic and no padding in
.dynstr, and its section headers don't describe DT_JMPREL (so `patchelf
--add-needed` refuses it). Instead we repurpose an existing, non-essential
DT_NEEDED: we overwrite the chosen library's name string *in place* with
"libmodmenu.so" (plus NUL padding). The dynamic linker then loads our overlay
wherever that library used to load. libmodmenu.so re-declares the hijacked
library as its own DT_NEEDED (added separately with patchelf), so nothing that
depended on it is lost.

Default hijack target: libsentry-android.so (crash reporting; libg imports no
symbols from it, and its 20-char name leaves ample room for our 13-char name).
The target's name string must be at least len("libmodmenu.so") and must not be
a tail-shared suffix of any dynamic symbol name (verified here before writing).

Usage: inject_overlay.py <in libg.so> <out libg.so> [hijack_soname] [new_soname]
"""
import struct, sys

NEW_DEFAULT = b"libmodmenu.so"
TARGET_DEFAULT = b"libsentry-android.so"


def parse(d):
    assert d[:4] == b"\x7fELF" and d[4] == 1, "not an ELF32 file"
    (e_phoff,) = struct.unpack_from("<I", d, 0x1C)
    e_phentsize, e_phnum = struct.unpack_from("<HH", d, 0x2A)
    loads, dyn = [], None
    for i in range(e_phnum):
        o = e_phoff + i * e_phentsize
        t, off, va, pa, fs, ms, fl, al = struct.unpack_from("<IIIIIIII", d, o)
        if t == 1:  # PT_LOAD
            loads.append((off, va, fs))
        elif t == 2:  # PT_DYNAMIC
            dyn = (off, va, fs)
    assert dyn, "no PT_DYNAMIC"

    def v2o(v):
        for off, va, fs in loads:
            if va <= v < va + fs:
                return off + (v - va)
        raise ValueError("vaddr %#x not mapped" % v)

    tags = {}
    o = dyn[0]
    i = 0
    needed = []
    while True:
        tag, val = struct.unpack_from("<iI", d, o + i * 8)
        if tag == 1:
            needed.append(val)
        tags.setdefault(tag, val)
        if tag == 0:
            break
        i += 1
    return v2o, tags, needed


def dynsym_name_offsets(d, v2o, tags):
    """All st_name offsets in .dynsym (count via GNU_HASH or DT_HASH)."""
    symo = v2o(tags[6])
    nsyms = 0
    if 4 in tags:  # DT_HASH
        ho = v2o(tags[4])
        _, nchain = struct.unpack_from("<II", d, ho)
        nsyms = nchain
    elif 0x6FFFFEF5 in tags:  # DT_GNU_HASH
        go = v2o(tags[0x6FFFFEF5])
        nbucket, symoffset, bloom_size, _ = struct.unpack_from("<IIII", d, go)
        buckets = go + 16 + bloom_size * 4
        chains = buckets + nbucket * 4
        maxb = 0
        for b in range(nbucket):
            (bv,) = struct.unpack_from("<I", d, buckets + b * 4)
            maxb = max(maxb, bv)
        if maxb < symoffset:
            nsyms = symoffset
        else:
            idx = maxb
            while True:
                (cv,) = struct.unpack_from("<I", d, chains + (idx - symoffset) * 4)
                idx += 1
                if cv & 1:
                    break
            nsyms = idx
    offs = set()
    for k in range(nsyms):
        (st_name,) = struct.unpack_from("<I", d, symo + k * 16)
        offs.add(st_name)
    return offs


def main(src, dst, target, new):
    d = bytearray(open(src, "rb").read())
    v2o, tags, needed = parse(d)
    stro = v2o(tags[5])
    strsz = tags[10]

    def cstr(off):
        e = d.index(b"\0", stro + off)
        return d[stro + off:stro + off + (e - (stro + off))]

    # locate the hijack target among DT_NEEDED
    off = None
    for x in needed:
        if cstr(x) == target:
            off = x
            break
    if off is None:
        sys.exit("hijack target %r is not a DT_NEEDED of %s (have: %s)"
                 % (target.decode(), src, [cstr(x).decode() for x in needed]))
    oldlen = len(target)
    if len(new) > oldlen:
        sys.exit("new soname %r (%d) longer than target %r (%d)"
                 % (new.decode(), len(new), target.decode(), oldlen))

    # safety: the target's bytes must not be a shared tail of any symbol name
    name_offs = dynsym_name_offsets(d, v2o, tags)
    bad = [no for no in name_offs if off < no <= off + oldlen]
    if bad:
        sys.exit("unsafe: %d dynsym name(s) share the tail of %r; pick another target"
                 % (len(bad), target.decode()))

    # overwrite in place: new name + NUL fill for the remainder of the old slot
    pos = stro + off
    d[pos:pos + oldlen + 1] = new + b"\x00" * (oldlen + 1 - len(new))
    assert pos + oldlen + 1 <= stro + strsz

    open(dst, "wb").write(d)
    print("hijacked DT_NEEDED %r -> %r at .dynstr+%#x" % (target.decode(), new.decode(), off))
    print("  (libmodmenu.so must re-declare %r as NEEDED so it still loads)" % target.decode())
    print("wrote", dst, len(d), "bytes (size unchanged:", len(d) == len(open(src, 'rb').read()), ")")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    tgt = sys.argv[3].encode() if len(sys.argv) > 3 else TARGET_DEFAULT
    nw = sys.argv[4].encode() if len(sys.argv) > 4 else NEW_DEFAULT
    main(sys.argv[1], sys.argv[2], tgt, nw)
