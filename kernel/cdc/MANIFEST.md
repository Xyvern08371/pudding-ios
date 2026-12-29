# CDC 移植包清单

每个文件放哪见指南第 1 节。文件列表（大小 / sha256 前 12 位）：

- `build-integration/Makefile.arm64.usbcdc.txt` 1460 B sha256:c626d60b36c5
- `build-integration/bsd-conf-files.usbcdc.txt` 823 B sha256:43672e7f826c
- `build-integration/init-call-sites.txt` 385 B sha256:a67dbedd38a4
- `build-integration/kern_exec-subtype12.patch` 1140 B sha256:55e5edfbd5ee
- `capture/README.md` 2161 B sha256:805a794baebb
- `capture/cdc_capture.py` 13659 B sha256:b5f504b4ac4a
- `capture/start-cdc-capture.cmd` 480 B sha256:c3ced1bba267
- `driver/bsd/dev/board/drivers.c.reference` 23930 B sha256:d4de725ec0ce
- `driver/bsd/dev/board/hakios_usbmux.c` 11761 B sha256:0ff02726684e
- `driver/bsd/dev/board/usbcdc/LICENSE` 1091 B sha256:00d44745eb9b
- `driver/bsd/dev/board/usbcdc/include/QcomSm8750Phy.h` 2693 B sha256:ea571319ca81
- `driver/bsd/dev/board/usbcdc/include/QcomUsbPrepare.h` 1554 B sha256:6fc11f52dab8
- `driver/bsd/dev/board/usbcdc/include/QcomUsbScreenshot.h` 1873 B sha256:cd8ae51ab9de
- `driver/bsd/dev/board/usbcdc/include/QcomUsbSoc.h` 4365 B sha256:19e6d352d316
- `driver/bsd/dev/board/usbcdc/include/QcomXnuUsbDebug.h` 11681 B sha256:b3d423e8a73e
- `driver/bsd/dev/board/usbcdc/include/UsbHostClass.h` 14482 B sha256:a99c878d64aa
- `driver/bsd/dev/board/usbcdc/kernel/QcomUsbBuffer.h` 12732 B sha256:6f1a5d08e4bc
- `driver/bsd/dev/board/usbcdc/kernel/QcomUsbControl.h` 14487 B sha256:6a86fea4bfdf
- `driver/bsd/dev/board/usbcdc/kernel/QcomUsbScreenshot.c` 5440 B sha256:a3e932d24add
- `driver/bsd/dev/board/usbcdc/kernel/QcomUsbScreenshot.h` 563 B sha256:551d4e291de1
- `driver/bsd/dev/board/usbcdc/kernel/QcomXnuUsbDebug.c` 192664 B sha256:340e644be9cd
- `driver/bsd/dev/board/usbcdc/soc/QcomSm8750Phy.c` 24357 B sha256:a95294622c7f
- `driver/bsd/dev/board/usbcdc/soc/QcomUsbBypass.c` 10833 B sha256:062bc271ca0e
- `driver/bsd/dev/board/usbcdc/soc/QcomUsbBypass.h` 2193 B sha256:fb6c0b42454e
- `driver/bsd/dev/board/usbcdc/soc/QcomUsbDmaDomain.c` 22541 B sha256:67612ab632f2
- `driver/bsd/dev/board/usbcdc/soc/QcomUsbDmaDomain.h` 3341 B sha256:838694b36a7b
- `driver/bsd/dev/board/usbcdc/soc/QcomUsbPrepare.c` 15164 B sha256:ee88eeeec8d9
- `driver/bsd/dev/board/usbcdc/soc/QcomUsbQualify.c` 24215 B sha256:0003095827d5
- `driver/bsd/dev/board/usbcdc/soc/QcomUsbQualify.h` 6471 B sha256:cdab6990be43
- `driver/bsd/dev/board/usbcdc/soc/Sm8850.h` 2117 B sha256:6a15b20d7be7
- `driver/bsd/dev/board/usbcdc/usb/Dwc3.c` 139682 B sha256:4d87b3971ae7
- `driver/bsd/dev/board/usbcdc/usb/Dwc3.h` 9271 B sha256:1ab3d5771c54
- `driver/bsd/dev/board/usbcdc/usb/Dwc3Regs.h` 22056 B sha256:cfe4aba7c07a
- `driver/bsd/dev/board/usbcdc/usb/LICENSE.m1n1` 1076 B sha256:11ca423a564b
- `driver/bsd/dev/board/usbcdc/usb/UsbCdcNcm.h` 18317 B sha256:fd8b5d79dcc0
- `driver/bsd/dev/board/usbcdc/usb/UsbHostClass.c` 42947 B sha256:6376c3a1c39b
- `driver/bsd/dev/board/usbcdc/usb/UsbMtp.h` 6402 B sha256:56c2f1a64200
- `probe/README-v76.txt` 1983 B sha256:7f47721e9723
- `probe/cdc_touch_probe.py` 3525 B sha256:cccc69742a4e

- `cdc-porting-guide-pudding.md` 13231 B（指南，zip 根目录）
