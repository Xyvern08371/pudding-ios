"""Assemble a pinned Pudding diagnostic build and run a local cctools link.
No Git commits, installation scripts, device operations, or iOS userland.
"""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess as sp
import tempfile
import time

from build_probe import HERE, OUT, REV, require
from kernel_inputs import BASE, SDK, checked_dir, report, sha
from kernel_host import paths, build_env, limited
from prepare_xnu import PIN


def now():
    return datetime.now().astimezone().isoformat(timespec='seconds')


BASELINE = 'pudding-diagnostic'
EARLY = 'pudding-early-return'
RAM = 'pudding-ram-console'
UFS = 'pudding-ufs-ro'
SPARSE = 'pudding-sparse-ro'
CONSOLE_FILE = 'pexpert/arm/pe_kprintf.c'
CONSOLE_SHA = '1ac03130bfeb4c44f34d828e2f129468d307cc72f85a99d6c515aff8710396e4'
RECEIPTS = {BASELINE: 'kernel-status', EARLY: 'kernel-early-return', RAM: 'kernel-ram-console', UFS: 'kernel-ufs-ro'}
RECEIPTS[SPARSE] = 'kernel-sparse-ro'
RETURN_FILE = 'osfmk/arm64/loader_return.c'
RETURN_SHA = 'f82b15fa4442c39ab5522c78f4af022cba1b839e898ff4ef5f2c473dcf4d0971'


def save(meta):
    (OUT/(RECEIPTS[meta['profile']]+'.json')).write_text(json.dumps(meta, indent=2)+'\n')


def apply_early_return(xnu, meta):
    path = xnu/RETURN_FILE
    require(path.resolve(strict=True) == path and sha(path) == RETURN_SHA, 'review return source before applying guard')
    patch = HERE/'early-return.patch'
    data = patch.read_bytes().replace(b'\r\n', b'\n')
    for flags in (['--check'], [], ['--check','--reverse']):
        sp.run(['git','apply','--whitespace=nowarn',*flags,'-'],cwd=xnu,input=data,check=True)
    meta['early_return'] = dict(before=RETURN_SHA, after=sha(path), patch=sha(patch))


def load_tree(inputs):
    x = report('xnu-status')
    source = Path(x['tree']).resolve(strict=True)
    checked_dir(source.parent, 'pudding-src-')
    require(x['xnu'] == PIN and source.name == 'xnu-'+PIN and len(x['applied']) == 4, 'check BSD preparation first')
    require(all(t == 'context ok' for t in x['checks_after_bsd'].values()), 'context mismatch')
    stage = inputs/'hyper'
    require(sha(stage/'drivers/board/synaptics.c') == 'f38a27da7c265cbe01729ad29e93f4aca9c7ffef94a67065de78977032763fa0', 'wrong driver')
    require((stage/'arch/arm64/boot/dts/pudding/board.dts').read_bytes() == (HERE/'devices/pudding/board.dts').read_bytes(), 'stale board')
    require((stage/'arch/arm64/configs/kconfig/pudding.config').read_bytes() == (HERE/'diagnostic.config').read_bytes(), 'stale config')
    return source, stage


