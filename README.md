# pudding-iOS

> **iOS 27.3 (`24C69`) port to Xiaomi 17 (`pudding`, Qualcomm SM8850, Adreno 840v2)**
>
> Based on [yechenan/ios27-xiaomi17-pudding](https://github.com/yechenan/ios27-xiaomi17-pudding)
> (read-only UFS + RAM-only `fastboot boot`, v24) and
> [melvincarroz/ios-hyper](https://github.com/melvincarroz/ios-hyper)
> (Xiaomi 17 Pro Max / `popsicle`, same SM8850). This repo now carries that
> codebase forward with our own on-device progress; the previous UniXNU
> skeleton that lived here has been replaced.

[中文移植记录与复刻指南 → `PORTING_GUIDE_IOS27_3_PUDDING.md`](./PORTING_GUIDE_IOS27_3_PUDDING.md)

## Current status (2026-12-27, on-device)

Boots to the iOS 27.3 SpringBoard desktop on a retail Xiaomi 17, both via
RAM-only `fastboot boot` and via a 128 GB DSU dual-boot setup alongside
HyperOS. No A/B slot, GPT or `userdata` flashing is required for the
RAM-only path; rebooting returns to stock HyperOS.

| Subsystem | Status | Notes |
| :--- | :---: | :--- |
| Boot / RootFS | ✅ | Read-only UFS (`sweet_ufs`, pinfile extents) + 128 GB DSU persistent var |
| Display / Dynamic Island | ✅ | 1206×2622, panel measured 121 Hz, `fb_direct=1` |
| Touch / buttons | ✅ | Synaptics multi-touch, power/volume |
| GPU / Metal (m2v) | ✅ | Turnip Vulkan + metal2vulkan; works but visibly laggy |
| GPU / Metal (native) | 🔧 | See below — true native loading achieved, frame rate still being tuned |
| Wi-Fi 2.4 GHz | ✅ | WPA2, Safari browsing |
| Wi-Fi 5 GHz | ✅ | Fixed after the v24 notes below (board FEM/antenna path) |
| Speakers / volume | ✅ | ADSP + dual CS35L43 |
| Bluetooth | ✅ | |
| Haptics (vibration) | ✅ | |
| Front camera (OV50M) | ⏳ | Same sensor as 17 Pro Max; adapted (VAF on L7M 2.8 V, front-only), awaiting on-device test |
| USB (Apple gadget) | ⏳ | `05AC:12A8` + usbmuxd build ready, awaiting enumeration/trust test |
| CPU/GPU scheduling | ⏳ | HyperOS-aligned tables built, awaiting on-device test (see below) |
| Auto brightness / auto screen-off / tap-to-wake | 🔧 | In progress |
| Rear cameras | ⏸ | Board differences vs Pro Max mapped; paused |
| Cellular | 🔧 | Upstream author side |
| GPS / gyro / NFC / fingerprint / Apple ID | 🔧 | Planned / in progress; strong-SEP features (real Face ID, Apple Pay) are out of scope |

## Native Metal progress

The m2v (Metal→Vulkan) path was replaced experimentally with a native
Mesa/Turnip-backed HakiosMetal bundle (s16-k9 lineage, chip_id
`0x44050a31`, UBWC6, 18 MiB GMEM):

- Root cause of the early "native is still slow" results: the bundle was
  plain `arm64` while `backboardd` requires `arm64e`, so the compositor
  never loaded it and fell back to CPU rendering. All frame rates before
  that fix were not native numbers.
- With a proper `arm64e` (PAC00) bundle + Mesa patches (`NM_AIR_HAS_MESA`),
  native Metal truly loads: 512 submits observed, telemetry live,
  auto-swipe test 29 fps, manual use feels much smoother. Target is a
  sustained 110+ fps; not there yet — the bottleneck is GPU pass
  execution/sync, not CPU submit (~314 µs avg) and not panel refresh.
- **v54** (`nm-fbf-gmem=1` on top of the fence-wait fix) boots cleanly with
  **no tearing**; some areas still drop frames, believed to be scheduling.
  v54 is the current known-good baseline. Builds after v54 (v55–v60
  scheduling/brightness experiments) currently fail to boot and are being
  bisected against v54 rather than stacked on top.
- Scheduling direction: match HyperOS exactly (GPU 160–1050 MHz vendor
  pwrlevels, SCMI CPU tables main ≤3.6288 GHz / prime ≤4.608 GHz,
  core0 doze, TSENS thermal guard) instead of hand-tuned caps or
  unconditional frequency boosts.
- Known gaps vs the native-Metal official requirements: PAC rewrite
  (`rust-pac-rewrite`) not yet done, bundle build not fully reproducible
  from script, built against iOS 16.5 SDK with hand-written stubs.

## Known issues

- Native Metal frame pacing: tearing fixed in v54, frame drops remain
  (scheduling investigation, v54 baseline).
- 5 GHz Wi-Fi was broken in the upstream v24 notes (firmware tuned the
  channels but RX cycle counts stayed 0, pointing at a pudding-specific
  FEM/antenna-switch path); it has since been fixed on-device.
- USB Apple gadget, front camera and HyperOS scheduling builds are
  packaged but not yet verified on hardware.
- Anything strongly dependent on SEP (real Face ID, Apple Pay,
  Secure Enclave keys) is not possible on this hardware path.

## Repository contents & notice

Device tree, loader, build/patching scripts and porting documentation only.
**No proprietary Apple IPSW files or Qualcomm/Xiaomi firmware binaries are
included.** Extract firmware legally from your own device and supply your
own IPSW.

## Credits

- [yechenan/ios27-xiaomi17-pudding](https://github.com/yechenan/ios27-xiaomi17-pudding) — base codebase (v24)
- [melvincarroz/ios-hyper](https://github.com/melvincarroz/ios-hyper) — 17 Pro Max port & drivers
- [yechenan/data-a-live](https://github.com/yechenan/data-a-live) — read-only loader reference
- UniXNU, Project Silicium, Mesa/Turnip — foundations
