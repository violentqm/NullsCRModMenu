#!/usr/bin/env python3
"""Repackage an APK: replace same-size STORED entries and/or add new STORED
entries, by surgical edits to the zip. Every untouched entry keeps its exact
original bytes (no recompression). The result is an *unsigned* zip; sign it
afterwards with apksig (which also realigns uncompressed entries to 4 KiB).

Only STORED (uncompressed) targets are supported, which is what Android native
libraries are in this APK.

Usage:
  repackage_apk.py <in.apk> <out.apk> \
      replace <entry-name> <file> | add <entry-name> <file> [more ...]
"""
import struct, sys, zlib


def find_eocd(d):
    # End of Central Directory record: "PK\x05\x06", possibly followed by a comment.
    i = d.rfind(b"PK\x05\x06")
    if i < 0:
        sys.exit("no EOCD (zip64 not supported)")
    total = struct.unpack_from("<H", d, i + 10)[0]
    cd_size = struct.unpack_from("<I", d, i + 12)[0]
    cd_off = struct.unpack_from("<I", d, i + 16)[0]
    return i, total, cd_size, cd_off


def local_data_span(d, lh):
    assert d[lh:lh + 4] == b"PK\x03\x04", "bad local header"
    nlen, xlen = struct.unpack_from("<HH", d, lh + 26)
    return lh + 30 + nlen + xlen


def cdh_iter(cd):
    """Yield (pos, name, header_offset) for each central directory header."""
    i = 0
    while i + 4 <= len(cd) and cd[i:i + 4] == b"PK\x01\x02":
        nlen, xlen, clen = struct.unpack_from("<HHH", cd, i + 28)
        lho = struct.unpack_from("<I", cd, i + 42)[0]
        name = bytes(cd[i + 46:i + 46 + nlen])
        yield i, name, lho
        i += 46 + nlen + xlen + clen


def make_local(name, data, crc):
    # STORED local file header (version 20, no flags, store method, dummy time).
    h = struct.pack("<IHHHHHIII HH",
                    0x04034B50, 20, 0, 0, 0x0021, 0x0021,
                    crc, len(data), len(data), len(name), 0)
    return h + name + data


def make_cdh(name, data, crc, lho):
    return struct.pack("<IHHHHHHIII HHHHH II",
                       0x02014B50, 20, 20, 0, 0, 0x0021, 0x0021,
                       crc, len(data), len(data), len(name),
                       0, 0, 0, 0, 0, lho) + name


def main(apk, out, ops):
    d = bytearray(open(apk, "rb").read())
    eocd_pos, total, cd_size, cd_off = find_eocd(d)
    cd = bytearray(d[cd_off:cd_off + cd_size])

    # index central directory by name
    index = {}
    for pos, name, lho in cdh_iter(cd):
        index[name] = (pos, lho)

    added_local = bytearray()
    added_cd = bytearray()
    added_count = 0
    # new entries are appended starting at the (growing) original CD offset
    next_lho = cd_off

    for mode, name, path in ops:
        bname = name.encode()
        data = open(path, "rb").read()
        crc = zlib.crc32(data) & 0xFFFFFFFF
        if mode == "replace":
            if bname not in index:
                sys.exit("replace: %s not in APK" % name)
            pos, lho = index[bname]
            doff = local_data_span(d, lho)
            # central dir records original (compressed) size at +20, uncompressed +24
            old_csize = struct.unpack_from("<I", cd, pos + 20)[0]
            if old_csize != len(data):
                sys.exit("replace: %s size differs (%d != %d); not same-size STORED"
                         % (name, old_csize, len(data)))
            # overwrite data
            d[doff:doff + len(data)] = data
            # fix CRC in local header (+14) and central header (+16)
            struct.pack_into("<I", d, lho + 14, crc)
            struct.pack_into("<I", cd, pos + 16, crc)
            print("replaced", name, "crc=%08x" % crc)
        elif mode == "add":
            if bname in index:
                sys.exit("add: %s already present (use replace)" % name)
            lho = next_lho + len(added_local)
            added_local += make_local(bname, data, crc)
            added_cd += make_cdh(bname, data, crc, lho)
            added_count += 1
            print("added", name, "at lho=%d size=%d crc=%08x" % (lho, len(data), crc))
        else:
            sys.exit("unknown op %r" % mode)

    locals_region = d[:cd_off]                       # all original local entries
    new_cd = cd + added_cd                           # original CDHs (libg crc fixed) + new
    new_cd_off = cd_off + len(added_local)
    new_total = total + added_count

    # rebuild EOCD (preserve any trailing comment)
    comment = d[eocd_pos + 22:]
    clen = struct.unpack_from("<H", d, eocd_pos + 20)[0]
    eocd = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, new_total, new_total,
                       len(new_cd), new_cd_off, clen)

    with open(out, "wb") as f:
        f.write(locals_region)
        f.write(added_local)
        f.write(new_cd)
        f.write(eocd)
        f.write(comment)
    print("wrote", out)


if __name__ == "__main__":
    a = sys.argv[3:]
    if len(sys.argv) < 4 or len(a) % 3:
        sys.exit(__doc__)
    ops = [(a[i], a[i + 1], a[i + 2]) for i in range(0, len(a), 3)]
    main(sys.argv[1], sys.argv[2], ops)
