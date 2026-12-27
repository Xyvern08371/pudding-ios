#!/usr/bin/env python3
"""Extract iOS 27.3 (24C69) 24 MHz -> 19.2 MHz hostclock patch sites from dyld_shared_cache_arm64e.

Generates:
  - /opt/work/ios27_mi17/ios27/obj/hostclock_24C69.h
  - /opt/work/ios27_mi17/ios27/obj/audio_plugin_24c69.c
  - out/hostclock_24C69.h (copy for inspection)
"""
import mmap
import os
import struct
from pathlib import Path

CACHE_DIR = Path('/opt/work/ios27_mi17/ios27/dyld')
OUT_DIR = Path('/opt/work/ios27_mi17/ios27/obj')
HAKIOS = Path('/opt/work/ios27_mi17/hyper-90a5447')

TARGETS = [
    ('CoreAudio', '/CoreAudio.framework/CoreAudio'),
    ('AudioToolboxCore', '/AudioToolboxCore.framework/AudioToolboxCore'),
    ('AudioToolbox', '/AudioToolbox.framework/AudioToolbox'),
    ('AudioSession', '/AudioSession.framework/AudioSession'),
]

DOUBLE_24M = struct.pack('<d', 24e6)
DOUBLE_INV24M = struct.pack('<d', 1.0 / 24e6)


class SubCache:
    def __init__(self, path: Path):
        self.path = path
        self.f = path.open('rb')
        self.mm = mmap.mmap(self.f.fileno(), 0, access=mmap.ACCESS_READ)
        magic = self.mm[:16].rstrip(b'\0')
        if not magic.startswith(b'dyld_v1'):
            raise ValueError(f'Not a dyld cache: {path}')
        # iOS 26/27 dyld_cache_header: mappingWithSlideOffset (312), mappingWithSlideCount (316), 56 bytes each
        mo, mc = struct.unpack_from('<II', self.mm, 312)
        self.mappings = []
        if mo and mc:
            for i in range(mc):
                addr, size, foff = struct.unpack_from('<QQQ', self.mm, mo + i * 56)
                self.mappings.append((addr, size, foff))
        else:
            map_off, map_cnt = struct.unpack_from('<II', self.mm, 0x10)
            for i in range(map_cnt):
                addr, size, foff, _maxp, _initp = struct.unpack_from('<QQQII', self.mm, map_off + i * 32)
                self.mappings.append((addr, size, foff))

    def read_vm(self, addr: int, size: int):
        for m_addr, m_size, m_foff in self.mappings:
            if m_addr <= addr and addr + size <= m_addr + m_size:
                off = m_foff + (addr - m_addr)
                return self.mm[off:off + size]
        return None


class SharedCache:
    def __init__(self, cache_dir: Path):
        main_path = cache_dir / 'dyld_shared_cache_arm64e'
        if not main_path.is_file():
            raise FileNotFoundError(f'Missing {main_path}')
        self.main = SubCache(main_path)
        self.caches = [self.main]
        mm = self.main.mm
        so, sc = struct.unpack_from('<II', mm, 392)
        for i in range(sc):
            entry = mm[so + 56 * i: so + 56 * (i + 1)]
            suffix = entry[24:56].split(b'\0', 1)[0].decode('ascii', 'replace')
            sub_path = cache_dir / ('dyld_shared_cache_arm64e' + suffix)
            if sub_path.is_file():
                self.caches.append(SubCache(sub_path))

    def read_vm(self, addr: int, size: int):
        for c in self.caches:
            data = c.read_vm(addr, size)
            if data is not None:
                return data
        return None

    def find_images(self):
        mm = self.main.mm
        # iOS 26/27 dyld_cache_header: imagesOffset (448 / 0x1c0), imagesCount (452 / 0x1c4)
        io_, ic = struct.unpack_from('<II', mm, 448)
        if not (io_ and ic):
            io_, ic = struct.unpack_from('<II', mm, 0x18)
        found = {}
        for i in range(ic):
            addr, _mtime, _inode, poff = struct.unpack_from('<QQQI', mm, io_ + 32 * i)
            end = mm.find(b'\0', poff)
            path = mm[poff:end].decode('utf-8', 'replace')
            for short, suffix in TARGETS:
                if path.endswith(suffix):
                    found[short] = (path, addr)
        return found


