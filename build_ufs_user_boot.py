"""Build a RAM-only fastboot boot image for Xiaomi 17 (pudding) mounting 24C69 from a pinned UFS file.

Uses:
  - Read-only sweet_ufs root kernel from out/kernel-ufs-root.json
  - Verified /hakios md1 ramdisk from out/user-v6.json
  - Pinfile extents JSON written into /chosen/fuxi-root-extents + /chosen/fuxi-root-blocks
  - /sweet-ufs node pointing to SM8850 ufshc@0x01d84000 (size 0x3000)
  - cmdline with rd=ufsroot0 ufsroot=userdata launchd_unsecure_cache=1

Run in WSL2 Ubuntu-24.04:
  python3 -B build_ufs_user_boot.py --extents out/ios27_system_extents.json
"""
import argparse
import json
from pathlib import Path
import struct
import subprocess as sp
import tempfile

import build_ram_boot as b
from build_probe import OUT, require
from build_user_boot import guest_properties
from ramroot.ramroot import digest

UFS_BASE = 0x01D84000
UFS_SIZE = 0x3000


def parse_extents_json(path: Path):
    table = json.loads(path.read_text())
    root_bytes = int(table['size'])
    require(root_bytes > 0 and root_bytes % 4096 == 0, f'root_bytes not 4K aligned: {root_bytes}')
    pos = 0
    words = []
    for entry in table['extents']:
        logical, physical, length = int(entry[0]), int(entry[1]), int(entry[2])
        require(logical == pos, f'non-contiguous extent at {logical} != {pos}')
        require(physical % 4096 == 0 and length % 4096 == 0 and length > 0, 'unaligned extent')
        words.extend([logical // 4096, physical // 4096, length // 4096])
        pos += length
    require(pos >= root_bytes, f'extents cover {pos} < {root_bytes}')
    ext_blob = struct.pack(f'<{len(words)}Q', *words)
    blk_blob = struct.pack('<Q', root_bytes // 4096)
    return ext_blob, blk_blob, root_bytes, len(table['extents'])


def emit_pudding_ufs_adt(work: Path, ext_blob: bytes, blk_blob: bytes) -> bytes:
    """Emit Pudding ADT with RAMDisk/RAMDisk1, /chosen/fuxi-root-*, and /sweet-ufs."""
    (work / 'src').mkdir(parents=True, exist_ok=True)
    for rel in ('efi.h', 'mkidentity.py', 'src/conventions.h', 'src/devicetree.c',
                'src/identity_given.c', 'src/nvram.c', 'src/unit.c', 'src/platform.h'):
        (work / rel).write_bytes(b.upstream(rel))
    (work / 'platforms.h').write_bytes((OUT / 'platforms.h').read_bytes())
    id_h = b.run(['python3', '-I', '-B', 'mkidentity.py', '--placeholder'], cwd=work)
    (work / 'identity.h').write_text(id_h + '\n')

    (work / 'extents.bin').write_bytes(ext_blob)
    (work / 'blocks.bin').write_bytes(blk_blob)

    ext_c = ', '.join(str(x) for x in ext_blob)
    blk_c = ', '.join(str(x) for x in blk_blob)

    emitter = work / 'emit_adt_ufs.c'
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

static const uint8_t fuxi_extents[] = {{ {ext_c} }};
static const uint8_t fuxi_blocks[] = {{ {blk_c} }};

int main(void) {{
    const struct platform *plat = &platform_pudding;
    uint64_t phys_base = {b.PHYS_BASE}ULL;
    uint64_t win_size = {b.WIN_SIZE}ULL;
    uint64_t panic_log_base = phys_base + win_size - PANIC_LOG_RESERVE;
    uint64_t cntfrq = {b.CNTFRQ_HZ}ULL;
    uint64_t kernel_mpidr = plat_core_mpidr(plat, 0);
    uint64_t ranges[3] = {{ 0, plat->io_base, plat->io_size }};
    uint8_t seed[256];
    memset(seed, 0x5a, sizeof(seed));
    struct unit_identity unit;
    unit_from_seed(0x50554444494E4701ULL, &unit);
    struct identity_view id;
    identity_choose(NULL, 0, &id);

    static _Alignas(8) uint8_t buf[262144];
    struct dt_writer w = {{ .base = buf, .cur = buf, .end = buf + sizeof(buf), .depth = 0 }};

    dt_begin(&w, "device-tree");
    dt_identity(&w, id.root.props, id.root.count, id.root.data);
    dt_prop_str(&w, "platform-name", "t8030");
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
    dt_prop_u32(&w, "display-scale", 3);
    {{ uint32_t sz[2] = {{ 1206, 2622 }}; dt_prop(&w, "display-size", sz, sizeof(sz)); }}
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
    dt_prop(&w, "fuxi-root-extents", fuxi_extents, sizeof(fuxi_extents));
    dt_prop(&w, "fuxi-root-blocks", fuxi_blocks, sizeof(fuxi_blocks));
    dt_begin(&w, "memory-map");
    static uint64_t rd_placeholder[2] = {{ 0, 0 }};
    dt_prop(&w, "RAMDisk", rd_placeholder, sizeof(rd_placeholder));
    dt_prop(&w, "RAMDisk1", rd_placeholder, sizeof(rd_placeholder));
    dt_end(&w);
    dt_end(&w);

    dt_begin(&w, "sweet-ufs");
    dt_prop_str(&w, "compatible", "qcom,ufshc");
    {{ uint64_t ufs_reg[2] = {{ {UFS_BASE}ULL, {UFS_SIZE}ULL }}; dt_prop(&w, "reg", ufs_reg, sizeof(ufs_reg)); }}
    dt_end(&w);

    dt_begin(&w, "defaults");
    dt_prop_u32(&w, "kern.vm_compressor", 2);
    dt_end(&w);

    dt_begin(&w, "product");
    dt_prop_str(&w, "product-name", "iPhone");
    dt_prop_str(&w, "product-description", "iPhone");
    dt_prop_u32(&w, "artwork-device-subtype", 2622);
    dt_prop_u32(&w, "artwork-scale-factor", 3);
    dt_begin(&w, "haptics");
    dt_prop_u32(&w, "closed-loop", 1);
    dt_end(&w);
    dt_begin(&w, "camera");
    dt_prop_u32(&w, "flash", 1);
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
    for (int i = 0; i < plat->cores; i++) {{
        char name[5] = {{ 'c', 'p', 'u', (char)('0' + i), 0 }};
        uint64_t mpidr = plat_core_mpidr(plat, i);
        dt_begin(&w, name);
        dt_prop_str(&w, "device_type", "cpu");
        dt_prop_str(&w, "state", i == 0 ? "running" : "waiting");
        dt_prop_u32(&w, "reg", (uint32_t)mpidr);
        dt_prop_u32(&w, "cpu-id", (uint32_t)i);
        dt_prop_u64(&w, "timebase-frequency", cntfrq);
        dt_prop_u64(&w, "fixed-frequency", cntfrq);
        dt_prop_u64(&w, "clock-frequency", 1800000000ULL);
        dt_prop_u64(&w, "bus-frequency", 100000000ULL);
        dt_prop_u64(&w, "memory-frequency", 100000000ULL);
        dt_prop_u64(&w, "peripheral-frequency", 24000000ULL);
        if (plat->small_cores & (1u << (i & 31))) dt_prop_u32(&w, "small-core", 1);
        dt_end(&w);
    }}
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
    b.run(['clang-18', '-I.', '-std=c11', '-O2', '-Wall', '-Wextra', '-Wno-unused-function', '-Wno-unused-variable', 'emit_adt_ufs.c', '-o', 'emit_adt_ufs'], cwd=work)
    proc = sp.run([str(work / 'emit_adt_ufs')], cwd=work, capture_output=True)
    require(proc.returncode == 0 and len(proc.stdout) > 0, 'emit_adt_ufs failed')
    return proc.stdout


def apply_guest_properties(adt: bytes):
    """Inject non-Exclave guest board descriptors (N104AP / iPhone12,1) so iOS 27.3 SpringBoard
    skips ExclaveOS secure-indicator lookup (CASecureIndicatorLayerInvalidName) and draws its first frame."""
    import importlib.util
    spec = importlib.util.spec_from_file_location('board_reader', b.HYPER / 'arch/arm64/boot/mkidentity.py')
    reader = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reader)
    props = {
        'compatible': b'N104AP\0iPhone12,1\0AppleARM\0',
        'model': b'iPhone12,1\0',
        'target-type': b'N104\0',
        'target-sub-type': b'N104AP\0',
    }
    (old, children), end = reader.parse(adt)
    require(end == len(adt) and not set(props).intersection(dict(old)), 'unexpected baseline ADT')
    stub = struct.pack('<32sI', b'hakios-placeholder', 0)
    require(old[1] == ('hakios-placeholder', b'') and adt[56:92] == stub, 'unexpected root placeholder')
    fields = b''.join(struct.pack('<32sI', k.encode(), len(v)) + v + b'\0' * (-len(v) % 4) for k, v in props.items())
    result = struct.pack('<I', len(old) - 1 + len(props)) + adt[4:56] + fields + adt[92:]
    (new, newchildren), end = reader.parse(result)
    require(end == len(result) and children == newchildren and new == old[:1] + list(props.items()) + old[2:], 'ADT roundtrip')
    return result, {
        'source': 'non-exclave-n104ap-for-24c69',
        'compatible': ['N104AP', 'iPhone12,1', 'AppleARM'],
        'model': 'iPhone12,1',
        'target': 'N104',
    }


def build_ufs_loader(work: Path, payload: bytes, out_img: Path, ramdisk_path: Path, *, md0_bytes: int, diag_wifi: bool = False):
    """Same as build_ram_boot.build_loader, but pins diagnostic lines in green."""
    src_dir = b.DATA_A_LIVE / 'shim/loader'
    pl_file = work / 'payload.bin'
    pl_file.write_bytes(payload)
    logo_file = work / 'logo.bin'
    logo_file.write_bytes(b'')
    ldr_src = (b.HERE / 'pudding_loader.c').read_text()
    fn_start = ldr_src.index('static int diagnostic_line(')
    fn_end = ldr_src.index('\nstatic void print_ram_log(', fn_start)
    if diag_wifi:
        new_fn = '''static int diagnostic_line(const volatile unsigned char *s, uint64_t len)
{
	if (len < 4) return 0;
	if (!log_has(s,len,"nw: pk:")) return 0;
	if (log_has(s,len,"WMI dual") || log_has(s,len,"WMI INIT dual") ||
	    log_has(s,len,"WMI ch ") || log_has(s,len,"WMI passive scan") ||
	    log_has(s,len,"scan heard") || log_has(s,len,"board file") ||
	    log_has(s,len,"join") || log_has(s,len,"failed")) return 1;
	return 0;
}
'''
    else:
        new_fn = '''static int diagnostic_line(const volatile unsigned char *s, uint64_t len)
{
	if (len < 4) return 0;
	if (log_has(s,len,"not implemented") || log_has(s,len,"opened by") || log_has(s,len,"asked of object")) return 0;
	if (log_has(s,len,"adsp: spk:") || log_has(s,len,"adsp: attempt") || log_has(s,len,"adsp: 7:") ||
	    log_has(s,len,"adsp: 11:") || log_has(s,len,"adsp: THE ") || log_has(s,len,"adsp: the audio DSP is off") ||
	    log_has(s,len,"hakios-audio:") || log_has(s,len,"cs35l43:") || log_has(s,len,"hakios: audio:") ||
	    log_has(s,len,"DID NOT")) return 1;
	return 0;
}
'''
    ldr_c = work / 'pudding_loader_ufs.c'
    ldr_c.write_text(ldr_src[:fn_start] + new_fn + ldr_src[fn_end:])
    flags = [
        '--target=aarch64-none-elf', '-O2', '-ffreestanding', '-fno-builtin', '-nostdlib', '-fno-pic',
        '-fno-stack-protector', '-mgeneral-regs-only', '-mstrict-align', '-Wall', '-Wextra', '-Werror',
    ]
    b.run(['clang-18', *flags, '-c', str(src_dir / 'start.S'), '-o', str(work / 'loader_start.o')])
    b.run(['clang-18', *flags, f'-DPAYLOAD="{pl_file}"', '-c', str(src_dir / 'payload.S'), '-o', str(work / 'payload.o')])
    b.run(['clang-18', *flags, f'-DLOGO="{logo_file}"', '-c', str(src_dir / 'logo.S'), '-o', str(work / 'logo.o')])
    if not ramdisk_path or md0_bytes <= 0 or md0_bytes % b.PAGE_16K or md0_bytes >= ramdisk_path.stat().st_size:
        raise ValueError('invalid md0/md1 split')
    flags.append(f'-DPUD_MD0_BYTES={md0_bytes}ULL')
    b.run(['clang-18', *flags, f'-I{b.HERE}', '-c', str(ldr_c), '-o', str(work / 'loader.o')])
    b.check_no_abs_relocs(work / 'loader.o')
    b.run([
        'ld.lld', '-T', str(src_dir / 'loader.ld'), '--build-id=none',
        str(work / 'loader_start.o'), str(work / 'loader.o'), str(work / 'logo.o'), str(work / 'payload.o'),
        '-o', str(work / 'loader.elf'),
    ])
    b.run(['llvm-objcopy', '-O', 'binary', str(work / 'loader.elf'), str(work / 'loader.Image')])
    image = bytearray((work / 'loader.Image').read_bytes())
    off = image.find(payload[:64])
    if off <= 0 or off % 4096 != 0 or bytes(image[off:off + len(payload)]) != payload:
        raise RuntimeError(f'Payload not cleanly embedded at 4K-aligned offset (got {off})')
    small_bytes = len(image)
    pad = (-small_bytes) % 4096
    rd_off = small_bytes + pad
    rd_bytes = ramdisk_path.stat().st_size
    total_bytes = rd_off + rd_bytes
    if not rd_bytes or rd_bytes % b.PAGE or total_bytes + b.PAGE > b.FASTBOOT_MAX:
        raise ValueError('invalid or oversized RAMDisk boot image for pudding')
    if pad:
        image += b'\0' * pad
    struct.pack_into('<Q', image, 16, total_bytes)
    hdr = struct.pack('<8sIIII4II1536sI', b'ANDROID!', total_bytes, 0, 0, 1584, 0, 0, 0, 0, 4, b'', 0)
    pad_page = lambda x: x + b'\0' * (-len(x) % b.PAGE)
    with open(out_img, 'wb') as out:
        out.write(pad_page(hdr))
        out.write(image)
        with open(ramdisk_path, 'rb') as src:
            while True:
                chunk = src.read(16 << 20)
                if not chunk:
                    break
                out.write(chunk)
        rem = (-total_bytes) % b.PAGE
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
        'sha256': b.sha(out_img),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--extents', required=True, type=Path, help='pinfile extents JSON for system27-min.apfs')
    ap.add_argument('--extra-args', default='', help='optional extra boot-args')
    ap.add_argument('--metal-gpu', action='store_true', help='use native A8XX Metal /hakios md1 and boot with gpu=1 metal=1')
    ap.add_argument('--m2v-gpu', action='store_true', help='use Turnip + metal2vulkan /hakios md1 and boot with gpu=1 metal=1 metal_m2v=1')
    ap.add_argument('--diag-desktop-audio', action='store_true', help='use ADSP md1 with gpu=0 and 60s clean blue-screen return to inspect desktop audio logs')
    ap.add_argument('--diag-wifi', action='store_true', help='pin apple80211/pk/peach/nw/pcie logs on blue screen for Wi-Fi join/5GHz diagnostics')
    ap.add_argument('--no-fb-direct', action='store_true', help='disable fb_direct=1 MDP SMMU direct scanout for video-mode panel stability testing')
    ap.add_argument('--return-after', type=int, default=0, help='optional loader_return_after seconds (0 = stay in iOS)')
    args = ap.parse_args()

    meta = json.loads((OUT / 'kernel-ufs-root.json').read_text())
    require(meta.get('phase') == 'linked_ufs_root_ro', 'run pudding_ufs_root.py first')
    trial_ufs = Path(meta.get('trial', '')) / 'xnu/bsd/dev/sweet_ufs.c'
    if trial_ufs.is_file():
        (OUT / 'sweet_ufs_compiled.c').write_bytes(trial_ufs.read_bytes())
    kernel = (OUT / meta['kernel_out']).read_bytes()
    require(digest(kernel) == meta['kernel']['sha256'], 'kernel hash mismatch')

    root26_m2v_adsp = Path('/opt/work/ios27_mi17/ios27/root26-darwin-24c69-m2v-adsp.apfs')
    root26_m2v = Path('/opt/work/ios27_mi17/ios27/root26-darwin-24c69-m2v.apfs')
    root26_metal = Path('/opt/work/ios27_mi17/ios27/root26-darwin-24c69-metal-v3.apfs')
    root26_keep = Path('/opt/work/ios27_mi17/ios27/root26-darwin-24c69-keepawake.apfs')
    root26_diag2 = Path('/opt/work/ios27_mi17/ios27/root26-darwin-24c69-diag2.apfs')
    root26_diag = Path('/opt/work/ios27_mi17/ios27/root26-darwin-24c69-diag.apfs')
    root26_24c69 = Path('/opt/work/ios27_mi17/ios27/root26-darwin-24c69.apfs')
    if args.m2v_gpu or args.diag_desktop_audio:
        root26 = root26_m2v_adsp if root26_m2v_adsp.is_file() else root26_m2v
        require(root26.is_file(), f'missing {root26}: run build_24c69_m2v_turnip.sh first')
    elif args.metal_gpu:
        require(root26_metal.is_file(), f'missing {root26_metal}: run build_24c69_native_metal.sh first')
        root26 = root26_metal
    else:
        root26 = next((p for p in (root26_keep, root26_diag2, root26_diag, root26_24c69) if p.is_file()), Path('/opt/work/ios27_mi17/ios27/root26-darwin.apfs'))
    if root26.is_file():
        md1 = root26.read_bytes()
        require(len(md1) > 0 and len(md1) % b.PAGE == 0, 'invalid root26-darwin.apfs size')
        print('Using full /hakios md1:', root26, len(md1), 'bytes')
    else:
        old = json.loads((OUT / 'user-v6.json').read_text())
        md1 = (OUT / old['file']).read_bytes()[-old['md1']['size']:]
        require(digest(md1) == old['md1']['sha256'], 'v6 md1 hash mismatch')

    ext_blob, blk_blob, root_bytes, num_extents = parse_extents_json(args.extents)
    md0_stub = bytes(b.PAGE_16K)  # 16K dummy md0 so md1 stays at RAMDisk1 (/hakios)

    # 8 cores + SCMI 3.03 GHz (scmi_perf=2), 3x (1206x2622, island=2622), Synaptics S3910P touch + PMK8850/TLMM buttons.
    if args.diag_desktop_audio:
        fb_direct = 0
        gpu_flags = (
            'gpu=0 backlight=2 backlight_dma=1 vbat=1 torch=3 '
            'park_small=0 adsp=1 spk=1 adsp_wait=10 adsp_apr_wait=10'
        )
    elif args.m2v_gpu:
        fb_direct = 0 if args.no_fb_direct else 1
        gpu_flags = (
            'gpu=1 metal=1 metal_m2v=1 fb_double=1 backlight=2 backlight_dma=1 vbat=1 torch=3 '
            'park_small=0 gpu8_speed=10 adsp=1 spk=1 adsp_wait=10 adsp_apr_wait=10 nw=1 nw_pk=1 nw_pk_cc=0 m2v_tele=0 m2v_block=16 m2v_pools=96'
        )
    elif args.metal_gpu:
        fb_direct = 0
        gpu_flags = 'gpu=1 metal=1 gpu_cached=1 fbfetch_prim=3 metal_profile=1 fd_debug=noubwc,nobin,nolrz,notile'
    else:
        fb_direct = 0
        gpu_flags = 'gpu=0'
    cmd = f'debug=0x8 fb_direct={fb_direct} cpus=8 {gpu_flags} buttons=1 touchscreen=1 scmi_perf=2 island=2622 loader_return_after={args.return_after} rd=ufsroot0 ufsroot=userdata launchd_unsecure_cache=1'
    if args.extra_args.strip():
        cmd += ' ' + args.extra_args.strip()

    out_img = OUT / 'pudding-ufs-user-boot.img'
    with tempfile.TemporaryDirectory(prefix='pud-ufs-boot-') as td:
        work = Path(td)
        adt_raw = emit_pudding_ufs_adt(work, ext_blob, blk_blob)
        adt, board = apply_guest_properties(adt_raw)
        pair = work / 'pair.bin'
        pair.write_bytes(md0_stub + md1)
        payload, layout = b.pack_sweetxnu(kernel, adt, cmd, pair.stat().st_size)
        image = build_ufs_loader(work, payload, out_img, pair, md0_bytes=len(md0_stub), diag_wifi=args.diag_wifi)

    receipt = {
        'scope': 'Pudding 24C69 read-only UFS pinned-file root boot image',
        'kernel_out': meta['kernel_out'],
        'kernel_sha256': meta['kernel']['sha256'],
        'cmd': cmd,
        'root_bytes': root_bytes,
        'num_extents': num_extents,
        'board': board,
        'image': image,
        'layout': layout,
        'file': out_img.name,
    }
    (OUT / 'pudding-ufs-user-boot.json').write_text(json.dumps(receipt, indent=2) + '\n')
    print('READY:', out_img, out_img.stat().st_size, 'bytes')
    print('CMD:', cmd)


if __name__ == '__main__':
    main()
