# pudding-ios — Xiaomi 17 纯 UniXNU 引导 + 独立分区

Xiaomi 17（pudding，SM8850）iOS 27.3 移植，**纯 UniXNU 方案引导**，
不保留 hackios loader 混合路线。

## 引导方案：纯 UniXNU + 独立分区

- **独立分区固化**：GPT 已改并备份。`userdata` sda34 约 119.87GB（安卓），
  `unixnu` sda35 128GB（iOS），sda33 是 `super` 不要动。
- **根镜像**：按 UniXNU SHNGROOT v1 布局构建（OS 窗口 0x100000，
  SystemOS 1MiB 对齐），解密的 iOS 27.3 OS + SystemOS 已 dd 进 sda35
  并回读校验通过。
- **启动链**：UniXNU payload 布局（embedded UNXNFAT1，96MB FAT32 payload
  只装 kernel/ADT/TOM，`/hakios` 用户态在 sda35 APFS 上），
  `rd=ufsroot0 ufsroot=unixnu`，sweet_ufs extents 指向 sda35 内的
  OS 窗口，APFS System 卷直接挂载。
- **当前状态**：RAM boot 验证已进桌面，未刷 boot_b/recovery_a，未切槽；
  入口固化（recovery_a 优先于 boot_b）待验证后选定。
- **调试**：CDC 串口（COM10）单进程前台抓取 + boot 同进程，
  panic 自动复位回安卓（USB 调试已开，adb 重启进 fastboot）。

## 进展（2026-12-29）

### v21–v23：启动链打通
- v21：CDC 提前到 mountroot 前；APFS-DIAG 定位 mountroot EINVAL：
  APFS 在整分区头读 NXSB magic 全零，SHNGROOT OS 窗口偏移未应用。
- v22：sweet_ufs 在 want=unixnu 时也加载 extents，APFS System 卷挂上，
  launchd/SpringBoard/backboardd 起来；Wi-Fi pcie 抢 bank80 致
  SWEET UFS 0x28 读循环复现。
- v23：radio_smmu 不抢被 UFS group 115 占用的 bank80，0x28=0、无 panic；
  但无画面、SpringBoard 反复重启。

### v24–v26：GPU 方向排查（未治住）
- gpu_recover / swap / fence 方向均未让桌面上屏，SpringBoard 仍循环。

### v27：进桌面（Kimi 定位三处根因）
- SpringBoard 循环：AVFlashlight hasFlashlight=false 在 init abort。
  修：内嵌 dylib hook hasFlashlight=YES，只注入 SpringBoard，不改 sda35。
- 黑屏：桌面 surface 为 RGhA fp16，direct/CPU fallback 只收 BGRA。
  修：内核 RGhA→BGRA staging 转换。
- GPU hang 触发源 iconservicesagent，BoardGPU 隔离。
- 实机出画面进桌面，native Metal（metal_m2v=0）。

### v28：触摸
- synaptics 写死 bank80 被 UFS bypass 占而停；改找空闲 bank，
  实测选 bank79，Wi-Fi 随之成功共享 bank79。
- 实机确认触摸可用，0x28=0、无 panic。

### v29：6 核 + iPhone 布局
- cpus=6 成功（此前 cpus=1 单核特别卡），SpringBoard startup 4.36s。
- 改 iPhone 布局（model=iPhone17,2，ArtworkDeviceIdiom=phone，
  此前是 iPad 布局）。
- 壁纸、灵动岛回来；仍卡，RGhA 每帧转换约 11ms；
  去掉 iconservices 硬隔离后 GPU hang 复发、图标白。

## 下一步
- 五件套（振动→扬声器→Wi-Fi→蓝牙→蜂窝）合并；
  v30 全加版开不了机，待二分；蜂窝缺 modem/EFS 固件（安卓只读拉）。
- 入口固化、var 持久、功耗探针待处理。

## 仓库内容（只留两类）
- **构建根镜像**：`root-image/` + 根目录 unpack/patch/sb/audio 脚本。
- **编内核**：`kernel/` + 根目录 prepare_xnu/kernel_*/pudding_ufs* 脚本。
- DSU / hackios loader 旧东西已删除，只留纯 UniXNU。
- **不含苹果二进制**（无 IPSW/APFS/DMG/macho/dylib），不含固件/EFS；
  镜像与固件自己从自己设备/IPSW 准备。
