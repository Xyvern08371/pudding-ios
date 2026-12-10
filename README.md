# pudding-ios

UniXNU iOS **27.2.1** (24B156, arm64e) porting project for the **Xiaomi 17**
(`pudding`, SM8850 "Canoe").

Target identity: **iPhone 18 Pro**, product type `iPhone19,2`, board config
`v63ap`, `ApChipID 0x8160`, `ApBoardID 0x0A` — read out of the 24B156
BuildManifest, not assumed. The forged ADT identity follows this, so the kernel
sees itself as the donor it was built from.

Structure is taken from **`K1ym/UniXNU-wuji`** (Lenovo Legion Y700 TB324ZC, same
SM8850, branch `ipados27` @ `3437b36`) — the only SM8850 port in this ecosystem
where display, touch, backlight, battery and Adreno 840 Metal actually run on a
live device. `xl8757/myron-ios26` (Redmi K90 Pro Max) was the first scaffold and is
kept as a cross-check, but it pins `sm8550-common`, carries no GPU stack, and its
own README says nothing has booted.

Donor choice: **our own 27.2.1**, not wuji's 24A446 and not a downgrade. The 24A446
detour would only have moved the donor, not removed any work.

---

## Status: skeleton assembles, nothing has booted

| Item | State |
| --- | --- |
| IPSW 27.2.1 (24B156) unpacked, AEA decrypted | done, off-macOS |
| OS profile `ios-27.2.1-24B156-v63ap` (12377 baseline, 24B156 pins) | done |
| `feeds.toml` → local `soc/sm8850` layer | done |
| `board.toml` → wuji shape (4-series patch chain, AdrenoPM4, ArmSmmu4K) | done |
| Device patch series `patches/xnu-12377` (12 applied) | present, **not pudding-clean** |
| `configs/pudding_ios27_defconfig` | written |
| `dts/pudding.dts` | scaffold, every address is wuji's |
| `unixnu status` / `defconfig` / `tree` on Windows | **all three pass** |
| userdata root image | built earlier, volume UUIDs still empty |
| kernel build | not attempted — needs macOS + Xcode |
| `puddingPkg` (UEFI) | does not exist |

## The two version numbers

`xnu_version` in the profile is **12377.121.6**: that is the source tree this port
compiles, because iOS 27 has no public xnu tag. The kernel Apple shipped in 24B156
reports **13432.42.3** as its donor version, which matters only because the prelink
pins (`kernelcache_sha256`, `roots`, ADT identity) are properties of Apple's
kernelcache. Measured from the binaries:

```
27.2.1 / 24B156 / v63ap  root:xnu-13432.42.3~28/RELEASE_ARM64_T816   Darwin 27.2.0
27.0.1 / 24A446 / v57ap  root:xnu-13432.2.10~2/RELEASE_ARM64_T8150   Darwin 27.0.0
```

The patch stack is the shared arm64e series against **xnu-12377**, unchanged.

## Layout

```
board.toml                     board: components, patch chain, payload, ADT
feeds.toml                     one local soc source: soc/sm8850
configs/pudding_ios27_defconfig
dts/pudding.dts                + soc/sm8850/dts/sm8850.dtsi (included)
patches/xnu-12377/             12 device patches + README (porting notes)
patches/mesa/                  A840 KGSL chip-id gate
soc/sm8850/                    soc.toml, configs, dts, patches/xnu-12377
os-profiles/ios-27.2.1-24B156-v63ap/
                               profile.toml, configs/ios.config, patches/xnu/series
package/                       placeholder, same as wuji (real package comes from UEFI)
```

Patch application order (95 patches): arch common → soc `xnu-12377` → os
`darwin26-*` + `zzz-boot-progress` → device `xnu-12377`.

## What still differs from wuji and cannot be copied

`patches/xnu-12377/README.md` has the detail. In short:

1. **UFS** (`0009`, 155 KB) — host base, PHY gear, root device name `wujiufs0`, LUN
   extents. All measured on a Lenovo. Pudding's must come from its own
   `vendor_boot` DTB and an EDL GPT readback.
2. **launchd policy** (`0015`, 55 strings) — job names are Lenovo's.
3. **`0012`** was written against 24A446. It only touches XNU source, so it should
   apply; what changes is the prelink pin, which our profile already carries.
4. **DTS** — panel, touch, splash, DRAM split are all placeholder values.

## Reproducing on Windows (status / defconfig / tree)

`unixnu` needs three things the upstream tree does not do on Windows:

- a pre-decrypted `.raw.dmg` in the IPSW cache (AEA is refused on non-Darwin), see
  the previous section of this file in git history, or `scripts/` in `UniXNU`;
- `--out` on another volume (the tree is large; `D:` here has ~10 GB);
- symlink privilege. Without Developer Mode or elevation `os.symlink` fails with
  `WinError 1314`, so `scripts/unixnu/tree.py` in the local UniXNU clone is patched
  to fall back to junctions (directories) and hard links (files). Two call sites:
  `_link()` and the `tree/package` check, which must accept a junction as a link.

```powershell
$py = "<python with tomllib>"; $U = "D:\gaoji\fuxi-src\UniXNU"
$D = "D:\gaoji\pudding-src\pudding-ios"; $O = "E:\pudding-out"

& $py "$U\unixnu" status   -D $D
& $py "$U\unixnu" defconfig pudding_ios27_defconfig -D $D --out $O
& $py "$U\unixnu" tree     -D $D --out $O
```

The framework resolves the OS profile as `profiles/os/<os_profile>/` **inside the
UniXNU checkout**, not from this repo. Mirror it before running:

```powershell
Copy-Item "os-profiles\ios-27.2.1-24B156-v63ap" "$U\profiles\os\" -Recurse -Force
```

The kernel step itself needs macOS + Xcode: `ipsw.py` uses `compression_tool` and
the prelink needs the exported iPhoneOS SDK.