"""Prepare a local XNU tree from a checked GitHub archive. No network, commits or phone I/O."""
from pathlib import Path
import hashlib
import json
import subprocess as sp
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
REFS = HERE.parent / 'refs'
BASE = Path('/opt/work/ios27_mi17')
PIN = 'ac9718fb1af618d5ce8678d0dc6e8a58f252216f'
ARCHIVE = REFS / 'xnu-ac9718f.tar.gz'
SHA = '577f4a220304296332e28c802779e7b5e6a27a46812315aacf61c0269a03e12a'
HYPER = BASE / 'hyper-90a5447'
ONE = REFS / 'onepluspad-2pro-macos/kernel/patches/xnu-12377.121.6'


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def main():
    with ARCHIVE.open('rb') as f:
        require(hashlib.file_digest(f, 'sha256').hexdigest() == SHA, 'unexpected XNU download')
    require('UPSTREAM_COMMIT=' + PIN in (HYPER / 'kernel/UPSTREAM').read_text().splitlines(), 'pin mismatch')
    dest = Path(tempfile.mkdtemp(dir=BASE, prefix='pudding-src-'))
    print('staging:', dest, flush=True)
    prefix = 'xnu-' + PIN
    with tarfile.open(ARCHIVE, 'r:gz') as tar:
        entries = tar.getmembers()
        require(tar.pax_headers.get('comment') == PIN, 'archive comment differs from expected revision')
        require(all(e.name.split('/')[0] == prefix and '..' not in Path(e.name).parts for e in entries), 'archive path')
        tar.extractall(dest, filter='data')
    xnu = dest / prefix
    require((xnu / 'bsd/kern/syscalls.master').is_file(), 'missing XNU BSD sources')
    manifest = {'tree': str(xnu), 'xnu': PIN, 'archive_sha256': SHA, 'applied': [], 'reference_check_only': {}}
    # Only BSD file-descriptor / filesystem compatibility patches, in original order.
    candidates = [ONE / 'sm8750/k273' / p for p in ('0001-darwin26-syscalls.patch', '0002-k273-pipe2-retval-abi.patch', '0003-k273-pipe2-clofork.patch')]
    candidates.append(ONE / 'local/bsd-complete-darwin26-clofork-and-at-syscall-semantics.patch')
    # On a pristine tree, check source contexts only, not the usability of any complete patch set.
    hyper = HYPER / 'kernel/patches'
    series = dict.fromkeys(s.split()[0] for s in (hyper / 'series').read_text().splitlines() if s.strip() and not s.lstrip().startswith('#'))
    for name in series:
        patch = hyper / name
        require(patch.is_file() and patch.parent == hyper, f'bad upstream patch {name}')
        proc = sp.run(['git', 'apply', '--check', '--whitespace=nowarn', str(patch)], cwd=xnu, text=True, capture_output=True)
        manifest['reference_check_only'][name] = 'context ok' if proc.returncode == 0 else proc.stderr[:300]
    for patch in candidates:
        # Git for Windows checks patches out as CRLF; use the pinned LF blob instead.
        repo = REFS / 'onepluspad-2pro-macos'
        rev = '94cd13703865b95eb3c423ec67ae5f2415cc6c8c'
        blob = sp.check_output(['git', '-C', str(repo), 'cat-file', 'blob', rev + ':' + patch.relative_to(repo).as_posix()])
        require(patch.read_bytes().replace(b'\r\n', b'\n') == blob, 'changed patch input: ' + patch.name)
        args = ['git', 'apply', '--whitespace=nowarn']
        proc = sp.run(args + ['--check'], cwd=xnu, input=blob, capture_output=True)
        if proc.returncode:
            manifest['stopped'] = [patch.name, proc.stderr.decode('utf-8', 'replace')[:600]]
            break
        sp.run(args, cwd=xnu, input=blob, check=True)
        manifest['applied'].append({'file': patch.name, 'sha256': hashlib.sha256(blob).hexdigest()})
    manifest['checks_after_bsd'] = {}
    for name in series:
        check = sp.run(['git', 'apply', '--check', '--whitespace=nowarn', str(hyper / name)], cwd=xnu, text=True, capture_output=True)
        manifest['checks_after_bsd'][name] = 'context ok' if not check.returncode else check.stderr[:300]
    data = json.dumps(manifest, indent=2) + '\n'
    (dest / 'xnu-status.json').write_text(data)
    out = HERE / 'out'
    out.mkdir(exist_ok=True)
    (out / 'xnu-status.json').write_text(data)
    print(data)
    require(len(manifest['applied']) == len(candidates), 'incomplete BSD patch queue; see report')


if __name__ == '__main__':
    main()
