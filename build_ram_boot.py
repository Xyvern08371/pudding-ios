"""Build Xiaomi 17 (pudding, SM8850) fastboot RAM boot images by reusing data-a-live and ios-hyper.

Outputs (under work_ios27/pudding/out/):
  - pudding-hello-boot.img     : Stage 1 bare-metal probe (from data-a-live/shim/hello). Zero kernel, zero writes.
  - pudding-sweetxnu.bin       : SWEETXNU payload wrapping latest mach.ram-console-* + pudding board ADT.
  - pudding-xnu-ram-boot.img   : Stage 2 bare-metal loader (from data-a-live/shim/loader) with embedded payload.
  - ram-boot-status.json       : Full verification receipt (hashes, segments, bounds, header checks).

Run in WSL2 Ubuntu2404:
  python3 -B build_ram_boot.py
"""
import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess as sp
import sys
import tempfile

HERE = Path(__file__).resolve().parent
OUT = HERE / 'out'
DATA_A_LIVE = Path('/opt/work/ios27_mi17/refs/data-a-live')
HYPER = Path('/opt/work/ios27_mi17/hyper-90a5447')
REV = '90a544760a37cfb5e649c827c1db924e9218054b'

# Verified against out/memory-status.json (pudding-live.dtb):
#   0x8c0000000 .. 0xa00000000 (5 GiB): within_declared_dram=true, static_intersections=[]
#   data-a-live loader.c allows RAM_LO=0x8c0000000 .. RAM_HI=0xc00000000 (13 GiB).
PHYS_BASE = 0x8C0000000
WIN_SIZE = 0x140000000          # 5 GiB total clean RAM window
PANIC_LOG_RESERVE = 0x100000    # last 1 MiB reserved for pram (matching ios-hyper conventions.h)
MEM_SIZE = WIN_SIZE - PANIC_LOG_RESERVE
RAM_LO = 0x8C0000000
RAM_HI = PHYS_BASE + WIN_SIZE
FASTBOOT_MAX = 805306368
PAGE_16K = 0x4000
BOOT_LINE_LENGTH = 608
KERNEL_VIRT_BASE = 0xFFFFFFF004000000  # ios-hyper conventions.h: boot_args.virtBase (48 MiB below __TEXT)
DEFAULT_CMDLINE = 'debug=0x8 -v -enable_kprintf_spam cpus=1'
CNTFRQ_HZ = 19200000  # from pudding-live.dtb /soc/timer; Stage 1 hello measures real CNTFRQ_EL0

# Mach-O 64-bit constants
MH_MAGIC_64 = 0xFEEDFACF
LC_SEGMENT_64 = 0x19
LC_UNIXTHREAD = 0x5
ARM_THREAD_STATE64 = 6

# Android boot_img_hdr_v4
PAGE = 4096


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        while True:
            chunk = f.read(16 << 20)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def run(cmd, cwd=None):
    proc = sp.run(cmd, cwd=cwd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f'Command failed ({proc.returncode}): {cmd}\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}')
    return proc.stdout.strip()


def upstream(rel: str) -> bytes:
    return sp.check_output(['git', '-C', str(HYPER), 'cat-file', 'blob', f'{REV}:arch/arm64/boot/{rel}'])


def latest_ram_console_kernel():
    receipt = json.loads((OUT / 'kernel-ram-console.json').read_text())
    tag = receipt['kernel']['sha256'][:12]
    local_path = OUT / f'mach.ram-console-{tag}'
    if not local_path.exists():
        raise FileNotFoundError(local_path)
    actual = sha(local_path)
    if actual != receipt['kernel']['sha256']:
        raise RuntimeError(f'Kernel hash mismatch: {actual} != {receipt["kernel"]["sha256"]}')
    return local_path, actual


