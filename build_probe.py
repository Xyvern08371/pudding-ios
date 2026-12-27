"""Rebuild the pudding host checks and a read-only EFI diagnostic in Linux/WSL.
Only consumes the local Git objects and device package. No ADB or network calls.
"""
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess as sp
import sys
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
HYPER = Path(os.environ.get('HYPER', '/opt/work/ios27_mi17/hyper-90a5447')).resolve()
REV = '90a544760a37cfb5e649c827c1db924e9218054b'
OUT = HERE / 'out'


def run(args, *, cwd=HERE, data=None, expect=0):
    proc = sp.run(args, cwd=cwd, input=data, stdout=sp.PIPE, stderr=sp.PIPE,
                  env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'HAKIOS_DEVICES': '', 'KCONFIG_FRAGMENTS': ''})
    if proc.returncode != expect:
        raise SystemExit(f'{args[0]} exited {proc.returncode}\n' + (proc.stdout + proc.stderr).decode(errors='replace')[-3000:])
    return (proc.stdout + proc.stderr).decode(errors='replace').strip()


def require(condition, text):
    if not condition:
        raise SystemExit(text)


def check_pe(path):
    pe = path.read_bytes()
    off = struct.unpack_from('<I', pe, 60)[0]
    require(pe[:2] == b'MZ' and pe[off:off+4] == b'PE\0\0', 'invalid executable')
    require(struct.unpack_from('<H', pe, off+4)[0] == 0xaa64, 'unexpected machine')
    opt = off + 24
    require(struct.unpack_from('<H', pe, opt)[0] == 0x20b, 'expected PE32+')
    require(struct.unpack_from('<H', pe, opt+68)[0] == 10, 'expected EFI application')
    require(struct.unpack_from('<I', pe, opt+16)[0], 'missing entry point')
    require(struct.unpack_from('<II', pe, opt+120) == (0, 0), 'unexpected imports')
    return hashlib.sha256(pe).hexdigest()


def main():
    # Exclude the Pro Max package from this single-board build. Keep the upstream
    # duplicate-address guard and prove it still fires if both are given to it.
    require(run(['git', '-C', HYPER, 'rev-parse', 'HEAD']) == REV, 'unexpected ios-hyper revision')
    repo_args = ['git', '-C', HYPER, 'archive', '--format=tar', REV]
    archive = sp.check_output(repo_args)
    stage = Path(tempfile.mkdtemp(prefix='pudding-board-', dir=HYPER.parent))
    print('Board staging', stage, flush=True)
    with tarfile.open(fileobj=io.BytesIO(archive), mode='r:') as tar:
        require(tar.pax_headers.get('comment') == REV, 'archive version mismatch')
        tar.extractall(stage, filter='data')
    boardtool = [sys.executable, '-B', 'tools/boards.py']
    collision = run(boardtool + ['--devices', HERE/'devices', 'check'], cwd=stage, expect=1)
    require('0xfc800000' in collision and 'popsicle' in collision and 'pudding' in collision,
            'unexpected collision diagnostic: ' + collision)
    dts = stage / 'arch/arm64/boot/dts'
    # This exact folder was just extracted from the pinned reference above.
    donor = (dts / 'popsicle').resolve()
    require(donor == stage/'arch/arm64/boot/dts/popsicle' and not (stage/'donor-popsicle').exists(), 'unexpected board path')
    donor.rename(stage/'donor-popsicle')
    shutil.copytree(HERE/'devices/pudding', dts/'pudding')
    checks = [run(boardtool + ['check'], cwd=stage), run(boardtool + ['list'], cwd=stage)]
    require('pudding' in checks[1] and 'popsicle' not in checks[1], 'wrong boards')
    gen = stage/'build/boards'
    checks.append(run([sys.executable, '-B', 'tools/gen_headers.py', 'bringup', HERE/'diagnostic.config'], cwd=stage))
    for filename in ('platforms.h', 'board_table.h', 'user_boards.h'):
        table = (gen/filename).read_text()
        require('pudding' in table and 'popsicle' not in table, f'unexpected table: {filename}')
    clang = os.environ.get('CC', 'clang-18')
    flags = ['-std=c11', '-Wall', '-Wextra', '-Werror', '-I', gen, '-I', stage/'arch/arm64/boot', '-I', stage/'drivers/board']
    exe = stage/'build/probe-test'
    run([clang, *flags, '-O1', '-g', '-fsanitize=address,undefined', '-fno-sanitize-recover=all', HERE/'probe_test.c', '-o', exe])
    checks.append(run([exe]))
    # Exercise the S3910 event handler, separate from the generic report decoder.
    driver = stage/'drivers/board/synaptics.c'
    require(hashlib.sha256(driver.read_bytes()).hexdigest() == 'b7a4662a60838a47dee32af3497aadb09af8124b1ff2206c044542f12832ee40', 'unexpected Synaptics source')
    delta = (HERE/'synaptics-range.patch').read_bytes().replace(b'\r\n', b'\n')
    for action in (['--check'], [], ['--reverse', '--check']):
        run(['git', 'apply', *action, '-'], cwd=stage, data=delta)
    text = driver.read_text()
    start = text.index('#define TOUCH_OBJECTS_AT')
    end = text.index('\n/*\n * The interrupt line', start)
    require('touch_configure_range(' in text[start:end] and 'touch_report(' in text[start:end], 'missing touch helpers')
    (gen/'synaptics_host.inc').write_text(text[start:end])
    touch_test = stage/'build/touch-test'
    run([clang, *flags, '-I', stage/'include', '-O1', '-g', '-fsanitize=address,undefined', '-fno-sanitize-recover=all', HERE/'touch_test.c', '-o', touch_test])
    checks.append(run([touch_test]))
    obj, efi = stage/'build/probe.obj', stage/'build/pudding-gop.efi'
    run([clang, *flags, '--target=aarch64-unknown-windows', '-ffreestanding', '-fno-builtin', '-fno-stack-protector',
         '-mgeneral-regs-only', '-fshort-wchar', '-Os', '-c', HERE/'probe.c', '-o', obj])
    run(['lld-link', '/subsystem:efi_application', '/entry:efi_main', '/nodefaultlib', '/Brepro', '/out:'+str(efi), obj])
    digest = check_pe(efi)
    report = {'hyper': REV, 'stage': str(stage), 'expected_conflict': collision, 'checks': checks,
              'format': 'AArch64 PE32+ EFI application, no imports', 'probe_sha256': digest,
              'size': efi.stat().st_size, 'phone_execution': False}
    OUT.mkdir(exist_ok=True)
    for path in (efi, gen/'platforms.h', gen/'board_table.h', gen/'kconfig.h', gen/'user_boards.h'):
        shutil.copyfile(path, OUT/path.name)
    text = json.dumps(report, indent=2) + '\n'
    (OUT/'probe-status.json').write_text(text)
    print(text)


if __name__ == '__main__':
    main()
