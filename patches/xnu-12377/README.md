# patches/xnu-12377 — inherited from K1ym/UniXNU-wuji @ 3437b36 (`ipados27`)

Copied verbatim on purpose. These 12 patches (of the 15 files present, 3 are kept
out of `series`) are the only known-working SM8850 device series against
xnu-12377, and 12377 is still our compile baseline for iOS 27. Deleting or
rewriting them before the first boot would throw away the one measured reference
we have.

They are **not** pudding-clean. Two of them are heavily board-coupled and must be
ported before a hardware run.

## In series, in application order

| patch | content | pudding fit |
| --- | --- | --- |
| 0001 | arm64 platform sleep hook for ArmCpu | SoC-level, reusable |
| 0003 | owner-root inert globals | generic |
| 0006 | `unixnu_kernel_stack_shift` + aligned stack alloc | generic (sheng parity) |
| 0007 | Darwin 26 0x100-byte `_posix_spawnattr` | generic, required by 27 |
| 0008 | SM8850 AMP edge scheduler | SoC-level, reusable |
| 0009 | **wuji UFS driver** (155 KB) | **must port** — see below |
| 0010 | VC text console | generic, but console device name is set by 0009 |
| 0011 | `NativeSandboxGrantAll` on `IOServiceOpen` for Adreno | SoC-level (A840) |
| 0012 | iPadOS 27 arm64e + 4 KiB runtime (T0SZ_USER=17, 16K dyld pager, 16-bit ASID) | **build-coupled to 24A446**, re-verify on 24B156 |
| 0013 | AppSync runtime bind mounts + trust cache (`appsync=1`) | generic |
| 0014 | silence `host_statistics64` / DYLD spam | generic |
| 0015 | **wuji launchd job policy** (55 board strings) | **must port** — job list is wuji's |

Present but **not** in `series`: `0002` (LINUX-ONLY ptrauth workaround), `0004`
(linux native_exit_trace stub), `0005` (LINUX-VALIDATION-ONLY bcm2837 pgo). They
exist for the Linux harness only.

## 0009-wuji-ufs-driver: what actually needs changing

725 occurrences of `wuji`. Almost all are symbol names, which is mechanical, but
the real work is the following, and it is all measurable from pudding's own
`vendor_boot` DTB / `xbl_config`:

1. UFS host register base. wuji uses `0x1d84000` (same as SM8550). Confirm on
   SM8850 before trusting it.
2. UFS PHY / gear and lane config from the vendor DTB node, not from wuji's copy.
3. The root device name `wujiufs0` — this is the string in `rd=wujiufs0`, and the
   `IOMedia` bridge wuji added publishes it. Rename it here and in `board.toml`
   `kernel_args` **in the same commit**, never one without the other.
4. LUN geometry: wuji measured `5661992..61390842` (4096 B LBA). That is a
   readback value, not a constant. Pudding's is unknown until its GPT is dumped.

## 0015-wuji-launch-policy

Job name list is Lenovo's. On pudding it should be regenerated from the Xiaomi 17
launchd plists, or trimmed to the generic set (watchdogd, lite) until the user
space is up. Do not keep wuji's job names "because they work" — they will match
nothing on an iPhone identity.

## 0012 against 24B156

wuji wrote 0012 against 24A446 (`iPadOS 27 (24A446)` in the subject). Our donor is
27.2.1 / 24B156. The patch itself only touches XNU source (not IPSW bytes), so it
should still apply; what changes is the prelink pin, which our
`os-profiles/ios-27.2.1-24B156-v63ap/profile.toml` already carries. If a hunk
fails, that is a source-level conflict to fix, not a reason to change donors.

## mesa

`patches/mesa/wuji-a840-kgsl-chipid.patch` is the KGSL chip-id gate for Adreno
840. Same GPU on pudding, so it is reusable as-is; it is listed here for
completeness, mesa is built outside the kernel series.