# pudding 实机设备层参考（只读，不参与编译）

从 `daisukiKaffuChino/UniXNU-pudding` commit `1028ed6b6c1984d7897933333e84a1a09942b80f`
抽出的设备层，作为我们 12377 栈的**取值来源**。目录内容不进 `archives`，内核构建不会捡走。

## 为什么信它的数

那是目前整个生态里**唯一在零售小米 17 上跑到 SpringBoard 的 SM8850 移植**：2026-12-07
单次 RAM-only `fastboot boot` 进 iPadOS 17.7.11「Hello」，Skip Setup 后直进
`SpringBoard[27]`；8 核 Oryon SMP、SCMI PDP0/PDP1 调频、85°C 温控、Synaptics S3910P
触控、PMK8850/TLMM 按键全部实机验收；零刷写、零切槽、零改 GPT。

它的 OS 层是 iPadOS 17.7.11 / **XNU 10063.141.1**，我们是 iOS 27.2.1 / **12377.121.6**。
所以只搬**板级**，不搬 OS 层：板级是硅和主板的属性，跨版本有效；manifest、volume UUID、
HID 接口、资产路径都跟着版本走，一条不能抄。

## 已用进我们仓的（dts/pudding.dts、board.toml）

| 项 | 实测值 | 我们原来的值 |
| --- | --- | --- |
| DRAM 窗口 | 0x8c0000000 起 5 GiB，单一 bank | 2+10 GiB 双 bank（wuji 的数） |
| reserved-memory | 只留 splash@fc800000 / 0x2b00000 | 12 个 wuji 节点 |
| userdata GPT | first 3535360 / last 128627706，4096 B 块，477.2 GiB | myron 的 128 GiB 假设 |
| boot header | v4，page 4096 | v0 |
| payload 容量 | 64 MiB | 176 MiB（本板放不下） |
| ADT owned window | 0x130000000（4.75 GiB） | 0x180000000（6 GiB，超 dram） |
| 面板 | p3_42_02_0a_mp_dsc_vhm，1220x2656，DSC video，60/90/120Hz | 无 |
| 触摸 | Synaptics S3910P，QUP4 SE0 SPI @0x1a80000，IRQ 158，reset 66，10 指 | 未知；TWRP 里的 FocalTech/Novatek 不适用本机 |
| 按键 | vol+ = TLMM GPIO 101；TLMM 真基址 0x0f100000（vendor DT 的 0x0f000000 读一次就总线挂死复位） | 未知 |
| GPU | Adreno840v2 chipid 0x44050a01，kgsl_3d0 0x3d00000，GMU 0x3d37000，SMMU 0x3da0000，SPI 300/304/305 | 未知 |
| UFS | apps_smmu stream 0x60，LUN 0xD0，4 KiB 原生块 | 未知 |

## 下一轮要用的，就在本目录里

- `scripts/pudding_verified_root_runtime.inc`、`pudding_verified_root.h`、
  `pudding_verified_root_data.h` —— 对应 link 缺的 `native_verified_block_*` 三个符号。
- `scripts/pudding_ufs.c.txt`（72 KB）、`pudding_ufs_extents.h`、`patch-pudding-ufs.py`
  —— 对应缺的 `wuji_ufs_block_rootdev`。思路是 **BSD `bdevsw` 自建根设备 + 轮询式
  UFSHCI 读**，不链 `ShengUfs`/`IOStorageFamily`：`NativeUfsBlock` 继承的
  `IOBlockStorageDevice` ABI 只存在于 prelink 进来的 kext 里，自链会重名 panic。
- `scripts/pudding_touch.c`、`pudding_keys.c`、`pudding_hid_input.cpp`、
  `pudding_legacy_display_probe.cpp`、`pudding_cpu.c`、`pudding_cpu_idle.c` ——
  触控/按键/显示/调频，全绑 21H461 接口，**必须按 27.2.1 重写**，不能直接编。
- `patches/0001-0005` —— 板级 XNU 补丁，针对 10063，套 12377 要重基。

## 编译形态

UniXNU 内核构建固定：

```
ARCH_CONFIGS=ARM64  MACHINE_CONFIGS=BCM2837  KERNEL_CONFIGS=DEVELOPMENT  SDKROOT=iphoneos
```

这条路的本质是**用 BCM2837 这个非苹果板配置编 XNU**，跟 sweet 那条"冒充 iPhone X"是
两种不同绕法。我们现在的 12377 构建用的同一套参数。

## 明确不能抄的一条

那个仓在 **iPadOS 21H461 根上**强设 `model=iPhone11,2 / artwork-device-idiom=phone`，
结果 `PosterBoard`（缺 `Collections.plist`）、`routined`（缺
`MomentsOnboardingAndSettings.framework`）、`iconservicesagent`（CoreUI @3x）崩了 18 次。
结论：**根和 ADT 身份必须同源**。我们是 iOS 27.2.1 根 + iPhone 18 Pro 身份，同源，
不踩这个坑；以后若换根，ADT 要跟着换。