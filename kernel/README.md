# 内核构建（纯 UniXNU）

只含构建脚本/补丁/源码，**不含苹果二进制**（无 macho/dylib/固件/EFS）。
固件从自己设备只读拉，不要入库、不要外传 EFS。

## 构建
- 准备 XNU 树：仓库根目录 `prepare_xnu.py`、`kernel_inputs.py`、
  `kernel_host.py`、`kernel_trial.py`。
- sweet_ufs 只读根：`pudding_ufs.py`、`pudding_ufs_root.py`、
  `pudding_ufs_probe.h`、`pudding_font.h`、`devices/pudding/`。
  注意：`ufsroot=unixnu` 时也要加载 extents（v22 修复），否则 APFS
  在分区头读 NXSB 全零。
- 增量重编：`kernel/kernel-rebuild.sh`（改 XNU_SRC/XNUDEPS 路径，
  JOBS 按机器核数）。
- UniXNU 板级配置：`kernel/board.toml.example`（embedded UNXNFAT1、
  `rd=ufsroot0 ufsroot=unixnu`、cpus=6、native Metal metal_m2v=0；
  root UUID 换成自己的）。payload 只装 kernel/ADT/TOM，
  /hakios 在 sda35 APFS 上。只 RAM boot 验证，未刷 boot_b/recovery_a。

## 关键补丁（v22–v29）
- v23：pcie radio_smmu 不抢被 UFS group 115 占用的 SMMU bank80
  （否则 SWEET UFS 0x28 读循环）。
- v27：`kernel/apply_v27.py` + `kernel/avflash_fix.m`
  （AVFlashlight hasFlashlight=YES 内嵌 dylib 只注入 SpringBoard；
  RGhA fp16→BGRA staging；iconservicesagent GPU 隔离）。
  dylib 需自己按 arm64e→pacstrip→ldid 流程编译，不入库。
- v28：synaptics 不写死 bank80，找空闲 bank（实测 79，Wi-Fi 共享）。
  参考 `synaptics-range.patch`。
- CDC 串口驱动：`kernel/cdc/`（驱动源码 + 编译登记摘录，
  含 kern_exec subtype12 补丁）。boot 参数
  `usb_lane0=1 qcom-usb-debug=1 usb_prtcap=1 core0_doze=1`。