def parse_macho_64(data: bytes):
    magic, cputype, cpusubtype, filetype, ncmds, sizeofcmds, flags, reserved = struct.unpack_from('<8I', data, 0)
    if magic != MH_MAGIC_64:
        raise ValueError(f'Not Mach-O 64-bit: {hex(magic)}')
    off = 32
    segs = []
    entry_va = None
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from('<II', data, off)
        if cmd == LC_SEGMENT_64:
            segname_raw, vmaddr, vmsize, fileoff, filesize, maxprot, initprot, nsects, segflags = struct.unpack_from(
                '<16s4Q4I', data, off + 8
            )
            segname = segname_raw.rstrip(b'\0').decode('ascii', 'replace')
            if vmsize > 0:
                segs.append({
                    'name': segname,
                    'vmaddr': vmaddr,
                    'vmsize': vmsize,
                    'fileoff': fileoff,
                    'filesize': filesize,
                })
        elif cmd == LC_UNIXTHREAD:
            flavor, count = struct.unpack_from('<II', data, off + 8)
            if flavor == ARM_THREAD_STATE64 and count >= 66:
                # x0..x28 (29*8), fp, lr, sp, pc -> pc is at byte offset 32*8 = 256 inside thread state
                entry_va = struct.unpack_from('<Q', data, off + 16 + 32 * 8)[0]
        off += cmdsize
    if entry_va is None or not segs:
        raise ValueError('Missing entry_va or segments in Mach-O')
    return segs, entry_va


