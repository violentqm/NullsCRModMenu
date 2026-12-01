#!/usr/bin/env python3
"""Overwrite STORED (uncompressed) APK entries in place with same-size data.

Updates the CRC32 in both the local file header and the central directory.
Usage: replace_stored_entry.py <apk> <entry-name> <file> [<entry-name> <file> ...]
"""
import struct, sys, zipfile, zlib

def main(apk, pairs):
    with zipfile.ZipFile(apk) as zf:
        infos = {i.filename: i for i in zf.infolist()}
    with open(apk, "r+b") as f:
        data = f.read()
        for name, path in pairs:
            new = open(path, "rb").read()
            zi = infos[name]
            assert zi.compress_type == zipfile.ZIP_STORED, f"{name} is compressed"
            assert zi.file_size == len(new), f"{name}: size differs"
            crc = zlib.crc32(new) & 0xFFFFFFFF
            lh = zi.header_offset
            assert data[lh:lh+4] == b"PK\x03\x04"
            nlen, xlen = struct.unpack("<HH", data[lh+26:lh+30])
            off = lh + 30 + nlen + xlen
            f.seek(off); f.write(new)
            f.seek(lh + 14); f.write(struct.pack("<I", crc))
            # central directory entry
            needle = name.encode()
            i = 0
            while True:
                i = data.find(b"PK\x01\x02", i)
                assert i >= 0, "central dir entry not found"
                cl = struct.unpack("<H", data[i+28:i+30])[0]
                if data[i+46:i+46+cl] == needle and struct.unpack("<I", data[i+42:i+46])[0] == lh:
                    break
                i += 4
            f.seek(i + 16); f.write(struct.pack("<I", crc))
            print(f"replaced {name} crc={crc:08x}")

if __name__ == "__main__":
    a = sys.argv[2:]
    if len(sys.argv) < 4 or len(a) % 2:
        sys.exit(__doc__)
    main(sys.argv[1], list(zip(a[::2], a[1::2])))
