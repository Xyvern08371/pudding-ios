"""Apply the read-only SWEET driver in a clean kernel_trial tree only."""
from pathlib import Path
import subprocess as sp
from build_probe import HERE, require
from kernel_inputs import sha

PATCHES = Path('/opt/work/ios27_mi17/refs/data-a-live/xnu/patches')
DTB = HERE.parent/'phone/pudding-live.dtb'
DRIVER = 'bsd/dev/sweet_ufs.c'
IO = 'iokit/bsddev/IOKitBSDInit.cpp'
TRACK = [DRIVER, IO, 'bsd/conf/files']


def board():
    hc = '/soc/ufshc@1d84000'
    smmu = '/soc/apps-smmu@15000000'
    def cells(node, name):
        out = sp.check_output(['fdtget', '-t', 'x', DTB, node, name])
        return [int(s, 16) for s in out.split()]
    require(cells(hc, 'reg')[:4] == [0, 0x1d84000, 0, 0x3000], 'unexpected HC')
    require(cells(smmu, 'reg') == [0, 0x15000000, 0, 0x100000], 'unexpected SMMU')
    require(cells(hc, 'iommus') == cells(smmu, 'phandle') + [0x60, 0], 'unexpected stream')
    return sha(DTB)


def sources(xnu):
    return {p: sha(xnu/p) for p in TRACK}


def verify(xnu, meta):
    require(meta['dtb'] == board() and meta['sources'] == sources(xnu), 'review UFS trial inputs')
    require(meta['probe'] == sha(HERE/'pudding_ufs_probe.h'), 'reassemble after probe changes')


def install(xnu):
    dt = board()
    p28 = PATCHES/'0028-sweet-ufs-root-device.patch'
    p34 = PATCHES/'0034-sweet-ufs-dma-above-4g.patch'
    require(sha(p28) == '249f468e5c85bfa53f4005f5c1c669004462d424dd95b612268091a73e13cecc', '0028 changed')
    require(sha(p34) == 'e1e76854114d882db815889b3109d27fe63abc839c3ef4bcf235d32ca36eec7f', '0034 changed')
    # Last hunk in 0034 presumes write support from 0030. Never apply 0030.
    for data in [p28.read_bytes(), p34.read_bytes().split(b'@@ -580,')[0]]:
        for opts in [['--check'], []]:
            sp.run(['git','apply',*opts,'-'], input=data,cwd=xnu,check=True)
    probe = HERE/'pudding_ufs_probe.h'
    io = (xnu/IO).read_text()
    start = io.index('#if defined(ARM64_BOARD_CONFIG_SWEET)')
    end = io.index('#endif', start) + len('#endif')
    io = io[:start] + io[end:]
    anchor = '\t\tdidRam = 1;'
    require(io.count(anchor) == 1 and io.count('if (!didRam)') == 1, 'unexpected RAM disk guard')
    io = io.replace(anchor, '''\t\textern void pudding_ufs_probe(void);
\t\tpudding_ufs_probe();
''' + anchor)
    require(io.index('if (!didRam)') < io.index('pudding_ufs_probe();') < io.index(anchor), 'unreachable probe')
    (xnu/IO).write_text(io)
    src = (xnu/DRIVER).read_text()
    src = src[src.index('#include <sys/param.h>'):src.index('#endif /* ARM64_BOARD_CONFIG_SWEET')]
    src = src.replace('assert(len <= BOUNCE_SIZE);', '''/* Permit only TEST UNIT READY and READ(10). */
\tif (!((cdb_len == 6 && cdb[0] == 0 && !len) ||
\t    (cdb_len == 10 && cdb[0] == 0x28 && len && len <= BOUNCE_SIZE &&
\t    len == ((uint32_t)cdb[7] * 256 + cdb[8]) * UFS_BLOCK))) {
\t\treturn EROFS;
\t}''')
    src = src.replace('lba > UINT32_MAX || count >', '!count || lba > UINT32_MAX || count - 1 > UINT32_MAX - lba || count >')
    src = src.replace('nent * esz > BOUNCE_SIZE', 'nent > BOUNCE_SIZE / esz')
    src = src.replace('if (last < first)', 'if (!first || last < first || last > UINT32_MAX)')
    src = src.replace('if (((su.dma_pa', 'if (su.dma_pa > (1ull << 36) - DMA_SIZE) { return ENXIO; }\n\tif (((su.dma_pa')
    src = src.replace('#include <vm/vm_kern.h>', '#include <vm/vm_kern.h>\n#include <vm/vm_kern_xnu.h>')
    src = src.replace('KMA_PERMANENT', 'KMA_KOBJECT')
    src = src.replace('0640,', '0400,')
    # No root selector, writable support, /userdata fallback or DMA dispatch in this profile.
    src = src[:src.index('\tDTEntry node;')] + '''\tint error;
\tconst char *want = "pudding-apfs";
\tsu.regs = ml_io_map(0x01d84000, 0x3000);
\tif (!su.regs) { return ENXIO; }
''' + src[src.index('\tif (kmem_alloc_contig'):]
    src = src[:src.index('/* Root device for')] + probe.read_text()
    src = src.replace('static int\nsweet_ufs_init(void)', 'static int __unused\nsweet_ufs_init(void)')
    require('userdata' not in src and 'ufsrw' not in src and src.count('sweet_ufs_init(') == 1, 'unexpected UFS entry')
    (xnu/DRIVER).write_text('/* Pudding trial, data-a-live 0028 + 0034. DMA disabled. */\n'+src)
    return dict(dtb=dt,probe=sha(probe),sources=sources(xnu),dma=False,commands=False,
                inputs={p.name:sha(p) for p in [p28,p34]})
