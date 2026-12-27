"""Build a strictly read-only sweet_ufs root-capable XNU-12377 kernel for Xiaomi 17 (pudding).

Does not modify any existing baseline scripts or receipts.
Applies data-a-live 0028 (sweet_ufs) + 0034 (DMA > 4G, read-only portion) + 0088 (fuxi-root-extents)
in a fresh trial tree, never applies 0030 (write support), and enforces TEST UNIT READY / READ(10) only.

Run in WSL2 Ubuntu-24.04:
  python3 -B pudding_ufs_root.py
"""
import argparse
import json
from pathlib import Path
import shutil
import subprocess as sp
import time

import kernel_trial as kt
from build_probe import HERE, OUT, require
from kernel_inputs import SDK, report, sha
from kernel_host import paths, build_env, limited
from pudding_ufs import PATCHES, board, DRIVER, IO

RECEIPT = OUT / 'kernel-ufs-root.json'
RO_GUARD_V = 24


def install_ufs_root(xnu: Path):
    import re
    dt = board()
    p28 = PATCHES / '0028-sweet-ufs-root-device.patch'
    require(p28.is_file(), 'missing 0028 patch in data-a-live')

    # Apply 0028 in full (adds bsd/dev/sweet_ufs.c, bsd/conf/files, IOKitBSDInit.cpp hook).
    p28_data = p28.read_bytes()
    for opts in [['--check'], []]:
        sp.run(['git', 'apply', '--whitespace=nowarn', *opts, '-'], input=p28_data, cwd=xnu, check=True)

    # Apply all subsequent patches up through 0088 that touch bsd/dev/sweet_ufs.c
    # (only the bsd/dev/sweet_ufs.c hunks) so 0088-fuxi-extent-root.patch applies cleanly,
    # then hard-lock the driver to strictly read-only below.
    applied_extra = []
    for p in sorted(PATCHES.glob('0*.patch')):
        m = re.match(r'^(\d{4})-', p.name)
        if not m:
            continue
        num = int(m.group(1))
        if num <= 28 or num > 122:
            continue
        data = p.read_bytes()
        if b'bsd/dev/sweet_ufs.c' not in data:
            continue
        for opts in [['--check'], []]:
            sp.run(
                ['git', 'apply', '--include=bsd/dev/sweet_ufs.c', '--whitespace=nowarn', *opts, '-'],
                input=data,
                cwd=xnu,
                check=True,
            )
        applied_extra.append({'name': p.name, 'sha256': sha(p)})
        print('  applied sweet_ufs.c hunks from', p.name, flush=True)

    require(any(x['name'].startswith('0088-') for x in applied_extra), '0088-fuxi-extent-root.patch was not applied')

    # Unwrap ARM64_BOARD_CONFIG_SWEET guard in IOKitBSDInit.cpp so rd=ufsroot0 works on pudding.
    io_path = xnu / IO
    io = io_path.read_text()
    guard = '#if defined(ARM64_BOARD_CONFIG_SWEET)'
    require(io.count(guard) >= 1, 'missing ARM64_BOARD_CONFIG_SWEET guard in IOKitBSDInit.cpp')
    idx = io.index(guard)
    end_idx = io.index('#endif', idx)
    io = io[:idx] + io[idx + len(guard):end_idx] + io[end_idx + len('#endif'):]
    io_path.write_text(io)

    # Unwrap guard in bsd/dev/sweet_ufs.c and apply XNU-12377 compatibility + strict read-only lock.
    drv_path = xnu / DRIVER
    src = drv_path.read_text()
    if '#if defined(ARM64_BOARD_CONFIG_SWEET)' in src:
        s0 = src.index('#include <sys/param.h>')
        s1 = src.rindex('#endif')
        src = src[s0:s1]

    if '#include <vm/vm_kern_xnu.h>' not in src:
        src = src.replace('#include <vm/vm_kern.h>', '#include <vm/vm_kern.h>\n#include <vm/vm_kern_xnu.h>', 1)
    src = src.replace('KMA_PERMANENT', 'KMA_KOBJECT')
    src = src.replace('0640,', '0400,')
    src = src.replace('"pandora"', '"pudding"')
    src = src.replace('PE_parse_boot_argn("ufsrw", &rw, sizeof(rw));', 'rw = 0;')
    src = re.sub(r'PE_parse_boot_argn\("ufsrw",\s*&[A-Za-z0-9_]+,\s*sizeof\([^)]+\)\)', '0', src)
    src = src.replace('if (((su.dma_pa', 'if (su.dma_pa > (1ull << 36) - DMA_SIZE) { return ENXIO; }\n\tif (((su.dma_pa')

    # Strip optional Sweet/Fuxi peripheral hooks not built on pudding.
    hooks_pat = r'(?:sweet_keys_init|sweet_sample_start|sweet_touch_init|sweet_usb_probe|fuxi_touch_init|fuxi_keys_init|fuxi_wlan_init)'
    src = re.sub(r'extern\s+[^;]*\b' + hooks_pat + r'\s*\([^;]*\)\s*;', '', src)
    src = re.sub(r'\b' + hooks_pat + r'\s*\([^;{}]*\)', '((void)0)', src)

    ro_guard = '''/* Strictly read-only: permit only non-write SCSI commands (TUR, REQUEST SENSE, INQUIRY, START STOP UNIT, READ CAPACITY, READ10). */
\tif (!((cdb_len == 6 && (cdb[0] == 0x00 || cdb[0] == 0x1b) && !len) ||
\t    (cdb_len == 6 && (cdb[0] == 0x03 || cdb[0] == 0x12) && len <= BOUNCE_SIZE) ||
\t    (cdb_len == 10 && cdb[0] == 0x25 && len <= BOUNCE_SIZE) ||
\t    (cdb_len == 10 && cdb[0] == 0x28 && len && len <= BOUNCE_SIZE &&
\t    len == ((uint32_t)cdb[7] * 256 + cdb[8]) * UFS_BLOCK))) {
\t\tprintf("sweet_ufs: RO blocked cdb[0]=0x%02x cdb_len=%zu len=%zu\\n", cdb[0], (size_t)cdb_len, (size_t)len);
\t\treturn EROFS;
\t}'''
    if 'assert(len <= BOUNCE_SIZE);' in src:
        src = src.replace('assert(len <= BOUNCE_SIZE);', ro_guard, 1)
    else:
        # Fallback: inject right at the start of the SCSI command helper taking (cdb, cdb_len, ..., len).
        pat = re.compile(r'(const uint8_t \*cdb,\s*(?:size_t|uint32_t|int|unsigned)\s+cdb_len[^\n{]*\)\s*\{)')
        src, nsub = pat.subn(r'\1\n\t' + ro_guard, src, count=1)
        require(nsub == 1, 'could not locate SCSI command helper to inject read-only guard')

    require('return EROFS;' in src and '0x28' in src, 'read-only guard missing in sweet_ufs.c')
    header = '/* Pudding UFS read-only root (0028..0122, FUXI+PANDORA enabled, write hard-blocked, v5). */\n#define FUXI 1\n#define PANDORA 1\n'
    drv_path.write_text(header + src)

    # Allow mounting unsealed read-only ufsroot0 APFS without SSV rootvp panic (bsd_init.c:952).
    bsd_init_path = xnu / 'bsd/kern/bsd_init.c'
    bsd_init_src = bsd_init_path.read_text()
    auth_panic = 'panic("rootvp not authenticated after mounting")'
    require(auth_panic in bsd_init_src, 'missing rootvp auth panic in bsd/kern/bsd_init.c')
    bsd_init_src = bsd_init_src.replace(
        auth_panic,
        'printf("pudding: bypassing rootvp auth for read-only ufsroot0\\n")',
        1,
    )
    bsd_init_path.write_text(bsd_init_src)
    return {
        'dtb': dt,
        'p28': sha(p28),
        'extra_patches': applied_extra,
        'read_only': True,
        'ro_guard_v': RO_GUARD_V,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--jobs', type=int, default=3, choices=range(1, 5))
    ap.add_argument('--force', action='store_true', help='rebuild even if kernel-ufs-root.json exists')
    args = ap.parse_args()

    if RECEIPT.is_file() and not args.force:
        existing = json.loads(RECEIPT.read_text())
        kfile = OUT / existing.get('kernel_out', '')
        if (kfile.is_file() and sha(kfile) == existing['kernel']['sha256']
                and existing.get('ufs_root', {}).get('ro_guard_v') == RO_GUARD_V):
            print('Already built:', kfile.name, existing['kernel']['sha256'])
            return

    inputs, work = paths()
    host = report('host-tools')
    require(host['ready'] and Path(host['build_root']) == work.parent, 'MIG not verified')

    meta = {'created': kt.now(), 'phone_tested': False, 'boot_image': False, 'profile': kt.RAM, 'attempts': []}
    # Temporarily redirect kt.save so we don't overwrite kernel-ram-console.json!
    orig_save = kt.save
    kt.save = lambda m: RECEIPT.write_text(json.dumps(m, indent=2) + '\n')
    try:
        trial = kt.assemble(inputs, meta)
        meta['profile'] = 'pudding-ufs-root-ro'
        meta['ufs_root'] = install_ufs_root(trial / 'xnu')
        # Patch MiniIOMobileFramebuffer.cpp in trial/xnu (already copied by kt.assemble!) and trial/hyper for iOS 27.3 (24C69) SwapEnd +0x40 shift (total 0x88).
        mfb_path = trial / 'xnu/iokit/Kernel/MiniIOMobileFramebuffer.cpp'
        mfb_src = mfb_path.read_text()
        mfb_old = '''		if (args->structureInputSize >= SWAP26_SIZE) {
			/*
			 * Darwin 26's request (0x588 bytes) is Darwin 16.5's with 0x48 bytes more ahead of the swap's own
			 * fields: the ID, the layers' surfaces, source rectangles, flags, destination rectangles and the
			 * masks of the layers set and cleared all sit 0x48 further on (kern_SwapBegin/SwapSetLayer in
			 * IOMobileFramebuffer.framework). Seen from there it is the old one.
			 */
			uint8_t old[SWAP_SIZE];

			memcpy(old, (const uint8_t *) args->structureInput + SWAP26_SHIFT, SWAP_SIZE);
			fOwner->present(old);
			return kIOReturnSuccess;
		}'''
        mfb_new = '''		if (args->structureInputSize >= SWAP26_SIZE) {
			/* Darwin 27.3 (24C69) shifts SwapEnd fields by +0x40 more (0x88 total vs 0x48 on 24B119). */
			static uint32_t gSwap27Shift = SWAP26_SHIFT;
			const uint8_t * raw = (const uint8_t *) args->structureInput;
			if (gSwap27Shift == SWAP26_SHIFT && args->structureInputSize >= SWAP26_SHIFT + 0x40 + SWAP_SURFACE(0) + 4) {
				uint32_t s26 = 0, s27 = 0;
				memcpy(&s26, raw + SWAP26_SHIFT + SWAP_SURFACE(0), sizeof(s26));
				memcpy(&s27, raw + SWAP26_SHIFT + 0x40 + SWAP_SURFACE(0), sizeof(s27));
				if (args->structureInputSize > SWAP26_SIZE || (s26 == 0 && s27 != 0)) {
					gSwap27Shift = SWAP26_SHIFT + 0x40;
					IOLog("MiniIOMobileFramebuffer: Darwin 27.3 SwapEnd detected (size 0x%x, shift 0x%x)\\n",
					    args->structureInputSize, gSwap27Shift);
				}
			}
			uint8_t old[SWAP_SIZE];
			bzero(old, sizeof(old));
			uint32_t avail = args->structureInputSize > gSwap27Shift ? args->structureInputSize - gSwap27Shift : 0;
			if (avail > SWAP_SIZE) {
				avail = SWAP_SIZE;
			}
			memcpy(old, raw + gSwap27Shift, avail);
			fOwner->present(old);
			return kIOReturnSuccess;
		}'''
        require(mfb_old in mfb_src, 'MiniIOMobileFramebuffer.cpp SWAP26_SIZE block not found')
        mfb_patched = mfb_src.replace(mfb_old, mfb_new, 1)
        mfb_path.write_text(mfb_patched)
        (trial / 'hyper/drivers/iokit/MiniIOMobileFramebuffer.cpp').write_text(mfb_patched)
        # Enable Synaptics S3910P touch, PMK8850/TLMM buttons, SM8850 SCMI CPUFreq, Adreno 840v2, and DCS backlight + fb_direct=1 in trial tree.
        dts_path = trial / 'hyper/arch/arm64/boot/dts/pudding/board.dts'
        dts_src = dts_path.read_text()
        require('features = <>;' in dts_src, 'features placeholder not found in trial board.dts')
        dts_src = dts_src.replace(
            'features = <>;',
            'features = "touch-s3910", "buttons-pmic", "cpufreq-scmi", "gpu-gen8", "torch-pm8350c", "modem-sm8850", "wifi-peach";',
            1,
        )
        old_bl = '\tbacklight {\n\t\ttype = "soft";\n\t};'
        require(old_bl in dts_src, 'soft backlight block not found in trial board.dts')
        new_bl = (
            '\ttorch {\n'
            '\t\tflash = <0x1ee>;\n'
            '\t\talarm = <0x10a>;\n'
            '\t};\n'
            '\tbacklight {\n'
            '\t\ttype = "dcs";\n'
            '\t\tpanel-mode = "video";\n'
            '\t\tmin = <7>;\n'
            '\t\tmax = <6142>;\n'
            '\t\trestore = <2048>;\n'
            '\t\tbytes = <2>;\n'
            '\t\tbyte-order = "msb-first";\n'
            '\t};'
        )
        dts_path.write_text(dts_src.replace(old_bl, new_bl, 1))

        soc_path = trial / 'hyper/arch/arm64/boot/dts/pudding/soc.dtsi'
        soc_src = soc_path.read_text()
        require(soc_src.rstrip().endswith('};'), 'unexpected ending in trial soc.dtsi')
        old_clks = '\tclocks {\n\t\tgcc = <0x00100000>;\n\t\tdispcc = <0x09ba2000>;\n\t};'
        require(old_clks in soc_src, 'clocks block not found in trial soc.dtsi')
        new_clks = (
            '\tclocks {\n'
            '\t\tgcc = <0x00100000>;\n'
            '\t\tgcc-disp-ahb-cbcr = <0x27004>;\n'
            '\t\tdispcc = <0x09ba2000>;\n'
            '\t\tdispcc-mdss-gdscr = <0x9000>;\n'
            '\t\tdispcc-mdss-ahb-cbcr = <0x80c4>;\n'
            '\t};\n'
            '\tdisplay {\n'
            '\t\tdsi0 = <0x09ac0000>;\n'
            '\t\tintf1 = <0x0998f000>;\n'
            '\t};'
        )
        soc_src = soc_src.replace(old_clks, new_clks, 1)
        old_spmi_end = '\t\tee = <0>;\n\t};'
        require(old_spmi_end in soc_src, 'spmi block end not found in trial soc.dtsi')
        soc_src = soc_src.replace(old_spmi_end, '\t\tee = <0>;\n\t\tchannels = <0x0c900000>;\n\t};', 1)
        soc_extra = (
            '\tscmi-perf {\n'
            '\t\tshmem = <0x81f08100>;\n'
            '\t\tmailbox = <0x19980000>;\n'
            '\t\tdoorbell = <0x104>;\n'
            '\t};\n'
            '\trpmh {\n'
            '\t\tcmd-db = <0x81c60000>;\n'
            '\t\tcmd-db-size = <0x20000>;\n'
            '\t\trsc = <0x18920000>;\n'
            '\t\ttcs-offset = <0xd00>;\n'
            '\t};\n'
            '};\n'
        )
        soc_path.write_text(soc_src.rstrip()[:-2] + soc_extra)

        # Adapt fb_direct=1 MDP zero-copy scanout in backlight.c for Xiaomi 17 (pudding, 1220x2656 panel).
        for bl_rel in ('xnu/bsd/dev/board/backlight.c', 'hyper/drivers/board/backlight.c'):
            bl_path = trial / bl_rel
            if bl_path.is_file():
                bl_src = bl_path.read_text()
                require('#define DD_PANEL_W              1200u' in bl_src, f'DD_PANEL_W not found in {bl_rel}')
                bl_src = bl_src.replace('#define DD_PANEL_W              1200u', '#define DD_PANEL_W              1220u', 1)
                bl_src = bl_src.replace('#define DD_PANEL_H              2608u', '#define DD_PANEL_H              2656u', 1)
                require('#define DD_SLOT_TABLES          4' in bl_src, f'DD_SLOT_TABLES not found in {bl_rel}')
                bl_src = bl_src.replace('#define DD_SLOT_TABLES          4', '#define DD_SLOT_TABLES          8', 1)
                old_guard = 'if (profile.board == NULL || strcmp(profile.board, "popsicle") != 0) {'
                require(old_guard in bl_src, f'popsicle guard not found in {bl_rel}')
                bl_src = bl_src.replace(
                    old_guard,
                    'if (profile.board == NULL || (strcmp(profile.board, "popsicle") != 0 && strcmp(profile.board, "pudding") != 0)) {',
                    1,
                )
                bl_path.write_text(bl_src)

        # Copy Xiaomi 17 (pudding) ACDB-generated SM8850 ADSP audio graph headers into trial tree.
        for hdr in ('sm8850_adsp_graph.h', 'sm8850_adsp_graph_rec.h', 'sm8850_adsp_voice.h'):
            src_h = OUT / 'audio' / hdr
            require(src_h.is_file(), f'missing {src_h}: generate via acdbopen.py first')
            shutil.copy2(src_h, trial / 'xnu/bsd/dev/board' / hdr)
            shutil.copy2(src_h, trial / 'hyper/drivers/board' / hdr)

        # Patch sm8850_dsp.c in trial tree for Xiaomi 17 (pudding):
        # 1) Start ADSP immediately when adsp.mdt is already in md1 RAMDisk (skip 30s rootvnode wait / SpringBoard contention).
        # 2) Auto-retry run_steps() up to 3 times if step 7 hits the intermittent 10s watchdog ("SFR Init: wdog"),
        #    so adsp=1 spk=1 reliably brings up speakers on every iOS Desktop boot.
        for dsp_rel in ('xnu/bsd/dev/board/sm8850_dsp.c', 'hyper/drivers/board/sm8850_dsp.c'):
            dsp_path = trial / dsp_rel
            if dsp_path.is_file():
                dsp_src = dsp_path.read_text()
                old_again = 'if (!stopped_by_its_word && !option("adsp_again")) {'
                require(old_again in dsp_src, f'adsp_again anchor not found in {dsp_rel}')
                dsp_src = dsp_src.replace(
                    old_again,
                    'if (!stopped_by_its_word && !option("adsp_again") && !adsp_retrying) {',
                    1,
                )
                old_keep = 'static void link_stop(void);'
                require(old_keep in dsp_src, f'link_stop anchor not found in {dsp_rel}')
                dsp_src = dsp_src.replace(
                    old_keep,
                    'static void link_stop(void);\nstatic bool adsp_retrying;',
                    1,
                )
                old_wait = (
                    '\t/* (the firmware may be on the root file system, which is not mounted yet when this begins: a minute at most) */\n'
                    '\tfor (unsigned waited = 0; waited < 300 && rootvnode == NULLVP; waited++) {\n'
                    '\t\tsleep_ms(200);\n'
                    '\t}\n'
                    '\twait_for_fw("adsp.mdt");       /* (popsicle 2026-11-27) root_apfs=: not on the boot image */\n'
                    '\trun_steps();'
                )
                require(old_wait in dsp_src, f'whole_thread wait anchor not found in {dsp_rel}')
                new_wait = (
                    '\t{\n'
                    '\t\tuint64_t fw_sz = 0;\n'
                    '\t\tif (hakios_image_file("fw", "adsp.mdt", &fw_sz, NULL) == NULL) {\n'
                    '\t\t\tfor (unsigned waited = 0; waited < 300 && rootvnode == NULLVP; waited++) {\n'
                    '\t\t\t\tsleep_ms(200);\n'
                    '\t\t\t}\n'
                    '\t\t\twait_for_fw("adsp.mdt");\n'
                    '\t\t}\n'
                    '\t}\n'
                    '\tadsp_retrying = false;\n'
                    '\tfor (unsigned attempt = 1; attempt <= 3; attempt++) {\n'
                    '\t\tstep = 0;\n'
                    '\t\tlast_step = STEPS;\n'
                    '\t\tnew_from = STEPS + 1;\n'
                    '\t\trun_steps();\n'
                    '\t\tif (step == STEPS && dsp_started) {\n'
                    '\t\t\tbreak;\n'
                    '\t\t}\n'
                    '\t\tif (attempt < 3) {\n'
                    '\t\t\ttell("adsp: attempt %u/3 failed at step %u (%s); retrying in 500 ms\\n", attempt, step + 1, last_write);\n'
                    '\t\t\tadsp_retrying = true;\n'
                    '\t\t\tsleep_ms(500);\n'
                    '\t\t}\n'
                    '\t}\n'
                    '\tadsp_retrying = false;'
                )
                dsp_src = dsp_src.replace(old_wait, new_wait, 1)
                old_whole_hdr = (
                    'static void\n'
                    'whole_thread(__unused void *parameter, __unused wait_result_t result)\n'
                    '{'
                )
                require(old_whole_hdr in dsp_src, f'whole_thread header not found in {dsp_rel}')
                dsp_src = dsp_src.replace(
                    old_whole_hdr,
                    'static void\nwhole_run_body(void)\n{',
                    1,
                )
                old_whole_end = (
                    '\t\ttell("adsp: THE AUDIO DSP DID NOT COME UP: step %u failed (%s); see the kernel\'s own log for the steps\\n", step + 1,\n'
                    '\t\t    last_write);\n'
                    '\t}\n'
                    '\tthread_terminate(current_thread());\n'
                    '}'
                )
                require(old_whole_end in dsp_src, f'whole_thread end not found in {dsp_rel}')
                dsp_src = dsp_src.replace(
                    old_whole_end,
                    '\t\ttell("adsp: THE AUDIO DSP DID NOT COME UP: step %u failed (%s); see the kernel\'s own log for the steps\\n", step + 1,\n'
                    '\t\t    last_write);\n'
                    '\t}\n'
                    '}\n\n'
                    'static void\n'
                    'whole_thread(__unused void *parameter, __unused wait_result_t result)\n'
                    '{\n'
                    '\twhole_run_body();\n'
                    '\tthread_terminate(current_thread());\n'
                    '}',
                    1,
                )
                old_init_spawn = (
                    '\t\tif (kernel_thread_start(whole_thread, NULL, &thread) != KERN_SUCCESS) {\n'
                    '\t\t\tprintf("adsp: no thread: the audio DSP is not brought up\\n");\n'
                    '\t\t\treturn;\n'
                    '\t\t}\n'
                    '\t\tthread_deallocate(thread);\n'
                    '\t\ttell("adsp: the audio DSP is being brought up beside the system\'s start (adsp=1)\\n");\n'
                    '\t\treturn;'
                )
                require(old_init_spawn in dsp_src, f'hakios_sm8850_adsp_init spawn anchor not found in {dsp_rel}')
                new_init_spawn = (
                    '\t\t{\n'
                    '\t\t\tuint64_t fw_sz = 0;\n'
                    '\t\t\tif (hakios_image_file("fw", "adsp.mdt", &fw_sz, NULL) != NULL) {\n'
                    '\t\t\t\ttell("adsp: bringing up audio DSP synchronously before torch/launchd (adsp=1)\\n");\n'
                    '\t\t\t\twhole_run_body();\n'
                    '\t\t\t\treturn;\n'
                    '\t\t\t}\n'
                    '\t\t}\n'
                    '\t\tif (kernel_thread_start(whole_thread, NULL, &thread) != KERN_SUCCESS) {\n'
                    '\t\t\tprintf("adsp: no thread: the audio DSP is not brought up\\n");\n'
                    '\t\t\treturn;\n'
                    '\t\t}\n'
                    '\t\tthread_deallocate(thread);\n'
                    '\t\ttell("adsp: the audio DSP is being brought up beside the system\'s start (adsp=1)\\n");\n'
                    '\t\treturn;'
                )
                dsp_src = dsp_src.replace(old_init_spawn, new_init_spawn, 1)
                dsp_path.write_text(dsp_src)

        # Patch apple80211.c so WPA2/WPA3-Personal mixed-mode APs advertise clean WPA2-PSK to iOS 27
        # (prevents CoreWiFi from selecting unsupported SAE when the AP also supports WPA2-PSK).
        for a8_rel in ('xnu/bsd/dev/board/apple80211.c', 'hyper/drivers/board/apple80211.c'):
            a8_path = trial / a8_rel
            if a8_path.is_file():
                a8_src = a8_path.read_text()
                old_copy = '\tresult->elements_length = (uint16_t)(elements <= room ? elements : 0);\n\tmemcpy(result->elements, bss->elements, result->elements_length);'
                require(old_copy in a8_src, f'give_network elements anchor not found in {a8_rel}')
                new_copy = (
                    '\tresult->elements_length = (uint16_t)(elements <= room ? elements : 0);\n'
                    '\tmemcpy(result->elements, bss->elements, result->elements_length);\n'
                    '\t/* Downgrade WPA2/WPA3 transitional RSN IEs (AKM 2 + SAE) to pure WPA2-PSK for iOS 27 CoreWiFi. */\n'
                    '\tfor (unsigned at = 0; at + 2 <= result->elements_length && at + 2 + result->elements[at + 1] <= result->elements_length; ) {\n'
                    '\t\tunsigned ie_len = result->elements[at + 1];\n'
                    '\t\tif (result->elements[at] == 48 && ie_len >= 22) {\n'
                    '\t\t\tconst uint8_t *p = result->elements + at + 2;\n'
                    '\t\t\tunsigned rem = ie_len;\n'
                    '\t\t\tif (p[0] == 1 && p[1] == 0 && p[2] == 0x00 && p[3] == 0x0f && p[4] == 0xac && p[5] == 0x04) {\n'
                    '\t\t\t\tunsigned pc = (unsigned)p[6] | ((unsigned)p[7] << 8);\n'
                    '\t\t\t\tunsigned off = 8 + pc * 4;\n'
                    '\t\t\t\tint has_ccmp = 0, has_psk = 0, has_other_akm = 0, pmf_req = 0;\n'
                    '\t\t\t\tif (pc > 0 && off + 2 <= rem) {\n'
                    '\t\t\t\t\tfor (unsigned i = 0; i < pc; i++) {\n'
                    '\t\t\t\t\t\tconst uint8_t *s = p + 8 + i * 4;\n'
                    '\t\t\t\t\t\tif (s[0] == 0x00 && s[1] == 0x0f && s[2] == 0xac && s[3] == 0x04) has_ccmp = 1;\n'
                    '\t\t\t\t\t}\n'
                    '\t\t\t\t\tunsigned ac = (unsigned)p[off] | ((unsigned)p[off + 1] << 8);\n'
                    '\t\t\t\t\tunsigned aoff = off + 2;\n'
                    '\t\t\t\t\tif (ac > 0 && aoff + ac * 4 <= rem) {\n'
                    '\t\t\t\t\t\tfor (unsigned i = 0; i < ac; i++) {\n'
                    '\t\t\t\t\t\t\tconst uint8_t *s = p + aoff + i * 4;\n'
                    '\t\t\t\t\t\t\tif (s[0] == 0x00 && s[1] == 0x0f && s[2] == 0xac && s[3] == 0x02) has_psk = 1;\n'
                    '\t\t\t\t\t\t\telse has_other_akm = 1;\n'
                    '\t\t\t\t\t\t}\n'
                    '\t\t\t\t\t\tunsigned coff = aoff + ac * 4;\n'
                    '\t\t\t\t\t\tif (coff + 2 <= rem && (p[coff] & 0x40)) pmf_req = 1;\n'
                    '\t\t\t\t\t}\n'
                    '\t\t\t\t}\n'
                    '\t\t\t\tif (has_ccmp && has_psk && has_other_akm && !pmf_req) {\n'
                    '\t\t\t\t\tstatic const uint8_t wpa2_rsn[20] = {\n'
                    '\t\t\t\t\t\t0x01, 0x00, 0x00, 0x0f, 0xac, 0x04,\n'
                    '\t\t\t\t\t\t0x01, 0x00, 0x00, 0x0f, 0xac, 0x04,\n'
                    '\t\t\t\t\t\t0x01, 0x00, 0x00, 0x0f, 0xac, 0x02,\n'
                    '\t\t\t\t\t\t0x00, 0x00\n'
                    '\t\t\t\t\t};\n'
                    '\t\t\t\t\tunsigned tail_off = at + 2 + ie_len;\n'
                    '\t\t\t\t\tunsigned tail_len = result->elements_length - tail_off;\n'
                    '\t\t\t\t\tresult->elements[at + 1] = 20;\n'
                    '\t\t\t\t\tmemcpy(result->elements + at + 2, wpa2_rsn, 20);\n'
                    '\t\t\t\t\tif (tail_len > 0) memmove(result->elements + at + 22, result->elements + tail_off, tail_len);\n'
                    '\t\t\t\t\tresult->elements_length = (uint16_t)(result->elements_length - (ie_len - 20));\n'
                    '\t\t\t\t\tie_len = 20;\n'
                    '\t\t\t\t}\n'
                    '\t\t\t}\n'
                    '\t\t}\n'
                    '\t\tat += 2 + ie_len;\n'
                    '\t}'
                )
                a8_path.write_text(a8_src.replace(old_copy, new_copy, 1))

        # Port upstream ios-hyper 5 GHz Wi-Fi fixes (commits ca6a179, 5470091, 3470870):
        # 1) PEACH_WMI_BSS_ENTRIES 32u -> 128u (dense environments drop 5 GHz APs at 32)
        # 2) Accept 5 GHz pdev 2 alongside w->radio.pdev in RX mgmt / vdev start / mgmt tx done
        # 3) Passive scan dwell 120 ms -> 220 ms (covers 2 full 102.4 ms beacon intervals)
        # 4) Log 2G/5G BSS split, boost 5 GHz score (-75 dBm / +30), faster 10 s rescan interval
        for wh_rel in ('xnu/bsd/dev/board/PeachWmi.h', 'hyper/drivers/board/PeachWmi.h'):
            wh_path = trial / wh_rel
            if wh_path.is_file():
                wh_src = wh_path.read_text()
                require('#define PEACH_WMI_BSS_ENTRIES 32u' in wh_src, f'BSS_ENTRIES anchor missing in {wh_rel}')
                wh_src = wh_src.replace('#define PEACH_WMI_BSS_ENTRIES 32u', '#define PEACH_WMI_BSS_ENTRIES 128u', 1)
                require('} PeachWmi;' in wh_src, f'PeachWmi struct end anchor missing in {wh_rel}')
                wh_src = wh_src.replace(
                    '} PeachWmi;',
                    '    unsigned dual_valid, dual_mode, dual_type, dual_pdev, bands;\n'
                    '    struct { uint32_t mode, pdev, low, high; } band[8];\n'
                    '} PeachWmi;',
                    1,
                )
                wh_path.write_text(wh_src)

        for wc_rel in ('xnu/bsd/dev/board/PeachWmi.c', 'hyper/drivers/board/PeachWmi.c'):
            wc_path = trial / wc_rel
            if wc_path.is_file():
                wc_src = wc_path.read_text()
                for old_s, new_s, label in [
                    (
                        '                modes[i].seen |= 1u << phy;\n'
                        '                /* Explicit single-PHY mode, advertised by this firmware.',
                        '                modes[i].seen |= 1u << phy;\n'
                        '                {\n'
                        '                    static const unsigned char rank[16] = { 0, 2, 0, 3, 4, 5 };\n'
                        '                    unsigned type = modes[i].type & 0x7ffffffu, pdev = u32(v + 8) & 0xffff;\n'
                        '                    if (w->bands < 8) {\n'
                        '                        unsigned b = u32(v + 20);\n'
                        '                        w->band[w->bands].mode = id; w->band[w->bands].pdev = pdev;\n'
                        '                        w->band[w->bands].low = b & 1 ? u32(v + 220) : u32(v + 228);\n'
                        '                        w->band[w->bands].high = b & 2 ? u32(v + 232) : u32(v + 224);\n'
                        '                        w->bands++;\n'
                        '                    }\n'
                        '                    if (type < 16 && rank[type] && (modes[i].phys & (modes[i].phys - 1)) && pdev > 1 && pdev < 4 &&\n'
                        '                        (!w->dual_valid || rank[type] > rank[w->dual_type])) {\n'
                        '                        w->dual_valid = 1; w->dual_mode = id; w->dual_type = type; w->dual_pdev = pdev;\n'
                        '                    }\n'
                        '                }\n'
                        '                /* Explicit single-PHY mode, advertised by this firmware.',
                        'radio_capabilities dual',
                    ),
                    (
                        '    report(w, "WMI single radio mode/pdev", selected.mode, selected.pdev);',
                        '    report(w, "WMI single radio mode/pdev", selected.mode, selected.pdev);\n'
                        '    if (w->dual_valid) report(w, "WMI dual mode/pdev", w->dual_mode, w->dual_pdev);',
                        'radio_capabilities dual log',
                    ),
                    (
                        'static void management_event(PeachWmi *w, const unsigned char *p, size_t n)',
                        'static uint32_t dbg_rx5_total, dbg_rx5_pdev_st;\n'
                        'static void management_event(PeachWmi *w, const unsigned char *p, size_t n)',
                        'dbg_rx5 decl',
                    ),
                    (
                        'if (u32(p + 24) || u32(p + 64) != w->radio.pdev || bytes < 24) return;',
                        'if (frequency > 4900) { dbg_rx5_total++; dbg_rx5_pdev_st = (u32(p + 64) << 16) | (u32(p + 24) & 0xffffu); }\n'
                        '    if (u32(p + 24) || (u32(p + 64) != w->radio.pdev && (!w->dual_valid || u32(p + 64) != w->dual_pdev) && u32(p + 64) != 2u) || bytes < 24) return;',
                        'mgmt_rx pdev',
                    ),
                    (
                        '        if (w->scan_id == 0xa001) {\n'
                        '            report(w, "WMI channel MHz/error", u32(p + 8), u32(p + 4));\n'
                        '            report(w, "WMI channel RX frames/clear", u32(p + 36), u32(p + 20));\n'
                        '            report(w, "WMI channel cycles/noise", u32(p + 24), u32(p + 16));\n'
                        '        }',
                        '        if (w->scan_id == 0xa001) {\n'
                        '            uint32_t mhz = u32(p + 8);\n'
                        '            report(w, "WMI channel MHz/error", mhz, u32(p + 4));\n'
                        '            report(w, "WMI channel RX frames/clear", u32(p + 36), u32(p + 20));\n'
                        '            report(w, "WMI channel cycles/noise", u32(p + 24), u32(p + 16));\n'
                        '            if (mhz == 2412 || mhz == 5180 || mhz == 5785) {\n'
                        '                report(w, "WMI ch MHz/rx", mhz, u32(p + 36));\n'
                        '                report(w, "WMI ch noise/cycles", u32(p + 16), u32(p + 24));\n'
                        '            }\n'
                        '        }',
                        'chan_info 5G diag',
                    ),
                    (
                        'u32(p + 28) != w->radio.pdev ||',
                        '(u32(p + 28) != w->radio.pdev && (!w->dual_valid || u32(p + 28) != w->dual_pdev) && u32(p + 28) != 2u) ||',
                        'vdev_start_resp pdev',
                    ),
                    (
                        'u32(p + 4) != w->mgmt_id || u32(p + 12) != w->radio.pdev || u32(p + 8) > 3) {',
                        'u32(p + 4) != w->mgmt_id || (u32(p + 12) != w->radio.pdev && (!w->dual_valid || u32(p + 12) != w->dual_pdev) && u32(p + 12) != 2u) || u32(p + 8) > 3) {',
                        'mgmt_tx_done pdev',
                    ),
                    (
                        '    R(54, 1); R(63, 1); R(81, 1); /* pdev IDs, single STA/active vdev */',
                        '    R(54, 1); R(63, 1); R(81, 1); /* pdev IDs, single STA/active vdev */\n'
                        '    if (w->dual_valid) { R(63, 2); R(73, 2); R(74, 1); R(81, 4); R(33, 3); }',
                        'build_init dual resources',
                    ),
                    (
                        '    /* The selected mode is SINGLE. Vendor init_deinit_send_init_cmd',
                        '    if (w->dual_valid) {\n'
                        '        unsigned n = 0;\n'
                        '        for (unsigned i = 0; i < w->bands; i++) n += w->band[i].mode == w->dual_mode;\n'
                        '        tlv(p, 515, 12); p32(p + 4, 0); p32(p + 8, w->dual_mode); p32(p + 12, n); p += 16;\n'
                        '        tlv(p, TAG_ARRAY, n * 16); p += 4;\n'
                        '        for (unsigned i = 0; i < w->bands; i++) {\n'
                        '            if (w->band[i].mode != w->dual_mode) continue;\n'
                        '            tlv(p, 587, 12); p32(p + 4, w->band[i].pdev); p32(p + 8, w->band[i].low); p32(p + 12, w->band[i].high); p += 16;\n'
                        '        }\n'
                        '        report(w, "WMI INIT dual bands/mode", n, w->dual_mode);\n'
                        '        return (size_t)(p - w->command);\n'
                        '    }\n'
                        '    /* The selected mode is SINGLE. Vendor init_deinit_send_init_cmd',
                        'build_init dual TLV 515+587',
                    ),
                    (
                        '    for (unsigned parameter = 1; parameter <= 2; parameter++) {\n'
                        '        memset(w->command, 0, 20);\n'
                        '        tlv(w->command + 4, 82, 12); /* wmi_pdev_set_param_cmd_fixed_param */\n'
                        '        p32(w->command + 8, w->radio.pdev);',
                        '    for (unsigned pd = 1; pd <= 2; pd++)\n'
                        '    for (unsigned parameter = 1; parameter <= 2; parameter++) {\n'
                        '        memset(w->command, 0, 20);\n'
                        '        tlv(w->command + 4, 82, 12); /* wmi_pdev_set_param_cmd_fixed_param */\n'
                        '        p32(w->command + 8, pd);',
                        'pdev 1+2 antenna masks',
                    ),
                    (
                        'p32(p + 24, 120); p32(p + 28, 120); /* passive dwell in ms */',
                        'p32(p + 24, 220); p32(p + 28, 220); /* passive dwell in ms (2 beacons) */',
                        'passive dwell',
                    ),
                    (
                        'report(w, "WMI passive scan actual BSS/dropped", w->bss_count, w->bss_dropped);',
                        'report(w, "WMI passive scan actual BSS/dropped", w->bss_count, w->bss_dropped);\n'
                        '    { unsigned b2 = 0, b5 = 0; for (unsigned k = 0; k < w->bss_count; k++) { if (w->bss[k].frequency > 4900) b5++; else b2++; }\n'
                        '      report(w, "WMI passive scan 2G/5G BSS", b2, b5);\n'
                        '      report(w, "WMI passive scan 5G raw rx/pdev_st", dbg_rx5_total, dbg_rx5_pdev_st); }',
                        'scan 2G/5G report',
                    ),
                ]:
                    require(old_s in wc_src, f'{label} anchor missing in {wc_rel}')
                    wc_src = wc_src.replace(old_s, new_s, 1)
                wc_path.write_text(wc_src)

        for pk_rel in ('xnu/bsd/dev/board/pk.c', 'hyper/drivers/board/pk.c'):
            pk_path = trial / pk_rel
            if pk_path.is_file():
                pk_src = pk_path.read_text()
                for old_s, new_s, label in [
                    (
                        'return b->rssi + (b->frequency > 4900 && b->rssi >= -72 ? 15 : 0);',
                        'return b->rssi + (b->frequency > 4900 && b->rssi >= -75 ? 30 : 0);',
                        'pk_bss_score',
                    ),
                    (
                        'uint32_t min_s = pk_arg("nw_pk_scan_s", 30);',
                        'uint32_t min_s = pk_arg("nw_pk_scan_s", 10);',
                        'nw_pk_scan_s',
                    ),
                ]:
                    require(old_s in pk_src, f'{label} anchor missing in {pk_rel}')
                    pk_src = pk_src.replace(old_s, new_s, 1)
                pk_path.write_text(pk_src)

        (trial / 'hyper/arch/arm64/configs/kconfig/pudding_io.config').write_text(
            'CONFIG_QCOM_TLMM=y\n'
            'CONFIG_QCOM_SPMI=y\n'
            'CONFIG_QCOM_RPMH=y\n'
            'CONFIG_QCOM_CMD_DB=y\n'
            'CONFIG_QCOM_BUTTONS=y\n'
            'CONFIG_TOUCH_SYNAPTICS=y\n'
            'CONFIG_QCOM_SCMI_PERF=y\n'
            'CONFIG_ADRENO_GEN8=y\n'
            'CONFIG_BACKLIGHT=y\n'
            'CONFIG_BATTERY_FROM_LOADER=y\n'
            'CONFIG_TORCH=y\n'
            'CONFIG_MODEM_SM8850=y\n'
            'CONFIG_QCOM_SMMU=y\n'
            'CONFIG_WIFI_PEACH=y\n'
        )
        kt.save(meta)

        env = build_env(inputs, work)
        env.update(
            HOME=str(trial / 'home'),
            TMPDIR=str(trial / 'tmp'),
            DARWIN_RENOIR=str(work),
            XNU_SRC=str(trial / 'xnu'),
            XNUDEPS=str(trial / 'deps'),
            DARWIN_SDK=str(SDK),
            KCONFIG_FRAGMENTS='bringup pudding pudding_io',
            KERNEL_CONFIG='DEVELOPMENT',
            TOOLCHAIN='cctools',
            XNU_ARCH='arm64',
            JOBS=str(args.jobs),
            PEACH_OBJECT='',
            TZ='Asia/Shanghai',
        )
        log = OUT / f'{trial.name}-ufs-root.log'
        attempt = {'started': kt.now(), 'jobs': args.jobs, 'log': log.name}
        meta['attempts'].append(attempt)
        meta['phase'] = 'compiling'
        kt.save(meta)

        started = time.monotonic()
        print('Building read-only UFS root kernel in', trial, 'log:', log.name, flush=True)
        with log.open('w') as stream:
            proc = sp.run(
                ['bash', 'kernel/build-pudding.sh'],
                cwd=trial / 'hyper',
                env=env,
                preexec_fn=limited,
                stdin=sp.DEVNULL,
                stdout=stream,
                stderr=sp.STDOUT,
            )
        attempt.update(ended=kt.now(), seconds=round(time.monotonic() - started, 1), exit=proc.returncode)
        meta['phase'] = 'failed' if proc.returncode else 'linked_pending_validation'
        kt.save(meta)
        if proc.returncode:
            print('BUILD FAILED, tail of log:')
            print('\n'.join(log.read_text(errors='replace').splitlines()[-40:]))
            raise SystemExit(proc.returncode)

        kpath = (trial / 'xnu/BUILD/obj/mach.development.bcm2837').resolve(strict=True)
        meta['kernel'] = kt.verify_image(kpath)
        meta['kernel']['file'] = str(kpath)
        dest_name = f"mach.ufs-root-{meta['kernel']['sha256'][:12]}"
        shutil.copy2(kpath, OUT / dest_name)
        meta['kernel_out'] = dest_name
        meta['phase'] = 'linked_ufs_root_ro'
        kt.save(meta)
        print('OK:', dest_name, meta['kernel']['size'], 'bytes, sha256:', meta['kernel']['sha256'])
    finally:
        kt.save = orig_save


if __name__ == '__main__':
    main()
