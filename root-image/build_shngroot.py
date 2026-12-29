#!/usr/bin/env python3
"""Build a UniXNU SHNGROOT v1 root image from your own decrypted iOS images.

Usage:
  python3 build_shngroot.py --os system.apfs --systemos cryptex-os.dmg \
      --out userdata-root.img --capacity 127999651840

Layout: manifest at 0, OS window at 0x100000, SystemOS 1MiB-aligned.
No Apple binaries are included in this repo; supply images you decrypted
yourself from your own IPSW (see unpack_24c69.sh / patch_24c69_fips_metal.sh
in the repo root). Write the result to the `unixnu` partition (sda35) and
read back / verify sha256 before booting. Never `fastboot flash userdata`.
"""
import argparse, hashlib, json, struct
from pathlib import Path

MIB = 1 << 20

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--os", required=True, help="decrypted OS APFS image")
    ap.add_argument("--systemos", required=True, help="decrypted SystemOS cryptex dmg")
    ap.add_argument("--out", default="userdata-root.img")
    ap.add_argument("--capacity", type=int, default=127999651840,
                    help="target partition size in bytes (sda35 unixnu = 128GB)")
    a = ap.parse_args()
    sources = [("OS", Path(a.os)), ("SystemOS", Path(a.systemos))]
    layout, cursor = [], MIB
    for name, path in sources:
        size = path.stat().st_size
        layout.append((name, path, cursor, size))
        cursor += (size + MIB - 1) // MIB * MIB
    total = cursor
    assert total <= a.capacity, (total, a.capacity)
    entries = []
    with open(a.out, "wb") as t:
        t.truncate(total)
        for name, path, offset, size in layout:
            digest = hashlib.sha256(); t.seek(offset); done = 0
            with path.open("rb") as f:
                while data := f.read(8 * MIB):
                    digest.update(data); t.write(data); done += len(data)
            assert done == size
            entries.append((name, offset, size, digest.digest()))
            print(name, size, hex(offset), digest.hexdigest(), flush=True)
        header = bytearray(4096)
        header[0:8] = b"SHNGROOT"
        struct.pack_into("<IIQ", header, 8, 1, len(entries), total)
        for i, (name, offset, size, digest) in enumerate(entries):
            struct.pack_into("<32sQQII32s40s", header, 24 + 128 * i,
                             name.encode(), offset, size, 512, 1, digest, bytes(40))
        header[4064:4096] = hashlib.sha256(bytes(header[:4064])).digest()
        t.seek(0); t.write(header)
    report = {"image_bytes": total,
              "manifest_sha256": hashlib.sha256(bytes(header)).hexdigest(),
              "windows": [{"name": n, "offset": o, "size": s, "sha256": d.hex()}
                          for n, o, s, d in entries]}
    Path(a.out + ".json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))

if __name__ == "__main__":
    main()