def parse_sections(sc: SharedCache, hdr_addr: int):
    hdr = sc.read_vm(hdr_addr, 32)
    if hdr is None:
        raise RuntimeError(f'Cannot read Mach-O header at {hex(hdr_addr)}')
    magic, _cpu, _sub, _ft, ncmds, sizeofcmds, _fl, _res = struct.unpack('<IIIIIIII', hdr)
    if magic != 0xfeedfacf:
        raise RuntimeError(f'Bad Mach-O magic {hex(magic)} at {hex(hdr_addr)}')
    cmds = sc.read_vm(hdr_addr + 32, sizeofcmds)
    off = 0
    code_sections = []
    const_sections = []
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from('<II', cmds, off)
        if cmd == 0x19:  # LC_SEGMENT_64
            segname = cmds[off + 8:off + 24].split(b'\0', 1)[0].decode('ascii', 'replace')
            initprot = struct.unpack_from('<I', cmds, off + 60)[0]
            nsects = struct.unpack_from('<I', cmds, off + 64)[0]
            s_off = off + 72
            for _ in range(nsects):
                sectname = cmds[s_off:s_off + 16].split(b'\0', 1)[0].decode('ascii', 'replace')
                s_addr, s_size = struct.unpack_from('<QQ', cmds, s_off + 32)
                s_flags = struct.unpack_from('<I', cmds, s_off + 64)[0]
                is_code = (
                    ((s_flags & 0x80000400) != 0 or sectname.startswith('__text'))
                    and (initprot & 4) != 0
                    and not sectname.endswith('stubs')
                    and sectname != '__stub_helper'
                )
                if is_code and s_size >= 4:
                    code_sections.append((segname, sectname, s_addr, s_size))
                if sectname == '__const' and s_size >= 8:
                    const_sections.append((segname, sectname, s_addr, s_size))
                s_off += 80
        off += cmdsize
    return code_sections, const_sections


