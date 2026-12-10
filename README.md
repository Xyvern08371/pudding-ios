# pudding-ios

UniXNU iOS 27.2.1 porting project for the **Xiaomi 17** (`pudding`, SM8850 "Canoe").

Reference board: **Redmi K90 Pro Max** (`myron`, same SM8850) — <https://github.com/xl8757/myron-ios26>.
SoC register map source: `UniXNU-sm8550-common` @ `23b2049fcd9e` (there is no
`UniXNU-sm8850-common` yet; the maps agree for every resource this port touches).

---

## Status: configuration bring-up. Nothing has booted.

| Item | State |
| --- | --- |
| IPSW 27.2.1 (24B156) located and unpacked | done, off-macOS |
| AEA members decrypted (`OS`, `Cryptex1,SystemOS`) | done |
| OS profile `ios-27.2.1-24B156-v63ap` | written, pins partly measured |
| `board.toml` | skeleton, board-level values still PENDING |
| userdata root image | built (see `out/`), volume UUIDs still empty |
| kernel build | not attempted — needs macOS + a device repo kit |
| UEFI platform package (`puddingPkg`) | does not exist |
| handoff DTS | does not exist |
| GPU | no path at all, see below |

## The two version numbers

`xnu_version` in the profile is **12377.121.6**: that is the source tree this port
compiles, because iOS 27 has no public xnu tag. The kernel Apple shipped in 24B156
reports **13432.42.3** as its donor version, which matters only because the prelink
pins (`kernelcache_sha256`, `roots`, ADT identity) are properties of Apple's
kernelcache. Measured from the binaries themselves:

```
27.2.1 / 24B156 / v63ap  root:xnu-13432.42.3~28/RELEASE_ARM64_T816   Darwin 27.2.0
27.0.1 / 24A446 / v57ap  root:xnu-13432.2.10~2/RELEASE_ARM64_T8150   Darwin 27.0.0
26.5.2 / 23F84 / j820ap  xnu-12377.121.6                             Darwin 25.5.0
```

The patch stack is the shared arm64e series against **xnu-12377**, unchanged.

## Measured values (2026-12-10)

From `iPhone19,2,iPhone19,3,iPhone19,7_27.2.1_24B156_Restore.ipsw`:

| Member | Size | sha256 |
| --- | --- | --- |
| `kernelcache.release.v63` (im4p) | 24,185,354 | `201be11f…090e181e` |
| kernelcache, decompressed Mach-O | 79,167,488 | `100db4f5…9add6d15f` |
| `DeviceTree.v63ap.im4p` | 69,442 | `485f521f…fc98cbda5e` |
| `141-68953-112.dmg.aea` → `OS` | 10,984,882,176 | `a4bbc479…c5b0534b2` |
| `141-68931-116.dmg.aea` → `SystemOS` | 6,201,278,464 | `4731de1a…0be11b5` |

Identity from `BuildManifest.plist`: `iPhone19,2`, class `v63ap`,
`ApChipID 0x8160`, `ApBoardID 0x0A`, variant `Customer Erase Install (IPSW)`.
In this manifest `ApChipID` / `ApBoardID` are at the BuildIdentity top level, not
under `Info`.

## PENDING — every one of these needs the phone

- `[userdata]` GPT geometry. `first_lba` / `last_lba` are myron's 128 GiB carve-out,
  used only so the root image could be built off-device.
- DRAM bank layout (`dram_size` and the `/memory` node), from this unit's boot log.
- `splash_region`, panel timings, touch part and its QUP/SE address.
- `root_match_volume_uuid`, `os_volume_uuid`, `systemos_volume_uuid` — read out of
  the built root image with `scripts/extract-root-volume-uuid.py`.
- `[firmware]`: `puddingPkg` does not exist. myron's package has never been
  fastboot-booted either.
- GPU: the upstream `components.toml` still only carries Adreno 740 / SM8550. There
  is no in-tree Adreno 840 path, so display is `GopFramebuffer` only — a console,
  not SpringBoard. `K1ym/wuji-gpu-addon-builder` is the only public A840 attempt.

## Reproducing the root image (works on Windows, no macOS)

```powershell
# 1. pull the members out of the IPSW
python extract-ipsw.py

# 2. decrypt the two AEA disk images (pure-Go path inside the ipsw tool)
ipsw fw aea 141-68953-112.dmg.aea -o <out>
ipsw fw aea 141-68931-116.dmg.aea -o <out>

# 3. let unixnu consume them as pre-decrypted windows
#    <out>\ipsw\24B156\OS.raw.dmg, SystemOS.raw.dmg

# 4. build
python <UniXNU>\unixnu build userdata -D . --ipsw <...24B156_Restore.ipsw> --out <out>
```

`unixnu` refuses AEA on non-Darwin (`ipsw.py: decrypt_aea`), which is why step 2 is
done by the tool and the result handed in through the `<window>.raw.dmg` cache path
that `ipsw.disk_image()` checks against `[root] *_image_sha256`.

The kernel step does need macOS: `scripts/unixnu/ipsw.py` uses `compression_tool`
and the framework's own docs assume Xcode.