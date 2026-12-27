# 小米 17（pudding / SM8850）移植 iOS 27.3（24C69）实战工作记录与 AI 复刻指南

> **目标读者**：想了解如何将 **iOS 27.3 (`24C69`, iPhone 17 / `iPhone18,3`)** 移植到高通 **骁龙 8 Elite Gen 5（SM8850）** 安卓手机（本记录以小米 17 标准版 `pudding` 为例）的开发者，以及希望借助 **AI 编程助手** 零基础复刻整套流程的玩家。
>
> **核心安全原则**：全程采用 **严格只读 UFS + 纯内存 `fastboot boot`** 方案，**不刷写、不修改手机原厂 A/B 槽位、GPT 分区表或持久化启动分区**。任何时候长按电源键重启，手机都会 100% 原样回到原厂 Android / HyperOS。

---

## 一、当前硬件适配进度总览（截至 v24）

| 模块 | 实现方案 / 驱动 | 状态 | 实机验证备注 |
| :--- | :--- | :--- | :--- |
| **启动链 & 根文件系统** | `pudding_loader.c` + 只读 `sweet_ufs` (`pinfile` extents) | ✅ 已完成 | 纯内存 `fastboot boot`，不改原厂槽位，直接挂载 `userdata` 上的只读 APFS 镜像 |
| **屏幕显示 & 灵动岛** | UEFI Framebuffer + 3x 缩放 (`1206×2622`, `island=2622`, `fb_direct=1`) | ✅ 已完成 | 灵动岛圆润胶囊正常渲染，16 MB `DD_SLOT_TABLES` 支持 3x 直出 |
| **GPU 图形加速** | Adreno 840v2 (`Turnip Vulkan` + `metal2vulkan` + `HakiosMetal`) | ✅ 已完成 | 实机验证通过（`gpu=1 metal=1 metal_m2v=1 fb_double=1 fb_direct=1 park_small=0 gpu8_speed=10`） |
| **触控 & 实体按键** | Synaptics S3910P (`touch-s3910`) + PMK8850/TLMM (`buttons-pmic`) | ✅ 已完成 | 触控、电源键、音量键均实机可用 |
| **CPU 调频 & 防休眠** | SM8850 SCMI 3.03 GHz (`scmi_perf=2`) + `+24h` 常亮注入 | ✅ 已完成 | 8 核满频调度正常，避免黑屏睡死 |
| **硬件背光亮度** | `v10` (`backlight=2 backlight_dma=1`) | ✅ 已完成 | 亮度滑块实机可调 |
| **电池电量 & USB 充电** | `v11` (`vbat=1`) | ✅ 已完成 | 电量显示与充电状态正常 |
| **扬声器音频 & 硬件音量** | SM8850 ADSP + AudioReach SPF + 双 CS35L43 (`v18` 同步 ADSP + `sb_volume_sync.c` v2) | ✅ 已完成 | 桌面发声连贯（24C69 全代码段 19.2 MHz 时钟补丁 `62/110/4/6`）且实体音量键同步生效 |
| **手电筒** | PMH0101 SPMI 闪光灯 (`torch=3`, `sb_flashlight_async.c` v3, `v17`) | ✅ 已完成 | 控制中心/锁屏手电筒实机点亮正常（带 125 mA 安全上限，无卡死） |
| **Wi-Fi（2.4 GHz）** | WCN7880 (`peach`, `nw=1 nw_pk=1 nw_pk_cc=0`, `bd_p3.elf`, `v19`–`v24`) | ✅ 已完成 | 实机扫描 21+ 个 2.4 GHz 热点，支持 WPA2-PSK 及 WPA2/WPA3 混合模式，Safari 正常上网 |
| **Wi-Fi（5 GHz）** | WCN7880 双 MAC DBS (`WMI_INIT` TLV 515+587, `v24`) | ⚠️ 已知问题 | 详见下文「5 GHz 射频前端排查结论」 |
| **蓝牙 / 震动 / 基带 / 相机** | `bluetooth-wcn-uart` / `haptic-cs40l26` / `modem-sm8850` / `camera-sm8850` | ⬜ 待适配 | 下一阶段硬件目标 |