def assemble(inputs, meta):
    src, stage = load_tree(inputs)
    trial = Path(tempfile.mkdtemp(prefix='trial-', dir=inputs.parent))
    meta.update(trial=str(trial), phase='assembly', assembled=False)
    save(meta)
    print('Trial',trial,flush=True)
    xnu = trial/'xnu'
    h = trial/'hyper'
    shutil.copytree(src,xnu,symlinks=True)
    require(not (xnu/'BUILD').exists(), 'unexpected build output in source')
    shutil.copytree(stage,h,symlinks=True,ignore=shutil.ignore_patterns('__pycache__'))
    k = h/'kernel'
    lib = (k/'lib.sh').read_text()
    places = re.findall(r'^\s*"([\w/.-]+):([\w/.-]+)"$', lib.split('OVERLAY_PLACES=(',1)[1].split(')',1)[0], re.M)
    require(len(places)==11, 'unexpected overlay mappings')
    overlay_count=0
    for donor, location in [('kernel/overlay',''), *places]:
        start = h/donor
        require(start.resolve().is_relative_to(h) and (xnu/location).resolve().is_relative_to(xnu), 'overlay outside worktree')
        for item in sorted(start.rglob('*')):
            if item.is_symlink() or not item.is_file() or (location and item.name in ('README.md','Kconfig')):
                continue
            dest = xnu/location/item.relative_to(start)
            require(dest.resolve().is_relative_to(xnu) and not dest.is_symlink(), 'bad overlay destination')
            dest.parent.mkdir(exist_ok=True, parents=True)
            shutil.copy2(item,dest)
            overlay_count += 1
    series = (k/'patches/series').read_text().splitlines()
    patches = list(dict.fromkeys(line.split()[0] for line in series if line.strip() and not line.lstrip().startswith('#')))
    require(len(patches)==7, 'unexpected patch count')
    meta.update(overlay_files=overlay_count, patches=[], xnu=PIN, hyper=REV, bsd_patches=4)
    for name in patches:
        path=k/'patches'/name
        require(path.parent==k/'patches' and path.is_file() and not path.is_symlink(), 'invalid series file')
        # In a fresh Linux source copy only. Never invoke upstream commit-tree/checkout.
        sp.run(['git','apply','--whitespace=nowarn',path], cwd=xnu, check=True)
        meta['patches'].append({'name':name,'sha256':sha(path)})
    if meta['profile'] in (EARLY, RAM, UFS, SPARSE):
        apply_early_return(xnu, meta)
    if meta['profile'] in (RAM, UFS, SPARSE):
        path = xnu/CONSOLE_FILE
        require(path.resolve(strict=True) == path and sha(path) == CONSOLE_SHA, 'unexpected console source')
        patch = HERE/'ram-console.patch'
        data = patch.read_bytes().replace(b'\r\n', b'\n')
        for flags in (['--check'], [], ['--check','--reverse']):
            sp.run(['git','apply','--whitespace=nowarn',*flags,'-'],cwd=xnu,input=data,check=True)
        meta['ram_console'] = dict(before=CONSOLE_SHA, after=sha(path), patch=sha(patch))
    if meta['profile'] == UFS:
        from pudding_ufs import install
        meta['ufs'] = install(xnu)
    if meta['profile'] == SPARSE:
        from sparse_trial import install
        meta['sparse'] = install(xnu)
    # Kconfig disables startup, but the build still compiles every driver. Use the
    # upstream syntax-test declarations only in this local, offline diagnostic tree.
    board = xnu/'bsd/dev/board'
    cfg=(h/'build/boards/kconfig.h').read_text()
    for feature in ('QCOM_UFS','MODEM_SM8850','AUDIO_DSP','REAR_DISPLAY','ADRENO_GEN8','WIFI_PEACH','TOUCH_SYNAPTICS'):
        require(f'#define CONFIG_{feature} 0' in cfg.splitlines(), 'diagnostic config changed: '+feature)
    require('.features = 0,' in (h/'build/boards/board_table.h').read_text(), 'diagnostic board has changed')
    declarations={'sm8850_adsp_graph.h':['spk'],'sm8850_adsp_graph_rec.h':['rec'],'sm8850_adsp_voice.h':['vrx','vtx']}
    for name, parts in declarations.items():
        with (board/name).open('x') as f:
            f.write('/* Diagnostic compile only. No calibration. */\n#include "kconfig.h"\n#if CONFIG_MODEM_SM8850 || CONFIG_AUDIO_DSP\n#error Real audio calibration required\n#endif\n')
            for g in parts:
                f.write(f'static const uint32_t adsp_{g}_graph_open[1] = {{ 0 }};\nstatic const uint32_t adsp_{g}_graph_cfg[1] = {{ 0 }};\n')
                f.write(f'static const struct {{ uint32_t subgraph, to, at, words; }} adsp_{g}_graph_parts[1] = {{ {{ 0, 0, 0, 0 }} }};\n')
    # Build from the independently assembled source archive. Preserve the supplied
    # build.sh and all original references. No implicit downloads on missing inputs.
    recipe=(k/'build.sh').read_text()
    begin=recipe.index('if [ ! -e "$XNU_SRC" ]; then')
    end=recipe.index('# A FocalTech controller',begin)
    recipe=recipe[:begin]+'test -f "$XNU_SRC/bsd/dev/board/synaptics.c" || die "missing Pudding source"\n'+recipe[end:]
    begin=recipe.index('if [ ! -x "$RD/host/bin/migcom" ]')
    end=recipe.index('# The Mach-O tools:',begin)
    recipe=recipe[:begin]+'test -x "$RD/host/bin/migcom" || die "local migcom not found"\n'+recipe[end:]
    begin=recipe.index('if [ ! -d $MACOS26/')
    end=recipe.index('case ${TOOLCHAIN:-} in',begin)
    recipe=recipe[:begin]+'test -d "$MACOS26/System/Library/Frameworks/Kernel.framework/Headers/DriverKit" || die "missing DriverKit"\n'+recipe[end:]
    (k/'build-pudding.sh').write_text(recipe)
    deps=trial/'deps'
    deps.mkdir()
    (deps/'MacOSX26.5.sdk').symlink_to(inputs/'MacOSX26.5.sdk',target_is_directory=True)
    # Copy SDK into the trial rather than altering the local SDK or its permissions.
    shutil.copytree(SDK, deps/'sdk/iPhoneOS16.5.xnu.sdk', symlinks=True)
    (trial/'tmp').mkdir()
    (trial/'home').mkdir()
    (trial/'pudding-build.json').write_text(json.dumps({'xnu':PIN,'hyper':REV,'board':'pudding','diagnostic':True}))
    if os.getuid()==0:
        # This directory did not exist prior to this function. Do not follow links.
        for d,folders,files in os.walk(trial,followlinks=False):
            for name in files+folders:
                os.chown(Path(d)/name,65534,65534,follow_symlinks=False)
        os.chown(trial,65534,65534)
    meta.update(assembled=True, phase='assembled', diagnostic_audio_declarations=list(declarations))
    save(meta)
    print('Assembled',overlay_count,'overlay files and',len(patches),'patches plus four BSD patches',flush=True)
    return trial


