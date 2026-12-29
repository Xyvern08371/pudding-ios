# 根镜像构建（纯 UniXNU / 独立分区）

只含构建脚本，**不含任何苹果二进制**（无 IPSW/APFS/DMG/dylib/镜像）。
iOS 镜像需自己从自己的 IPSW 解密。

## 分区
- `userdata` sda34 约 119.87GB（安卓），`unixnu` sda35 128GB（iOS），
  sda33 是 `super` 不要动。改 GPT 前先完整备份并校验。
- 根镜像 dd 进 sda35 后回读校验 sha256。不要 `fastboot flash userdata`。

## 步骤
1. 解包解密：仓库根目录 `unpack_24c69.sh`（iPhone18,3 27.3 24C69）。
2. 系统 APFS 处理：`patch_24c69_fips_metal.sh`（prune + native Metal，
   HakiosMetal 进 /hakios）、`patch_24c69_fips.sh`。
3. /hakios 用户态：`build_24c69_sb_root.sh`（libhakios-sb）、
   `build_24c69_sb_torch_fix.sh`、`build_hakios_audio_24c69.sh`、
   `find_sb_symbols_24c69.py`、`gen_hostclock_24c69.py`、
   `gen_pudding_audio_headers.py`（音频头需自己设备拉的校准文件，不入库）。
4. 打 SHNGROOT 根镜像：
   `python3 root-image/build_shngroot.py --os <system.apfs> --systemos <cryptex-os.dmg>`
   manifest 在 0，OS 窗口 0x100000，SystemOS 1MiB 对齐。
5. dd 进 sda35 并回读校验。root 卷 UUID 填进 `kernel/board.toml.example`
   的 `root_match_volume_uuid`（换成你自己镜像的 UUID）。
