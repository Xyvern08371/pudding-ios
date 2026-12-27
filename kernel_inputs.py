"""Stage a new local, offline dependency set. No install, Git commit, or device access."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import tarfile
import tempfile
from build_probe import OUT, HERE, HYPER, REV, require

BASE = Path('/opt/work/ios27_mi17')
REFS = HERE.parent / 'refs'
SOURCES = {
    'AvailabilityVersions': ('5d9baee345b3bc72b26c71adc65f94f2d5e9ced2','0349d09854566e1f2539f877151db697b7ce08e026aa9c8a74c2a56a74290097'),
    'libdispatch': ('a641558f447659d90ad002ef0ee6f0212273fbfc','20f2d9a761c988d087becea80e8fbb1389554446f09d1854256b4e373dff33c9'),
    'libpthread': ('a6c70ca0e544347a0377babf748f831577ec24f9','216360dcfdd7228294faeea6612aaa4967aa64a04dcbd06327d4408f26c38f7c'),
    'bootstrap_cmds': ('f337e600741638896fb6056ce87c6479f74b89a3','aba7ae76ecfc18e895f6f40c39d2b0bdd330aa535bb8bf9703d08b13772be6d0')}
CCTOOLS_SHA = 'a72a7a577e2fbe2838b6b5e9c72034fa7d114af96f0e1d4b016f18730ce4056e'
SDK_SHA = 'e3dfe99521e8587b1eb820c5d8e21fa3721e629c8fe61e9ea4a89315ae249190'
SDK = Path('/opt/work/xcode/sdk16/iPhoneOS16.5.sdk')


def sha(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def report(name):
    return json.loads((OUT / (name+'.json')).read_text())


def checked_dir(p, prefix):
    path = Path(p).resolve(strict=True)
    require(path.parent == BASE and path.name.startswith(prefix), f'unexpected location {path}')
    return path


def extract(p, dest, expected, prefix, commit=None):
    require(sha(p) == expected, 'checksum mismatch: '+p.name)
    dest.mkdir(exist_ok=True, parents=True)
    with tarfile.open(p, 'r:*') as archive:
        if commit:
            require(archive.pax_headers.get('comment') == commit, 'wrong commit: '+p.name)
        count = 0
        for entry in archive:
            name = entry.name.removeprefix('./')
            if not (name == prefix or name.startswith(prefix+'/')):
                continue
            require('..' not in Path(name).parts and not Path(name).is_absolute(), name)
            archive.extract(entry, dest, filter='data')
            count += 1
        require(count > 0, 'no files under '+prefix)
    print(p.name, count, 'entries staged', flush=True)


def main():
    require((SDK/'usr/include/stdint.h').is_file(), 'missing iPhoneOS headers')
    root = Path(tempfile.mkdtemp(prefix='pudding-build-', dir=BASE))
    print('Build root',root,flush=True)
    stage = checked_dir(report('probe-status')['stage'], 'pudding-board-')
    llvm = checked_dir(report('llvm20')['directory'], 'local-llvm20-')
    require(report('probe-status')['hyper'] == REV and sha(stage/'drivers/board/synaptics.c') == 'f38a27da7c265cbe01729ad29e93f4aca9c7ffef94a67065de78977032763fa0', 'rebuild diagnostic board first')
    deps = root/'inputs'
    for name,(rev,digest) in SOURCES.items():
        stem = name+'-'+rev
        extract(REFS/'kernel-sources'/(stem+'.tar.gz'),deps,digest,stem,rev)
        (deps/name).symlink_to(stem, target_is_directory=True)
    extract(REFS/'iOSToolchain-x86_64-test-210562a.tar.xz',deps/'theos/toolchain',CCTOOLS_SHA,'linux/iphone')
    extract(REFS/'mac26-kernel-headers.tar.xz',deps,SDK_SHA,'MacOSX26.5.sdk/System/Library/Frameworks/Kernel.framework')
    require((deps/'MacOSX26.5.sdk/System/Library/Frameworks/Kernel.framework/Headers/DriverKit/OSObject.h').is_file(),'incomplete DriverKit')
    tools = deps/'theos/toolchain/linux/iphone/bin'
    for tool in ['ld','nm','otool','strip','lipo','libtool','nmedit','ctf_insert','codesign_allocate','install_name_tool']:
        require((tools/tool).is_file() and os.access(tools/tool,os.X_OK), 'missing cctool: '+tool)
    shutil.copytree(llvm, deps/'llvm', symlinks=True)
    # Transfer the tested board and a copy of SDK inputs so upstream build scripts never change originals.
    shutil.copytree(stage, deps/'hyper', symlinks=True, ignore=shutil.ignore_patterns('donor-popsicle','__pycache__'))
    shutil.copyfile(HERE/'diagnostic.config',deps/'hyper/arch/arm64/configs/kconfig/pudding.config')
    for package in ('autoconf','automake','autotools-dev'):
        (deb,) = (BASE/'build-inputs/auto').glob(package+'_*_all.deb')
        metadata = sp.check_output(['apt-cache','show',package],text=True)
        require('SHA256: '+sha(deb) in metadata.splitlines(), 'APT checksum: '+package)
        sp.run(['dpkg-deb','--extract',deb,deps/'autotools'],check=True)
    # No external code gets to run as the WSL administrator. Only this new scratch dir is writable.
    scratch = root/'work'
    scratch.mkdir(mode=0o700)
    if os.getuid()==0:
        os.chown(scratch,65534,65534)
    root.chmod(0o711)
    meta={'root':str(root),'hyper':REV,'compiler':report('llvm20')['compiler'],'cctools_sha256_local':CCTOOLS_SHA,
          'sdk_sha256':SDK_SHA,'sources':SOURCES,'board':str(stage),'iphone_sdk':str(SDK)}
    (OUT/'kernel-inputs.json').write_text(json.dumps(meta,indent=2)+'\n')
    print('Inputs ready:',root)


if __name__ == '__main__':
    main()