def verify_image(path):
    data=path.read_bytes()
    require(len(data)>4096, 'empty kernel')
    magic,cpu,subtype,kind,count,cmdsize,flags,_=struct.unpack_from('<8I',data)
    require((magic,cpu,kind)==(0xfeedfacf,0x100000c,2) and 32+cmdsize<=len(data),'expected ARM64 Mach-O executable')
    segs=[]
    off=32
    for _ in range(count):
        cmd,size=struct.unpack_from('<II',data,off)
        require(size>=8 and off+size<=32+cmdsize,'load command bounds')
        if cmd==0x19:
            name,va,mem,fileoff,stored=struct.unpack_from('<16sQQQQ',data,off+8)
            require(fileoff+stored<=len(data) and stored<=mem,'segment bounds')
            segs.append([name.rstrip(b'\0').decode(),hex(va),mem])
        off+=size
    require(off==32+cmdsize and any(seg[0]=='__TEXT' for seg in segs),'missing text')
    require(b'pudding\0' in data, 'missing Pudding board string')
    return dict(size=len(data),sha256=sha(path),subtype=subtype,segments=segs,architecture='arm64',filetype='MH_EXECUTE')


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--resume',action='store_true',help='incremental build of last assembled tree')
    ap.add_argument('--prepare',action='store_true',help='assemble only')
    ap.add_argument('--jobs',type=int,default=3,choices=range(1,5))
    ap.add_argument('--early-return',action='store_true',help='separate diagnostic variant with bootArgs guard')
    ap.add_argument('--ram-console',action='store_true',help='includes early return and RAM logging without a UART')
    ap.add_argument('--ufs-ro',action='store_true',help='separate RAM console trial with pudding UFS diagnostics')
    ap.add_argument('--sparse-ro',action='store_true',help='read-only 24C69 sparse APFS root in md0')
    args=ap.parse_args()
    profile = SPARSE if args.sparse_ro else UFS if args.ufs_ro else RAM if args.ram_console else EARLY if args.early_return else BASELINE
    inputs,work=paths()
    host=report('host-tools')
    require(host['ready'] and Path(host['build_root'])==work.parent and sha(work/'xnu-deps/host/bin/migcom')==host['migcom_sha256'],'MIG not verified')
    if args.resume:
        meta=report(RECEIPTS[profile])
        trial=Path(meta['trial']).resolve(strict=True)
        require(meta['profile']==profile and meta['phase']!='compiling','wrong profile or running build')
        require(trial.parent==work.parent and trial.name.startswith('trial-') and meta['assembled'],'invalid staging path')
        require(json.loads((trial/'pudding-build.json').read_text())=={'xnu':PIN,'hyper':REV,'board':'pudding','diagnostic':True},'wrong trial')
    else:
        meta={'created':now(),'phone_tested':False,'boot_image':False,'profile':profile,'attempts':[]}
        trial=assemble(inputs,meta)
    if profile == UFS:
        from pudding_ufs import verify
        verify(trial/'xnu', meta['ufs'])
    if profile == SPARSE:
        from sparse_trial import verify
        verify(trial/'xnu', meta['sparse'])
    if profile in (RAM, UFS, SPARSE):
        require(meta['ram_console']['patch'] == sha(HERE/'ram-console.patch') and
                meta['ram_console']['after'] == sha(trial/'xnu'/CONSOLE_FILE), 'RAM console patch or source changed')
    if profile in (EARLY, RAM, UFS, SPARSE):
        require(meta['early_return']['patch']==sha(HERE/'early-return.patch'), 'guard patch changed, rebuild from scratch')
    expected = meta['early_return']['after'] if profile in (EARLY, RAM, UFS, SPARSE) else RETURN_SHA
    require(sha(trial/'xnu'/RETURN_FILE)==expected, 'wrong loader return source for profile')
    if args.prepare:
        return
    env=build_env(inputs,work)
    env.update(HOME=str(trial/'home'), TMPDIR=str(trial/'tmp'), DARWIN_RENOIR=str(work),
               XNU_SRC=str(trial/'xnu'), XNUDEPS=str(trial/'deps'), DARWIN_SDK=str(SDK),
               KCONFIG_FRAGMENTS='bringup pudding', KERNEL_CONFIG='DEVELOPMENT', TOOLCHAIN='cctools',
               XNU_ARCH='arm64', JOBS=str(args.jobs), PEACH_OBJECT='', TZ='Asia/Shanghai')
    log=OUT/(trial.name+'-'+str(len(meta['attempts'])+1)+'.log')
    meta.pop('kernel',None)
    attempt={'started':now(),'jobs':args.jobs,'log':log.name}
    meta['attempts'].append(attempt)
    meta['phase']='compiling'
    save(meta)
    started=time.monotonic()
    print('Building',trial,'log',log.name,flush=True)
    with log.open('x') as stream:
        proc=sp.run(['bash','kernel/build-pudding.sh'],cwd=trial/'hyper',env=env,preexec_fn=limited,stdin=sp.DEVNULL,stdout=stream,stderr=sp.STDOUT)
    attempt.update(ended=now(),seconds=round(time.monotonic()-started,1),exit=proc.returncode)
    meta['phase']='failed' if proc.returncode else 'linked_pending_validation'
    lib=trial/'deps/sdk/iPhoneOS16.5.xnu.sdk/usr/local/lib/kernel'
    meta['archives']={p.name:p.stat().st_size for p in (lib/'libfirehose_kernel.a',lib/'libpthread_kext.a') if p.is_file() and p.stat().st_size>0}
    save(meta)
    print(attempt, meta['archives'],flush=True)
    if proc.returncode:
        raise SystemExit(proc.returncode)
    path=(trial/'xnu/BUILD/obj/mach.development.bcm2837').resolve(strict=True)
    require(path.is_relative_to(trial/'xnu/BUILD') and len(meta['archives'])==2,'check kernel link outputs')
    meta['kernel']=verify_image(path)
    meta['kernel']['file']=str(path)
    meta['phase']='linked_diagnostic'
    save(meta)
    print(meta['kernel']['sha256'],meta['kernel']['size'], 'bytes; no phone test')


if __name__=='__main__':
    main()
