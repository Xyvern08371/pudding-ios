"""Find the 5 SpringBoard hook symbol addresses directly from the unpacked 24C69 dyld shared cache.

Reuses the dyld_shared_cache_arm64e.symbols (nlist64) and dyld_shared_cache_arm64e headers directly
on Linux/WSL without needing external `ipsw` binary.
"""
import json
import struct
from pathlib import Path

CACHE_DIR = Path('/opt/work/ios27_mi17/ios27/dyld')
TARGETS = {
    'SB_ACTIVATION': b'-[SBLockdownManager _setupActivationState]',
    'SB_SETUP': b'-[SBSetupManager _setSetupRequiredReason:]',
    'SB_SNAPSHOT_FORMAT': b'+[XBApplicationSnapshotManifestImpl _outputFormatForSnapshot:]',
    'SB_LONG_PRESS': b'-[SBLockHardwareButton longPress:]',
    'SB_POSTER': b'-[SBPolicyAggregator _allowsCapabilityPosterSwitcherWithExplanation:]',
}

def main():
    sym_file = CACHE_DIR / 'dyld_shared_cache_arm64e.symbols'
    data = sym_file.read_bytes()
    # Parse dyld_cache_header in .symbols file:
    # localSymbolsOffset (u64) at 0x48, localSymbolsSize (u64) at 0x50
    magic = data[:16].rstrip(b'\0').decode('ascii', 'replace')
    local_off, local_size = struct.unpack_from('<QQ', data, 0x48)
    print(f'symbols magic={magic} localSymbolsOffset={hex(local_off)} size={hex(local_size)}')
    if local_off == 0 or local_size == 0:
        raise RuntimeError('no localSymbolsInfo in .symbols file')

    # dyld_cache_local_symbols_info:
    # u32 nlistOffset, u32 nlistCount, u32 stringsOffset, u32 stringsSize, u32 entriesOffset, u32 entriesCount
    nlist_off, nlist_cnt, str_off, str_size, ent_off, ent_cnt = struct.unpack_from('<6I', data, local_off)
    print(f'nlist_cnt={nlist_cnt} str_size={str_size} entries={ent_cnt}')

    strings_base = local_off + str_off
    strings = data[strings_base:strings_base + str_size]

    # Locate string offsets for each target
    want_strx = {}
    for key, sym in TARGETS.items():
        needle = b'\0' + sym + b'\0'
        pos = strings.find(needle)
        if pos < 0:
            # Try without leading NUL (if at offset 0)
            if strings.startswith(sym + b'\0'):
                pos = 0
            else:
                print(f'MISSING string: {key} ({sym.decode()})')
                continue
        else:
            pos += 1
        # Collect all occurrences in strings table
        occ = set()
        cur = pos
        while cur >= 0:
            occ.add(cur)
            nxt = strings.find(needle, cur + 1)
            cur = nxt + 1 if nxt >= 0 else -1
        for o in occ:
            want_strx[o] = key

    print(f'Matched {len(want_strx)} string table offsets for {len(set(want_strx.values()))}/{len(TARGETS)} targets')

    # Scan nlist_64 array: <IBBHQ> (16 bytes each: n_strx, n_type, n_sect, n_desc, n_value)
    nlist_base = local_off + nlist_off
    results = {}
    mv = memoryview(data)[nlist_base:nlist_base + nlist_cnt * 16]
    unpack = struct.Struct('<IBBHQ').unpack_from
    for i in range(nlist_cnt):
        n_strx, n_type, n_sect, n_desc, n_value = unpack(mv, i * 16)
        key = want_strx.get(n_strx)
        if key is not None and n_value > 0x100000000:
            hx = hex(n_value)
            lst = results.setdefault(key, [])
            if hx not in lst:
                lst.append(hx)

    out = {
        'build': '24C69',
        'symbols': results,
    }
    print(json.dumps(out, indent=2))
    Path('/mnt/c/Users/叶晨安/Desktop/Apple/work_ios27/pudding/out/sb-symbols-24c69.json').write_text(json.dumps(out, indent=2) + '\n')

if __name__ == '__main__':
    main()
