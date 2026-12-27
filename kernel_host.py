"""Build the local MIG tools from the pinned cross-platform sources. No network/device access."""
import json
import os
from pathlib import Path
import subprocess as sp
import time
from datetime import datetime
from build_probe import OUT, require, REV
from kernel_inputs import checked_dir, report, SOURCES, sha


def paths():
    config = report('kernel-inputs')
    require(config['hyper'] == REV, 'unexpected ios-hyper version')
    root = checked_dir(config['root'], 'pudding-build-')
    inputs = root/'inputs'
    work = root/'work'
    for d in [inputs, work]:
        require(d.resolve(strict=True) == d and d.is_dir(), 'expected ordinary directory: '+str(d))
    return inputs, work


def build_env(inputs, work):
    return dict(PATH='/usr/bin:/bin', HOME=str(work), TMPDIR=str(work/'tmp'), LC_ALL='C',
                LD_LIBRARY_PATH=str(inputs/'llvm/usr/lib/x86_64-linux-gnu'),
                XNU_CLANG_DIR=str(inputs/'llvm/usr/lib/llvm-20/bin'),
                THEOS=str(inputs/'theos'), PYTHONDONTWRITEBYTECODE='1', GIT_TERMINAL_PROMPT='0')


def limited():
    if os.getuid() == 0:
        os.setgroups([])
        os.setgid(65534)
        os.setuid(65534)
    os.umask(0o077)


def execute(args, cwd, env, log, timeout=120):
    result = sp.run(args, cwd=cwd, env=env, stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.STDOUT,
                    preexec_fn=limited, timeout=timeout, text=True, errors='replace')
    log.write('$ ' + ' '.join(map(str,args)) + '\n' + result.stdout + '\n')
    log.flush()
    if result.returncode:
        raise SystemExit(f'{args[0]} failed ({result.returncode})\n{result.stdout[-2000:]}')
    return result.stdout.strip()


def main():
    inputs,work = paths()
    env = build_env(inputs, work)
    start = time.monotonic()
    meta = {'build_root':str(work.parent), 'started':datetime.now().astimezone().isoformat(), 'ready':False}
    migsrc = inputs/('bootstrap_cmds-'+SOURCES['bootstrap_cmds'][0])/'migcom.tproj'
    host = work/'xnu-deps/host/bin'
    gen = work/'mig-src'
    tools = inputs/'theos/toolchain/linux/iphone/bin'
    with (OUT/'host-compile.log').open('w') as log:
        def run(*args, cwd=work):
            return execute(args, cwd, env, log)
        run('mkdir','-p',host,gen,work/'tmp')
        run('bison','-y','-d','-o',gen/'parser.c',migsrc/'parser.y')
        run('flex','-o',gen/'lexxer.c',migsrc/'lexxer.l')
        # Keep EXTRA_DIST (including the legacy handler.c) out of migcom_SOURCES.
        units = ('error','global','header','mig','routine','server','statement','string','type','user','utils')
        run('cc','-std=gnu11','-O2','-DMIG_VERSION="bootstrap_cmds-138"','-I',migsrc,'-I',gen,
            '-I',migsrc.parent/'compat/non_apple',*(migsrc/(unit+'.c') for unit in units),
            gen/'parser.c',gen/'lexxer.c','-o',host/'migcom')
        run('install','-m','755',migsrc/'mig.sh',host/'mig')
        meta['migcom'] = run(host/'migcom','-version')
        require('bootstrap_cmds-138' in meta['migcom'],'bad MIG version')
        for name in ['unifdef','tcsh']:
            if not (host/name).is_symlink():
                run('ln','-s','/usr/bin/'+name,host/name)
        for name in ['AvailabilityVersions','libdispatch','libpthread']:
            target = work/'xnu-deps'/name
            if not target.is_symlink():
                run('ln','-s',inputs/(name+'-'+SOURCES[name][0]),target)
        meta['cc'] = run(Path(env['XNU_CLANG_DIR'])/'clang','--version').splitlines()[0]
        meta['linker'] = run(tools/'ld','-v').splitlines()[0]
        sample = gen/'smoke.c'
        run('python3','-c',"from pathlib import Path; Path('smoke.c').write_text('unsigned f(unsigned x) { return __builtin_clzg(x,32); }\\n')",cwd=gen)
        run(Path(env['XNU_CLANG_DIR'])/'clang','-target','arm64-apple-darwin','-ffreestanding','-c',sample,'-o',gen/'smoke.o')
        run(tools/'ld','-arch','arm64','-r','-o',gen/'combined.o',gen/'smoke.o')
        meta['relocatable'] = run('file','-b',gen/'combined.o')
        require('arm64' in meta['relocatable'], 'ld64 smoke test failed')
        meta.update(ready=True, migcom_sha256=sha(host/'migcom'), seconds=round(time.monotonic()-start,2))
    text = json.dumps(meta,indent=2)+'\n'
    (OUT/'host-tools.json').write_text(text)
    print(text)


if __name__=='__main__':
    main()