def emit_pudding_adt(work: Path, with_ramdisk: bool = False, with_md1: bool = False) -> bytes:
    """Compile ios-hyper's full ADT builder (devicetree + identity + nvram + unit + pudding board)."""
    rd_prop_c = (
        '    static uint64_t rd_placeholder[2] = { 0, 0 };\n'
        '    dt_prop(&w, "RAMDisk", rd_placeholder, sizeof(rd_placeholder));\n'
        if with_ramdisk else ''
    )
    if with_md1:
        if not with_ramdisk:
            raise ValueError('md1 requires md0')
        rd_prop_c += '    dt_prop(&w, "RAMDisk1", rd_placeholder, sizeof(rd_placeholder));\n'
    (work / 'src').mkdir(parents=True, exist_ok=True)
    for rel in ('efi.h', 'mkidentity.py', 'src/conventions.h', 'src/devicetree.c',
                'src/identity_given.c', 'src/nvram.c', 'src/unit.c', 'src/platform.h'):
        (work / rel).write_bytes(upstream(rel))
    (work / 'platforms.h').write_bytes((OUT / 'platforms.h').read_bytes())
    id_h = run(['python3', '-I', '-B', 'mkidentity.py', '--placeholder'], cwd=work)
    (work / 'identity.h').write_text(id_h + '\n')

    emitter = work / 'emit_adt.c'
    emitter.write_text(f'''#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "efi.h"
#include "identity.h"
#include "src/conventions.h"
#define str_len strlen
#define str_eq(a, b) (strcmp((a), (b)) == 0)
#define print(...) ((void)0)
static efi_system_table st_stub;
static efi_system_table *ST = &st_stub;
static char product_model[16] = "";
static int gamut_p3 = 0;
#include "src/devicetree.c"
#include "src/identity_given.c"
#include "src/nvram.c"
#include "src/unit.c"
#include "src/platform.h"

int main(void) {{
    const struct platform *plat = &platform_pudding;
    uint64_t phys_base = {PHYS_BASE}ULL;
    uint64_t win_size = {WIN_SIZE}ULL;
    uint64_t panic_log_base = phys_base + win_size - PANIC_LOG_RESERVE;
    uint64_t cntfrq = {CNTFRQ_HZ}ULL;
    uint64_t kernel_mpidr = plat_core_mpidr(plat, 0);
    uint64_t ranges[3] = {{ 0, plat->io_base, plat->io_size }};
    uint8_t seed[256];
    memset(seed, 0x5a, sizeof(seed));
    struct unit_identity unit;
    unit_from_seed(0x50554444494E4701ULL, &unit);
    struct identity_view id;
    identity_choose(NULL, 0, &id);

    _Alignas(8) uint8_t buf[65536];
    struct dt_writer w = {{ .base = buf, .cur = buf, .end = buf + sizeof(buf), .depth = 0 }};

    dt_begin(&w, "device-tree");
    dt_identity(&w, id.root.props, id.root.count, id.root.data);
    dt_prop_str(&w, "platform-name", id.platform);
    dt_prop_padded(&w, "serial-number", unit.serial, 32);
    dt_prop_padded(&w, "mlb-serial-number", unit.mlb, 32);
    dt_prop_padded(&w, "model-number", "MQAC2", 32);
    dt_prop_padded(&w, "region-info", "LL/A", 32);
    dt_prop_padded(&w, "regulatory-model-number", "A1865", 32);
    dt_prop_u32(&w, "#address-cells", 2);
    dt_prop_u32(&w, "#size-cells", 2);

    dt_begin(&w, "chosen");
    dt_prop(&w, "random-seed", seed, sizeof(seed));
    dt_prop_u64(&w, "dram-base", phys_base);
    dt_prop_u64(&w, "dram-size", win_size);
    dt_prop_u32(&w, "debug-enabled", 1);
    dt_prop_u32(&w, "display-scale", id.scale);
    {{ uint32_t sz[2] = {{ id.width, id.height }}; dt_prop(&w, "display-size", sz, sizeof(sz)); }}
    dt_prop_u32(&w, "display-rotation", 0);
    dt_prop_str(&w, "psci-method", plat->psci_hvc ? "hvc" : "smc");
    dt_prop_str(&w, "darwin-board", plat->name);
    static const uint8_t no_behavior[16];
    dt_prop_u64(&w, "unique-chip-id", unit.ecid);
    dt_prop_u32(&w, "chip-id", 0x8015);
    dt_prop_u32(&w, "board-id", 0x06);
    dt_prop(&w, "mac-address-wifi0", unit.wifi_address, sizeof(unit.wifi_address));
    dt_prop(&w, "mac-address-bluetooth0", unit.bluetooth_address, sizeof(unit.bluetooth_address));
    dt_prop(&w, "boot-manifest-hash", unit.manifest_hash, sizeof(unit.manifest_hash));
    dt_prop(&w, "software-behavior", no_behavior, sizeof(no_behavior));
    dt_prop_str(&w, "firmware-version", "iBoot-8422.100.650");
    dt_prop_u32(&w, "certificate-production-status", 1);
    dt_prop_u32(&w, "certificate-security-mode", 1);
    dt_prop_u32(&w, "effective-production-status-ap", 1);
    dt_prop_u32(&w, "effective-security-mode-ap", 1);
    dt_prop_u32(&w, "secure-boot", 1);
    dt_prop_u32(&w, "production-cert", 1);
    dt_prop_u32(&w, "development-cert", 0);
    dt_prop_u32(&w, "embedded-panic-log-size", PANIC_LOG_SIZE);
    static uint8_t nvram_image[NVRAM_BANK_SIZE];
    build_nvram_image(nvram_image);
    dt_prop_u32(&w, "nvram-bank-size", NVRAM_BANK_SIZE);
    dt_prop_u32(&w, "nvram-bank-count", 1);
    dt_prop_u32(&w, "nvram-current-bank", 0);
    dt_prop(&w, "nvram-proxy-data", nvram_image, sizeof(nvram_image));
    dt_begin(&w, "memory-map");
{rd_prop_c}
    dt_end(&w);
    dt_end(&w);

    dt_begin(&w, "defaults");
    dt_prop_u32(&w, "kern.vm_compressor", 2);
    dt_end(&w);

    dt_begin(&w, "product");
    dt_identity(&w, id.product.props, id.product.count, id.product.data);
    dt_begin(&w, "haptics");
    dt_identity(&w, id.haptics.props, id.haptics.count, id.haptics.data);
    dt_end(&w);
    dt_end(&w);

    dt_begin(&w, "buttons");
    dt_prop_u32(&w, "home-button-type", 2);
    dt_prop_u32(&w, "opposed-power-vol-buttons", 1);
    dt_end(&w);

    dt_begin(&w, "options");
    dt_end(&w);

    uint64_t pram_reg[2] = {{ panic_log_base, PANIC_LOG_SIZE }};
    dt_begin(&w, "pram");
    dt_prop(&w, "reg", pram_reg, sizeof(pram_reg));
    dt_end(&w);

    dt_begin(&w, "cpus");
    dt_begin(&w, "cpu0");
    dt_prop_str(&w, "device_type", "cpu");
    dt_prop_str(&w, "state", "running");
    dt_prop_u32(&w, "reg", (uint32_t)kernel_mpidr);
    dt_prop_u32(&w, "cpu-id", 0);
    dt_prop_u64(&w, "timebase-frequency", cntfrq);
    dt_prop_u64(&w, "fixed-frequency", cntfrq);
    if (plat->small_cores & 1u) dt_prop_u32(&w, "small-core", 1);
    dt_end(&w);
    dt_end(&w);

    dt_begin(&w, "arm-io");
    dt_prop_str(&w, "device_type", plat->name);
    dt_prop_u32(&w, "#address-cells", 2);
    dt_prop_u32(&w, "#size-cells", 2);
    dt_prop(&w, "ranges", ranges, sizeof(ranges));
    dt_begin(&w, "gic");
    dt_prop_str(&w, "compatible", "arm,gic-v3");
    {{
        uint64_t gic_reg[4] = {{
            plat->gic_dist - plat->io_base, 0x10000,
            plat->gic_redist - plat->io_base, plat->gic_redist_size ? plat->gic_redist_size : 0x100000
        }};
        dt_prop(&w, "reg", gic_reg, sizeof(gic_reg));
        if (plat->gic_redist_stride)
            dt_prop_u64(&w, "redistributor-stride", plat->gic_redist_stride);
    }}
    dt_end(&w);
    dt_end(&w);

    dt_end(&w);
    if (w.overflow || w.depth != 0) return 1;
    fwrite(buf, 1, (size_t)(w.cur - w.base), stdout);
    return 0;
}}
''')
    run(['clang-18', '-I.', '-std=c11', '-O2', '-Wall', '-Wextra', '-Wno-unused-function', '-Wno-unused-variable', 'emit_adt.c', '-o', 'emit_adt'], cwd=work)
    proc = sp.run([str(work / 'emit_adt')], cwd=work, capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError('emit_adt failed')
    adt = proc.stdout
    if len(adt) == 0:
        raise RuntimeError('empty ADT')
    return adt


def pack_sweetxnu(kernel_bytes: bytes, adt: bytes, cmdline: str, rd_bytes: int = 0):
    segs, entry_va = parse_macho_64(kernel_bytes)
    vm_lo = min(s['vmaddr'] for s in segs)
    if vm_lo < KERNEL_VIRT_BASE + 0x03000000:
        raise ValueError(f'unexpected kernel vm_lo {hex(vm_lo)} < KERNEL_VIRT_BASE+48MiB')
    virt_base = KERNEL_VIRT_BASE
    kernel_end_va = max(s['vmaddr'] + s['vmsize'] for s in segs)
    kernel_end_va = (kernel_end_va + PAGE_16K - 1) & ~(PAGE_16K - 1)

    pa_of_va_base = PHYS_BASE - virt_base
    # Verify every segment and entry_va lands safely inside RAM_LO..RAM_HI and PHYS_BASE..PHYS_BASE+MEM_SIZE
    def check_range(addr, size, label):
        if addr < RAM_LO or addr + size > RAM_HI:
            raise ValueError(f'{label} [{hex(addr)}, {hex(addr+size)}) outside clean RAM [{hex(RAM_LO)}, {hex(RAM_HI)})')
        if addr < PHYS_BASE or addr + size > PHYS_BASE + MEM_SIZE:
            raise ValueError(f'{label} [{hex(addr)}, {hex(addr+size)}) outside kernel RAM [{hex(PHYS_BASE)}, {hex(PHYS_BASE+MEM_SIZE)})')

    for s in segs:
        pa = s['vmaddr'] + pa_of_va_base
        check_range(pa, s['vmsize'], f'segment {s["name"]}')
        if s['filesize'] > s['vmsize']:
            raise ValueError(f'segment {s["name"]} filesize > vmsize')

    entry_pa = entry_va + pa_of_va_base
    check_range(entry_pa, 4, 'entry_va')
    if rd_bytes < 0 or rd_bytes % PAGE or rd_bytes >= FASTBOOT_MAX:
        raise ValueError('RAMDisk must be 4K aligned and fit the pudding download limit')
    rd_pa = kernel_end_va + pa_of_va_base
    adt_pa = rd_pa + ((rd_bytes + PAGE_16K - 1) & -PAGE_16K)
    ba_pa = (adt_pa + len(adt) + PAGE_16K - 1) & ~(PAGE_16K - 1)
    top_pa = ba_pa + PAGE_16K
    check_range(rd_pa, top_pa - rd_pa + (64 << 20), 'RAMDisk+ADT+boot_args+headroom')

    # Build SWEETXNU header (0x2a8 bytes) + seg table (nsegs * 32 bytes) + segment payloads + 8-byte aligned ADT
    hdr_size = 0x2A8 + len(segs) * 32
    body = bytearray()
    seg_entries = []
    for s in segs:
        # Align each segment data offset to 8 bytes for copy64 in loader.c
        pad = (-len(body)) % 8
        body.extend(b'\0' * pad)
        file_off = hdr_size + len(body)
        data = kernel_bytes[s['fileoff']:s['fileoff'] + s['filesize']]
        if len(data) != s['filesize']:
            raise ValueError(f'truncated segment {s["name"]}')
        body.extend(data)
        # Pad to 8 bytes so copy64 never reads past payload end
        body.extend(b'\0' * ((-len(data)) % 8))
        seg_entries.append((s['vmaddr'], s['vmsize'], file_off, s['filesize']))

    pad = (-len(body)) % 8
    body.extend(b'\0' * pad)
    adt_off = hdr_size + len(body)
    body.extend(adt)
    body.extend(b'\0' * ((-len(adt)) % 8))

    cmd_bytes = cmdline.encode('ascii')
    if len(cmd_bytes) >= BOOT_LINE_LENGTH:
        raise ValueError('cmdline too long')
    cmd_padded = cmd_bytes.ljust(BOOT_LINE_LENGTH, b'\0')

    hdr = struct.pack(
        '<8sIIQQQQQQQ608s',
        b'SWEETXNU',
        1,                  # version
        len(segs),          # nsegs
        virt_base,
        entry_va,
        adt_off,
        len(adt),
        kernel_end_va,
        PHYS_BASE,
        MEM_SIZE,
        cmd_padded,
    )
    assert len(hdr) == 0x2A8, f'bad header size {len(hdr)}'
    seg_table = b''.join(struct.pack('<4Q', *e) for e in seg_entries)
    payload = hdr + seg_table + bytes(body)
    meta = {
        'magic': 'SWEETXNU',
        'version': 1,
        'nsegs': len(segs),
        'virt_base': hex(virt_base),
        'entry_va': hex(entry_va),
        'entry_pa': hex(entry_pa),
        'kernel_end_va': hex(kernel_end_va),
        'kernel_end_pa': hex(kernel_end_va + pa_of_va_base),
        'rd_pa': hex(rd_pa) if rd_bytes else None,
        'rd_bytes': rd_bytes,
        'phys_base': hex(PHYS_BASE),
        'mem_size': hex(MEM_SIZE),
        'adt_off': adt_off,
        'adt_size': len(adt),
        'adt_pa': hex(adt_pa),
        'boot_args_pa': hex(ba_pa),
        'top_pa': hex(top_pa),
        'cmdline': cmdline,
        'payload_bytes': len(payload),
        'segments': [
            {'name': s['name'], 'vmaddr': hex(s['vmaddr']), 'vmsize': s['vmsize'], 'filesize': s['filesize']}
            for s in segs
        ],
    }
    return payload, meta


def mkbootimg_v4(kernel_image: bytes, out_img: Path):
    assert kernel_image[56:60] == b'ARM\x64', 'not an arm64 Image'
    img_size = struct.unpack_from('<Q', kernel_image, 16)[0]
    assert img_size >= len(kernel_image), f'image_size {hex(img_size)} < file {len(kernel_image)}'
    hdr = struct.pack('<8sIIII4II1536sI', b'ANDROID!', len(kernel_image), 0, 0, 1584, 0, 0, 0, 0, 4, b'', 0)
    assert len(hdr) == 1584
    pad = lambda b: b + b'\0' * (-len(b) % PAGE)
    out_img.write_bytes(pad(hdr) + pad(kernel_image))
    return img_size


def check_no_abs_relocs(obj: Path):
    out = run(['llvm-readelf-18', '-r', str(obj)]) if shutil.which('llvm-readelf-18') else run(['llvm-readelf', '-r', str(obj)])
    if 'R_AARCH64_ABS' in out:
        raise RuntimeError(f'Absolute relocation found in {obj}')


def build_hello(work: Path, out_img: Path):
    src = DATA_A_LIVE / 'shim/hello'
    flags = [
        '--target=aarch64-none-elf', '-O2', '-ffreestanding', '-fno-builtin', '-nostdlib', '-fno-pic',
        '-fno-stack-protector', '-mgeneral-regs-only', '-mstrict-align', '-Wall', '-Wextra', '-Werror',
    ]
    run(['clang-18', *flags, '-c', str(src / 'start.S'), '-o', str(work / 'hello_start.o')])
    run(['clang-18', *flags, '-c', str(src / 'hello.c'), '-o', str(work / 'hello.o')])
    check_no_abs_relocs(work / 'hello.o')
    run(['ld.lld', '-T', str(src / 'hello.ld'), '--build-id=none', str(work / 'hello_start.o'), str(work / 'hello.o'), '-o', str(work / 'hello.elf')])
    run(['llvm-objcopy', '-O', 'binary', str(work / 'hello.elf'), str(work / 'hello.Image')])
    image = (work / 'hello.Image').read_bytes()
    img_size = mkbootimg_v4(image, out_img)
    return {'image_bytes': len(image), 'header_image_size': img_size, 'boot_img_bytes': out_img.stat().st_size, 'sha256': sha(out_img)}


def build_loader(work: Path, payload: bytes, out_img: Path, ramdisk_path: Path = None, *, md0_bytes=0):
    src = DATA_A_LIVE / 'shim/loader'
    pl_file = work / 'payload.bin'
    pl_file.write_bytes(payload)
    logo_file = work / 'logo.bin'
    logo_file.write_bytes(b'')
    flags = [
        '--target=aarch64-none-elf', '-O2', '-ffreestanding', '-fno-builtin', '-nostdlib', '-fno-pic',
        '-fno-stack-protector', '-mgeneral-regs-only', '-mstrict-align', '-Wall', '-Wextra', '-Werror',
    ]
    run(['clang-18', *flags, '-c', str(src / 'start.S'), '-o', str(work / 'loader_start.o')])
    run(['clang-18', *flags, f'-DPAYLOAD="{pl_file}"', '-c', str(src / 'payload.S'), '-o', str(work / 'payload.o')])
    run(['clang-18', *flags, f'-DLOGO="{logo_file}"', '-c', str(src / 'logo.S'), '-o', str(work / 'logo.o')])
    if md0_bytes:
        if not ramdisk_path or md0_bytes <= 0 or md0_bytes % PAGE_16K or md0_bytes >= ramdisk_path.stat().st_size:
            raise ValueError('invalid md0/md1 split')
        flags.append(f'-DPUD_MD0_BYTES={md0_bytes}ULL')
    run(['clang-18', *flags, f'-I{HERE}', '-c', str(HERE / 'pudding_loader.c'), '-o', str(work / 'loader.o')])
    check_no_abs_relocs(work / 'loader.o')
    run([
        'ld.lld', '-T', str(src / 'loader.ld'), '--build-id=none',
        str(work / 'loader_start.o'), str(work / 'loader.o'), str(work / 'logo.o'), str(work / 'payload.o'),
        '-o', str(work / 'loader.elf'),
    ])
    run(['llvm-objcopy', '-O', 'binary', str(work / 'loader.elf'), str(work / 'loader.Image')])
    image = bytearray((work / 'loader.Image').read_bytes())
    off = image.find(payload[:64])
    if off <= 0 or off % 4096 != 0 or bytes(image[off:off + len(payload)]) != payload:
        raise RuntimeError(f'Payload not cleanly embedded at 4K-aligned offset (got {off})')
    if ramdisk_path is None:
        img_size = mkbootimg_v4(image, out_img)
        return {
            'image_bytes': len(image),
            'header_image_size': img_size,
            'payload_offset_in_image': hex(off),
            'boot_img_bytes': out_img.stat().st_size,
            'sha256': sha(out_img),
        }
    # Large root volumes are appended outside ld.lld so memory use stays small.
    small_bytes = len(image)
    pad = (-small_bytes) % 4096
    rd_off = small_bytes + pad
    rd_bytes = ramdisk_path.stat().st_size
    total_bytes = rd_off + rd_bytes
    if not rd_bytes or rd_bytes % PAGE or total_bytes + PAGE > FASTBOOT_MAX:
        raise ValueError('invalid or oversized RAMDisk boot image for pudding')
    if pad:
        image += b'\0' * pad
    struct.pack_into('<Q', image, 16, total_bytes)  # ARM64 Image image_size covers ramdisk
    hdr = struct.pack('<8sIIII4II1536sI', b'ANDROID!', total_bytes, 0, 0, 1584, 0, 0, 0, 0, 4, b'', 0)
    pad_page = lambda b: b + b'\0' * (-len(b) % PAGE)
    with open(out_img, 'wb') as out:
        out.write(pad_page(hdr))
        out.write(image)
        with open(ramdisk_path, 'rb') as src:
            while True:
                chunk = src.read(16 << 20)
                if not chunk:
                    break
                out.write(chunk)
        rem = (-total_bytes) % PAGE
        if rem:
            out.write(b'\0' * rem)
    return {
        'small_loader_image_bytes': small_bytes,
        'image_bytes': total_bytes,
        'header_image_size': total_bytes,
        'payload_offset_in_image': hex(off),
        'ramdisk_appended_at': hex(rd_off),
        'ramdisk_bytes': rd_bytes,
        'boot_img_bytes': out_img.stat().st_size,
        'sha256': sha(out_img),
    }


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--ramdisk', type=Path, default=None, help='append a root APFS image as /dev/md0 RAMDisk')
    args = parser.parse_args()
    kernel_path, kernel_sha = latest_ram_console_kernel()
    kernel_bytes = kernel_path.read_bytes()
    with tempfile.TemporaryDirectory(prefix='pudding-ram-boot-') as td:
        work = Path(td)
        hello_img = OUT / 'pudding-hello-boot.img'
        hello_meta = build_hello(work, hello_img)
        with_rd = args.ramdisk is not None
        adt = emit_pudding_adt(work, with_rd)
        cmdline = DEFAULT_CMDLINE + (' rd=md0' if with_rd else '')
        payload, payload_meta = pack_sweetxnu(kernel_bytes, adt, cmdline, args.ramdisk.stat().st_size if with_rd else 0)
        pl_out = OUT / ('pudding-sweetxnu-rd.bin' if with_rd else 'pudding-sweetxnu.bin')
        pl_out.write_bytes(payload)
        xnu_img = OUT / ('pudding-xnu-rd-boot.img' if with_rd else 'pudding-xnu-ram-boot.img')
        loader_meta = build_loader(work, payload, xnu_img, args.ramdisk)

    status = {
        'scope': 'Offline PC build of fastboot RAM boot images reusing data-a-live shim/hello + shim/loader and ios-hyper pudding ADT. Not flashed or booted on phone.',
        'data_a_live_commit': '7c779bd99b918c1820235442a41fec0c000afb60',
        'ios_hyper_commit': REV,
        'kernel_file': kernel_path.name,
        'kernel_sha256': kernel_sha,
        'adt_sha256': hashlib.sha256(adt).hexdigest(),
        'hello_boot_img': hello_meta,
        'sweetxnu_payload': payload_meta,
        'sweetxnu_payload_sha256': sha(pl_out),
        'xnu_ram_boot_img': loader_meta,
        'ramdisk_source': str(args.ramdisk) if with_rd else None,
        'phone_booted': False,
        'android_slot_b_untouched': True,
    }
    status_name = 'ram-boot-rd-status.json' if with_rd else 'ram-boot-status.json'
    (OUT / status_name).write_text(json.dumps(status, indent=2) + '\n')
    print('OK: built pudding-hello-boot.img', hello_meta['boot_img_bytes'], 'bytes', hello_meta['sha256'][:16])
    print('OK: built', pl_out.name, len(payload), 'bytes', status['sweetxnu_payload_sha256'][:16])
    print('OK: built', xnu_img.name, loader_meta['boot_img_bytes'], 'bytes', loader_meta['sha256'][:16])


if __name__ == '__main__':
    main()
