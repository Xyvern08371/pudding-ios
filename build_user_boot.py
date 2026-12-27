"""Pudding v5/v6: bounded stage0 -> init -> Darwin exec diagnostic, no shared cache."""
import argparse
import importlib.util
import json
from pathlib import Path
import plistlib
import struct
import subprocess as sp
import tempfile
import zlib
import zipfile

import build_ram_boot as b
from build_probe import require
from ramroot.ramroot import digest
from pudding_ufs import verify

IOS = Path('/opt/work/ios27_mi17/ios27')
SYS = IOS/'system27-min.apfs'
AUX = IOS/'root26-darwin.apfs'
VERSION = 'System/Library/CoreServices/SystemVersion.plist'
PIN = {
    'sbin/launchd': 'd79ad52d802a51459f4b55a7a7bd2a641a1d753b645a4838e4fcf1a8799c27e8',
    'sbin/launchd.darwin': '461064dd14b3a04743454e64c2bd657526f618681777e35cc001fd7f0d58221c',
    'usr/lib/dyld': '48c758ca2937f609c710cd038d1e070863917b72efe38429218a840421e71e4f',
}


def get(image, name):
    data = sp.check_output(['7z','x','-so',image,name])
    require(0 < len(data) < 2 << 20, 'unexpected file size: '+name)
    return data