---

## 二、准备环境与核心工具清单

### 1. 硬件与固件前提
- **手机**：已解锁 Bootloader 的高通 SM8850 机型（本例为小米 17 `pudding`，原厂 Android 下只读采集 DTB、分区备份和固件提取）。
- **iOS 固件**：iOS 27.3 (`24C69`) iPhone 17 (`iPhone18,3`) IPSW。
- **参考与借鉴工程**：
  - [`melvincarroz/ios-hyper`](https://github.com/melvincarroz/ios-hyper)（小米 17 Pro Max / `popsicle`，同为 SM8850 平台，提供 XNU 补丁、Adreno 840v2/Turnip/metal2vulkan、ADSP/CS35L43、背光、WCN7880 Wi-Fi 等核心驱动）。
  - [`yechenan/data-a-live`](https://github.com/yechenan/data-a-live)（早期安全只读加载器、RAM 日志蓝屏与启动框架参考）。
  - **UniXNU**（非苹果 ARM64 平台的 XNU 内核移植与启动基础框架）。
  - [`Project-Silicium/Mu-Silicium`](https://github.com/Project-Silicium/Mu-Silicium)（高通 SM8850 平台 UEFI 与底层硬件初始化参考）。
  - **Mesa / Turnip**（高通 Adreno GPU 开源 Vulkan 驱动，为 `metal2vulkan` 图形翻译层提供底层加速）。

### 2. PC 端软件与编译工具链（Windows + WSL2 Ubuntu 24.04）
- **Windows 侧**：
  - Android `platform-tools`（`adb.exe`、`fastboot.exe`）
  - 一键批处理脚本（`.cmd`）：所有 WSL 编译、打包与 `fastboot boot` 都封装成纯 ASCII 批处理脚本（统一 `pushd "%~dp0"` 避免中文路径坑）。
- **WSL2 (Ubuntu 24.04) 侧**：
  - **LLVM / Clang 18+**：交叉编译 AArch64 裸机加载器（`pudding_loader.c`）、XNU 内核以及 Darwin 用户态 `.dylib` / `.driver`。
  - **Theos 工具链 + `iPhoneOS16.5.sdk`**：提供 Darwin 链接器 `ld` 与签名工具 `ldid`。
  - **`pacstrip`**：来自 `ios-hyper/arch/arm64/tools/pacstrip`，用于在非 PAC 环境下剥离/重写 `arm64e` Mach-O 的指针认证指令。
  - **Rust `1.99.1` + `aarch64-apple-ios` target**：编译 `metal2vulkan`（Metal → Turnip Vulkan 图形翻译层）所必需。
  - **Python 3**：自动化构建、ADT（Apple Device Tree）生成、内核源码定点补丁、`dyld_shared_cache` 二进制扫描。

---

## 三、从 0 到完整日常可用（截至 v24）的关键技术路线

### 阶段 1：只读采集与原厂备份（绝对第一步）
1. 在原厂 Android 下备份 13 个核心分区（`boot_a/b`、`init_boot_a/b`、`vendor_boot_a/b`、`dtbo_a/b`、`vbmeta_a/b`、`vbmeta_system_a/b`、`misc`）并保存 SHA-256 校验清单。
2. 只读导出本机 `/sys/firmware/fdt`（设备树 DTB），核对小米 17 (`pudding`) 的屏幕分辨率（`1220×2656` 物理屏）、Framebuffer 基址（`0xFC800000`）、按键 GPIO（如 `volume_up` = TLMM GPIO 101）、SPMI 地址与内存布局。
3. 从手机固件分区只读提取硬件固件到 PC 本地（**不上传 GitHub**）：
   - **GPU 固件**：`gen80200_gmu.bin`、`gen80200_sqe.fw`、`gen80200_aqe.fw`、`gen80200_zap.mbn`
   - **ADSP 音频固件**：`adsp.mdt` / `adsp.b*` / `adsp_dtb.*`
   - **WCN7880 Wi-Fi 固件**：`amss20.bin`、`phy_ucode20.elf`、`aux_ucode20.elf`、`regdb_xiaomi.bin`、`tmel_peach_20.elf`、`bd_p3.elf`、`wlan_mac.bin`

### 阶段 2：只读 UFS 根文件系统 + 点亮 SpringBoard 与 GPU（v1–v11）
- 将 iOS 27.3 最小系统镜像（`system27-min.apfs`）置于 `userdata`，用 `pinfile` 记录物理块区段并在 `sweet_ufs.c` 强制只读挂载，彻底消除早期稀疏内存盘的 `dyld_shared_cache` 缺页。
- 在 ADT 中规避 ExclaveOS 报错，启用 `island=2622` 3x 缩放，编译并接入 Turnip Vulkan + `metal2vulkan` + `HakiosMetal`（`gpu8_speed=10`、`park_small=0`、`fb_direct=1` + 16 MB `DD_SLOT_TABLES`），同步点亮硬件背光（`v10`）和电池电量（`v11`）。

### 阶段 3：ADSP 音频、手电筒与硬件音量（v14–v18）
- **19.2 MHz 时钟补丁**：`gen_hostclock_24c69.py` 扫描 iOS 27.3 (`24C69`) `dyld_shared_cache_arm64e` 全部可执行代码段，生成 `CoreAudio(62) / AudioToolbox(110) / AudioToolboxCore(4) / AudioSession(6)` 补丁表重编 `HakiosAudio.driver`，彻底消除声音断续。
- **同步 ADSP 启动 & 音量同步（v18）**：修复高负载抢占导致的 ADSP 启动超时，并通过 `sb_volume_sync.c` v2 实现实体音量键与系统音量同步。
- **手电筒防卡死（v17）**：接入 PMH0101 SPMI 闪光灯（`torch=3`）与异步开关钩子 `sb_flashlight_async.c` v3，控制中心和锁屏点亮流畅无卡顿。

### 阶段 4：WCN7880 Wi-Fi（v19–v24）与 5 GHz 射频前端排查结论
- **2.4 GHz 完整打通（v19–v20）**：
  - 打包小米 17 原机 WCN7880 固件及主力 BDF `bd_p3.elf`，开启 `nw=1 nw_pk=1 nw_pk_cc=0`。
  - 修复 WPA2/WPA3 混合模式（Mixed Mode）RSN IE 降级握手问题（v20），实机稳定搜索 21+ 个 2.4 GHz 热点并正常使用 Safari 联网。
- **5 GHz 射频前端排查记录（v21–v24，已知问题）**：
  - 在原厂 Android 下确认同位置 5 GHz 信号极强（ch 157 / 5785 MHz `-22 dBm`，ch 149 / 5745 MHz `-37 dBm`，ch 36 / 5180 MHz `-50 dBm`），排除路由器与加密因素。
  - 完整合入上游 `ios-hyper` 5 GHz 修复：`PEACH_WMI_BSS_ENTRIES` `32 → 128`、被动驻留 `120 → 220 ms`、`pdev 1+2` 接收过滤与双链掩码（`0x3`）、以及 `WMI_INIT` 双 MAC DBS 模式（**TLV 515 `wmi_pdev_set_hw_mode` + TLV 587 `wmi_pdev_band_to_mac`**）。
  - 依次实测全部 4 份 BDF（`bd_p3.elf`、`bd_p3s.elf`、`bd_p2.elf`、`bdwlan.elf`）与 `L6K_E1` 1.8 V 天线供电（`pcie_antldo=1 pcie_volts=1`）。
  - `WMI_CHAN_INFO` 硬件统计证实：固件在 5180 MHz / 5785 MHz 完整停留了 220 ms（`cycles ≈ 0x35000`），但 5 GHz 硬件 RX 周期计数始终为 **`0`**（同一次扫描中 2412 MHz 为 `0x1373a` 且听见 21 个热点）。结论：小米 17 (`pudding`) 的 5 GHz 外置 FEM / 天线开关存在未在 `qcom,cnss-peach` 节点中暴露的供电或基带/RFFE 联动控制，留待后续适配蓝牙/Modem 时继续跟进。

---

## 四、踩坑与 Bug 排错速查表

| 现象 / 报错 | 真正根因 | 解决方案 |
| :--- | :--- | :--- |
| **开机一直卡在白色旋转菊花** | (1) Darwin 27 开了 `fbscale=2`；或 (2) 去掉了 `park_small=0` | **禁止加 `fbscale=2`**；保持 **`park_small=0`** |
| **手机发烫严重 + 操作发卡** | 照搬了 `gpu8_speed=14`（1050 MHz 满血 Turbo 电压） | 保持默认 **`gpu8_speed=10`**（726 MHz） |
| **桌面音频刚响半秒就中断** | 初版时钟扫描只扫了 `__TEXT.__text`，漏掉第二可执行段 | 遍历全部可执行段，点位对齐到 `62 / 110 / 4 / 6` |
| **独立测试有声，进桌面无声** | `adsp=1` 等 `rootvnode` 拖 30 秒且 `step 7` 超时不重试 | 固件放进 `md1` 跳过等待 + 同步启动/自动重试 |
| **`fb_direct=1` 拒收 3x 帧** | `DD_SLOT_TABLES = 4`（8 MB）装不下 `1206×2622×4 = 12.75 MB` | 在 `pudding_ufs_root.py` 将 `DD_SLOT_TABLES` 扩大到 `8`（16 MB） |
| **连不上 WPA2/WPA3 混合模式 Wi-Fi** | RSN IE 未降级到 WPA2-PSK AES-CCMP | v20 在 `PeachStation.c` / `PeachRsn.c` 补丁中兼容 Mixed Mode RSN 降级 |
| **小米 17 2.4G 热点明显变少（13 vs 21+）** | 误用二供 BDF `bd_p3s.elf` | 恢复使用小米 17 主力 BDF **`bd_p3.elf`** |
| **WSL LLVM 18 编译 Turnip/m2v 报错** | LLVM 18 `llvm-as` 不认识 `captures(none)` 且缺 `<ptrauth.h>` | `build_24c69_m2v_turnip.sh` 自动生成兼容包装层 |

---

## 五、核心一键脚本索引

| 文件名 | 作用 |
| :--- | :--- |
| `boot_ios27_daily_v24.cmd` | **日常一键启动脚本**（v24 + `bd_p3.elf` + `fb_direct=1`，无蓝屏倒计时） |
| `boot_wifi_diag_90s.cmd` | Wi-Fi 150 秒蓝屏诊断脚本（自动抓 WMI/RF 日志） |
| `boot_ios_audio_diag.cmd` | 音频 120 秒蓝屏诊断脚本（自动抓 `adsp:` / `cs35l43:` 日志） |
| `run_24c69_ufs_boot.cmd` | 纯软件渲染（`gpu=0`）保底启动脚本（始终保留不动） |
| `pudding_ufs_root.py` | 给试验版 XNU 内核打 `pudding` 专属补丁（当前 `RO_GUARD_V = 24`） |
| `build_ufs_user_boot.py` | 生成 `pudding` ADT、组装 boot-args、打包 `pudding-ufs-user-boot.img` |
| `build_24c69_m2v_turnip.sh` | 编译 Turnip + metal2vulkan + HakiosMetal 并打包 `/hakios` RAMDisk (`md1`) |
| `gen_hostclock_24c69.py` | 扫描 24C69 `dyld_shared_cache_arm64e` 生成 19.2 MHz 时钟补丁表 |