def scan_code_section(sc: SharedCache, text_addr: int, text_size: int, sites: dict):
    text = sc.read_vm(text_addr, text_size)
    if text is None or len(text) < 4:
        return 0
    words = struct.unpack(f'<{len(text) // 4}I', text[: (len(text) // 4) * 4])
    n = len(words)
    before = len(sites)

    for i, w in enumerate(words):
        # Pattern 1: ticks * 125 / 3
        # movz wR, #125 => 0x52800fa0 | R (R != 2)
        if (w & 0xffffffe0) == 0x52800fa0 and (w & 31) != 2:
            r = w & 31
            # Look ahead up to 32 instructions for mul/umulh using reg r and mov w2, #3 (0x52800062)
            has_mul = False
            denom_idxs = []
            for j in range(i + 1, min(n, i + 32)):
                wj = words[j]
                if wj in (0xd65f03c0, 0xd65f0fff, 0xd65f0bff):  # ret / retab / retaa
                    break
                if (wj & 0xffffffe0) == 0x52800fa0 and (wj & 31) == r:
                    break
                # mul / umull / umulh / smulh using reg r
                if (wj & 0xffe0fc00) in (0x9b007c00, 0x9ba07c00, 0x9bc07c00, 0x9b407c00):
                    rm = (wj >> 16) & 31
                    rn = (wj >> 5) & 31
                    if rm == r or rn == r:
                        has_mul = True
                if wj == 0x52800062:  # mov w2, #3
                    denom_idxs.append(j)
            if has_mul and denom_idxs:
                sites[text_addr + i * 4] = (w, 'P_NUMER')
                for j in denom_idxs:
                    sites[text_addr + j * 4] = (words[j], 'P_DENOM')

        # Pattern 2: ns * 3 / 125
        # mov w8, #3 (0x52800068) or mov w9, #3 (0x52800069)
        # followed within 1..4 insns by add x0, xS, xS, lsl #1
        # followed 1 insn later by mov w2, #125 (0x52800fa2)
        if w in (0x52800068, 0x52800069):
            kind = 'P_MUL8' if w == 0x52800068 else 'P_MUL9'
            for j in range(i + 1, min(n - 1, i + 6)):
                wj = words[j]
                if (wj & 0xffe0fc1f) == 0x8b000400:
                    rn = (wj >> 5) & 31
                    rm = (wj >> 16) & 31
                    if rn == rm and words[j + 1] == 0x52800fa2:
                        sites[text_addr + i * 4] = (w, 'P_DENOM')
                        sites[text_addr + j * 4] = (wj, kind)
                        sites[text_addr + (j + 1) * 4] = (words[j + 1], 'P_NUMER')
                        break

    return len(sites) - before


def scan_image(sc: SharedCache, short: str, hdr_addr: int):
    code_sections, const_sections = parse_sections(sc, hdr_addr)
    sites = {}  # addr -> (word, kind)
    sec_summary = []
    for segname, sectname, s_addr, s_size in code_sections:
        added = scan_code_section(sc, s_addr, s_size, sites)
        if added > 0:
            sec_summary.append(f'{segname}.{sectname}:{added}')

    # Find 24e6 and 1/24e6 doubles in __const sections
    hz_addr = 0
    inv_addr = 0
    hz_hits = []
    inv_hits = []
    for _seg, _sect, c_addr, c_size in const_sections:
        cdata = sc.read_vm(c_addr, c_size)
        if cdata is None:
            continue
        pos = 0
        while True:
            pos = cdata.find(DOUBLE_24M, pos)
            if pos < 0:
                break
            if pos % 8 == 0:
                hz_hits.append(c_addr + pos)
            pos += 8
        pos = 0
        while True:
            pos = cdata.find(DOUBLE_INV24M, pos)
            if pos < 0:
                break
            if pos % 8 == 0:
                inv_hits.append(c_addr + pos)
            pos += 8
    # Pick the closest pair within 8 KiB
    best = None
    for ha in hz_hits:
        for ia in inv_hits:
            d = abs(ha - ia)
            if d <= 8192 and (best is None or d < best[0]):
                best = (d, ha, ia)
    if best is not None:
        _, hz_addr, inv_addr = best

    ordered = [(addr, sites[addr][0], sites[addr][1]) for addr in sorted(sites)]
    print(f'    sections: {", ".join(sec_summary) if sec_summary else "none"}')
    return ordered, hz_addr, inv_addr


def main():
    sc = SharedCache(CACHE_DIR)
    imgs = sc.find_images()
    print('Found images in 24C69 dyld_shared_cache:')
    for short, suffix in TARGETS:
        if short not in imgs:
            raise RuntimeError(f'Missing {suffix} in 24C69 dyld shared cache')
        print(f'  {short}: {imgs[short][0]} @ {hex(imgs[short][1])}')

    hdr_lines = [
        '/* Auto-generated by gen_hostclock_24c69.py from iOS 27.3 (24C69) dyld_shared_cache_arm64e */',
        'enum { P_NUMER, P_DENOM, P_MUL8, P_MUL9 };',
        'struct hostclock_word { uint64_t address; uint32_t word; uint8_t kind; };',
    ]
    table_entries = []
    for short, suffix in TARGETS:
        _, hdr_addr = imgs[short]
        ordered, hz_addr, inv_addr = scan_image(sc, short, hdr_addr)
        print(f'  {short}: {len(ordered)} instruction sites, hz={hex(hz_addr)}, inv={hex(inv_addr)}')
        if len(ordered) == 0:
            raise RuntimeError(f'No hostclock sites found in {short}!')
        hdr_lines.append(f'static const struct hostclock_word hostclock_{short}[] = {{')
        for addr, word, kind in ordered:
            hdr_lines.append(f'\t{{ {hex(addr)}ULL, {hex(word)}, {kind} }},')
        hdr_lines.append('};')
        table_entries.append(
            f'\t{{ "{suffix}", {hex(hdr_addr)}ULL, {hex(hz_addr)}ULL, {hex(inv_addr)}ULL, HOSTCLOCK_WORDS(hostclock_{short}) }},'
        )

    hdr_text = '\n'.join(hdr_lines) + '\n'
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / 'hostclock_24C69.h').write_text(hdr_text)
    local_out = Path(__file__).resolve().parent / 'out' / 'hostclock_24C69.h'
    local_out.parent.mkdir(parents=True, exist_ok=True)
    local_out.write_text(hdr_text)

    # Generate audio_plugin_24c69.c referencing hostclock_24C69.h and the 24C69 hostclock_images table
    src = (HAKIOS / 'components/audio/audio_plugin.c').read_text()
    old_inc = '#include "hostclock_24A437.h"'
    assert old_inc in src, 'hostclock include not found'
    src = src.replace(old_inc, '#include "hostclock_24C69.h"', 1)

    t_start = src.index('} hostclock_images[] = {')
    t_end = src.index('\n};', t_start) + 3
    new_table = '} hostclock_images[] = {\n' + '\n'.join(table_entries) + '\n};'
    src = src[:t_start] + new_table + src[t_end:]

    src = src.replace('is not 24A437\'s as expected', 'is not 24C69\'s as expected')
    src = src.replace(
        '"../../userland/userland/src/board/audio.h"',
        f'"{HAKIOS}/userland/userland/src/board/audio.h"',
        1,
    )
    (OUT_DIR / 'audio_plugin_24c69.c').write_text(src)
    print('Wrote:', OUT_DIR / 'hostclock_24C69.h', 'and', OUT_DIR / 'audio_plugin_24c69.c')


if __name__ == '__main__':
    main()