def volume(work, label, files, dirs, links):
    root = work/label
    root.mkdir()
    for name in dirs:
        (root/name).mkdir(parents=True,exist_ok=True)
    for name,data in files.items():
        file = root/name
        file.parent.mkdir(parents=True,exist_ok=True)
        file.write_bytes(data)
        file.chmod(0o755 if name.startswith(('bin/','sbin/')) or name=='usr/lib/dyld' else 0o644)
    for name,target in links.items():
        (root/name).symlink_to(target)
    out = work/(label+'.apfs')
    sp.run(['python3','-B',b.HYPER/'tools/apfs/mkapfs.py','-o',out,f'{label}={root}'],check=True)
    require(out.stat().st_size <= 16 << 20, 'diagnostic volume size')
    for name,data in files.items():
        require(get(out,name)==data,'APFS readback failed: '+name)
    for name,target in links.items():
        require(get(out,name)==target.encode()+b'\0','link target: '+name)
    raw=out.read_bytes()
    require(struct.unpack_from('<4sIQ',raw,32)==(b'NXSB',4096,len(raw)//4096) and not len(raw)%16384,'bad volume')
    return raw,dict(name=label,sha256=digest(raw),size=len(raw),files={k:digest(v) for k,v in files.items()},links=links)


def guest_properties(adt):
    """Only supply the four guest board descriptors. Keep Pudding hardware nodes intact."""
    spec=importlib.util.spec_from_file_location('board_reader',b.HYPER/'arch/arm64/boot/mkidentity.py')
    reader=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reader)
    member='Firmware/all_flash/DeviceTree.v57ap.im4p'
    with zipfile.ZipFile(b.HERE.parents[1]/'iPhone18,3_27.3_24C69_Restore.ipsw') as z:
        raw=z.read(member)
    require(digest(raw)=='9a6e1999b5a9735b07ab892033902b4e0e3ac53dd7b9741be79672cfabb932a3','unexpected device tree')
    source=dict(reader.parse(reader.unwrap(raw))[0][0])
    props={k:source[k] for k in ('compatible','model','target-type','target-sub-type')}
    require(props['compatible'].split(b'\0')[0]==b'V57AP' and props['model']==b'iPhone18,3\0','guest type')
    (old,children),end=reader.parse(adt)
    require(end==len(adt) and not set(props).intersection(dict(old)),'unexpected baseline ADT')
    stub=struct.pack('<32sI',b'hakios-placeholder',0)
    require(old[1]==('hakios-placeholder',b'') and adt[56:92]==stub,'unexpected root placeholder')
    fields=b''.join(struct.pack('<32sI',k.encode(),len(v))+v+b'\0'*(-len(v)%4) for k,v in props.items())
    result=struct.pack('<I',len(old)-1+len(props))+adt[4:56]+fields+adt[92:]
    (new,newchildren),end=reader.parse(result)
    require(end==len(result) and children==newchildren and new==old[:1]+list(props.items())+old[2:],'ADT roundtrip')
    return result,dict(source=member,source_sha256=digest(raw),compatible=props['compatible'].rstrip(b'\0').decode().split('\0'),
                       model=props['model'].rstrip(b'\0').decode(),target=props['target-type'].rstrip(b'\0').decode())


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--v6',action='store_true')
    v6=parser.parse_args().v6
    tag='v6' if v6 else 'v5'
    meta = json.loads((b.OUT/'kernel-ufs-ro.json').read_text())
    require(meta['phase']=='linked_diagnostic' and not meta['ufs']['dma'] and not meta['ufs']['commands'],'wrong profile')
    verify(Path(meta['trial'])/'xnu',meta['ufs'])
    kernel = Path(meta['kernel']['file']).read_bytes()
    require(digest(kernel)=='9a79beccc03c0db545b3d61fce5d0914afe9a76fd08713b5e09a4f1bc1f36310','expected v4 kernel')
    require(kernel.count(b'XNULDRST')==1,'return slot')
    volumes=json.loads((b.OUT/'ios27-volume-status.json').read_text())['apfs_artifacts']
    for src in (SYS,AUX):
        require(b.sha(src)==volumes[src.name]['sha256'],'source changed: '+src.name)
    system={name:get(SYS,name) for name in (*PIN,VERSION)}
    for name,expected in PIN.items():
        require(digest(system[name])==expected,'unexpected binary: '+name)
    version=plistlib.loads(system[VERSION])
    require((version['ProductVersion'],version['ProductBuildVersion'])==('27.3','24C69'),'version mismatch')
    support={name:get(AUX,name) for name in ('sbin/init','bin/child','etc/motd','etc/rc','share/pattern.bin')}
    require(len(support['sbin/init'])==71152 and zlib.crc32(support['sbin/init'])==0x166f469a,'init changed')
    require([s for s in support['etc/rc'].splitlines() if s and not s.startswith(b'#')]==[b'exec /sbin/launchd.darwin'],'unexpected rc')
    # Only populate the volatile /private/var directory skeleton, no saved data.
    rows=[]
    for row in get(AUX,'etc/var.skel').splitlines():
        fields=row.split(b'\t')
        if len(fields)==5 and fields[0]==b'd' and fields[4].startswith(b'/private/var/'):
            require(b'..' not in fields[4].split(b'/'),'unsafe skeleton entry')
            rows.append(row)
    require(len(rows)>50,'missing ramfs skeleton')
    support['etc/var.skel']=b'\n'.join(rows)+b'\n'
    img=b.OUT/f'pudding-user-{tag}-boot.img'
    with tempfile.TemporaryDirectory(prefix='pud-user-') as td:
        work=Path(td)
        a,md0=volume(work,'System',system,('dev','hakios','private/var','private/etc','private/tmp','private/preboot','bin',
                    'System/Cryptexes/OS/System/Library/Caches/com.apple.dyld'),
                    {'var':'private/var','etc':'private/etc','tmp':'private/var/tmp'})
        c,md1=volume(work,'hakios',support,(),{})
        pair=work/'pair.bin'
        pair.write_bytes(a+c)
        adt=b.emit_pudding_adt(work,True,True)
        board=None
        if v6:
            adt,board=guest_properties(adt)
            baseline=json.loads((b.OUT/'user-v5.json').read_text())
            require((md0['sha256'],md1['sha256'],digest(kernel),b.sha(b.HERE/'pudding_loader.c'))==
                    (baseline['md0']['sha256'],baseline['md1']['sha256'],baseline['kernel_sha256'],baseline['loader_sha256']),
                    'v5 comparison inputs changed')
        for key in (b'RAMDisk',b'RAMDisk1'):
            marker=key.ljust(32,b'\0')+struct.pack('<IQQ',16,0,0)
            require(adt.count(marker)==1 and adt.index(marker)%4==0,'ADT disk property')
        cmd=b.DEFAULT_CMDLINE+' rd=md0'
        payload,layout=b.pack_sweetxnu(kernel,adt,cmd,len(a)+len(c))
        image=b.build_loader(work,payload,img,pair,md0_bytes=len(a))
    raw=img.read_bytes()
    require(raw[:8]==b'ANDROID!' and len(raw)<=b.FASTBOOT_MAX,'fastboot limit')
    arm=raw[4096:]
    require(len(arm)==struct.unpack_from('<I',raw,8)[0]==struct.unpack_from('<Q',arm,16)[0],'boot envelope')
    off=int(image['payload_offset_in_image'],16)
    rd=(off+len(payload)+4095)&-4096
    require(arm[off:off+len(payload)]==payload and arm[rd:]==a+c,'embedded root check')
    md0['pa']=layout['rd_pa']
    md1['pa']=hex(int(md0['pa'],16)+len(a))
    require(int(md1['pa'],16)+len(c)==int(layout['adt_pa'],16),'static map overlap')
    record=dict(scope='Offline stage0/init and 24C69 exec diagnostic, no shared cache, no jobs or UFS',
                version=version['ProductVersion'],build=version['ProductBuildVersion'],kernel_sha256=digest(kernel),
                loader_sha256=b.sha(b.HERE/'pudding_loader.c'),cmdline=cmd,md0=md0,md1=md1,
                layout=layout,image=image,file=img.name,ramfs_dirs=len(rows),phone_tested=False)
    record.update(board=board,adt_sha256=digest(adt))
    (b.OUT/f'user-{tag}.json').write_text(json.dumps(record,indent=2)+'\n')
    print(img.name,len(raw),digest(raw),md0['pa'],md1['pa'],len(rows))


if __name__=='__main__':
    main()
