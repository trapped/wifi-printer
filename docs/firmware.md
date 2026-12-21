# Samsung M2026 firmware inspection

[All guides](README.md) · [USB reference](usb.md) · [Print quality](usb.md#print-quality)

The USB-only SL-M2026 identifies itself as **M2020 Series**. Use the non-W family when researching it. The M2026W is a different product. The print server works with the observed V3.00.01.10. Installing a printer update is not a prerequisite for Wi-Fi printing.

## Check a printer or file

```sh
./printer firmware                         # local printer on USB
./printer firmware --host m2026.local     # latest Pi inventory
./printer firmware --package dist/firmware/M2020_V3.00.01.24.zip --offline
./printer firmware --package dist/firmware/M2020_V3.00.01.24.zip --json
```

Supply your own local file for the last two examples. The vendor packages are linked below and excluded from Git. `--offline` opens the file only. Without that flag, `--package` compares the file with a USB or Pi reading. The program never sends the file to the printer, runs bundled software, or writes an update. With `--host` the file stays on the client.

### Installed build

On the bench unit, three Samsung fields agreed on **V3.00.01.10 AUG-24-2015**.

| Source | Field |
| --- | --- |
| FWV | Main firmware version in the USB version response |
| IDS | `IDSInfo/About` attribute `OSVERSION` |
| AMPV | `SystemFirmwareVersion` in the diagnostics document |

The engine reports `1.00.00`. The print language interpreter reports `SPL 5.93 06-09-2014`. These are separate version numbers. The printer's region is a configuration value. It does not establish package compatibility.

The CLI reports `single source` when only one valid reading is available, as on some older Pi images. If valid readings disagree, it reports `conflict` and leaves the comparison unverified. A Pi can retain its last inventory during a job. Wait for a fresh idle scan before comparing.

### Can we back up the installed firmware?

The normal USB configuration exposed one bidirectional printer interface (`07/01/02`), two bulk endpoints and no alternate setting or USB Device Firmware Upgrade (DFU) interface. FWV returns version text. The [main board description](https://laserpros.com/img/manuals/samsung-manuals/samsung-xpress-sl-m202x-series-service-manual.pdf#page=30) describes integrated flash. The [USB update procedure](https://laserpros.com/img/manuals/samsung-manuals/samsung-xpress-sl-m202x-series-service-manual.pdf#page=65) describes sending firmware to the printer. The routines checked in [Samsung Printer Diagnostics](https://downloadcenter.samsung.com/content/SW/201705/20170529163531335/SPD_V1.00.exe) covered versions, update checks, transfer and progress.

The checks found no supported operation to read back the installed image and no verified vendor copy of the exact 2015 build. These observations concern normal operating mode. They cannot rule out every private service function. A newer package is **not a backup**. There is no verified rollback or way to build and install a modified image here.

Samsung's [M2020 series open source notice](https://downloadcenter.samsung.com/content/UM/201407/20140724193522667/EN/Samsung_M2020_Series_LICENSE.pdf) lists U-Boot under GPL v2. The notice covers particular components. It gives no source for the cleaning mechanism, print engine or Samsung USB commands.

## Published images

The ZIPs contain release notes identifying the SL-M2026. Version dates in release notes can be later than the build dates stored in the images.

| Vendor archive | Image build | Release note | Print quality change |
| --- | --- | --- | --- |
| [Samsung V3.00.01.15, Korean](https://downloadcenter.samsung.com/content/FM/201804/20180410133841026/M2020_V3.00.01.15_kr.zip) | 2016-11-10 | 2018-04-10 | General image quality fix |
| [HP V3.00.01.24, English](https://ftp.hp.com/pub/softlib/software13/printers/SS/SL-M2020/M2020_V3.00.01.24.zip) | 2018-08-16 | 2018-09-27 | Specifically addresses dirty output and background marks |

The .24 note makes firmware relevant to print quality. It does not describe a user-triggered cleaning cycle or establish the cause of vertical streaks and repeating marks. See [mechanical checks and cleaning](usb.md#print-quality). Both packages carry cautions about cartridge compatibility. The .15 notes also warn against assuming a return to the previous version is possible. Avoid any firmware transfer over an intermittent USB connection.

## Automatic cleaning in the published firmware

Both releases contain **automatic cleaning stages in the imaging engine**. They have state records, handlers and transitions. The same routes appear in both builds. A route means the engine can take that path under the right conditions. It does not show how often the path runs.

The separate system table has nine states and 42 transition records. Among the ordinary exits from sleep are two conditional destinations, **standby** and **warm-up**. The inspector reports them in `normal_wake_states`. A wake request alone cannot tell us whether the imaging engine took its cleaning path.

| Internal stage | Can follow | Can lead to |
| --- | --- | --- |
| Warmup Cleaning | Warmup EP Timing | Idle or extended warm-up |
| Image Pre Clean | Environment check | Image transfer or waiting for the end of the job |
| Image (+)Clean | Image transfer | Another transfer, post-cleaning or idle |
| Image Post Clean | Image (+)Clean or waiting for the end of the job | Idle |

In the .24 engine the warm-up and pre-clean callbacks both use the same timing routine. The corresponding controller refers to the transfer outputs named `THV1_K` and `ThvMinus`. This is consistent with electrical cleaning in the transfer process. See the [M202x power board and engine description](https://laserpros.com/img/manuals/samsung-manuals/samsung-xpress-sl-m202x-series-service-manual.pdf#page=33). The cartridge also has a mechanical blade. Neither observation establishes a separate drum or fuser cleaning page.

The connected .10 printer exposed three paper report buttons and no cleaning button. Among the 21 named SPL operations in the published releases are commands for drawing, printing a message, the version and a report. None names a cleaning action. Internal states and USB requests use separate protocols. The driver cannot force a cleaning pass. There is no evidence that a wake command, a power cycle or a blank job will do so. No release examined here establishes exactly what runs on the installed .10 engine.

### What changed between .15 and .24

| Extracted component | V3.00.01.15 | V3.00.01.24 |
| --- | --- | --- |
| SPL interpreter | 5.93, 74,364 bytes | Byte-identical |
| Engine | 1.00.05, 244,388 bytes | 1.00.09, 245,224 bytes |
| EP image formation profile | V0.3 | V0.85 |
| Five other profile blocks | FUSER, PRINT, TR, MARGIN, PDIO | Byte-identical |

Of the 57,344 decompressed profile bytes, 340 differ. All differences fall within the first 8 KiB, the EP block. This comparison does not pinpoint the cause of the print-quality fix. Matching the installed SPL version also does not establish that the rest of the firmware matches.

### What the checker validates

Both observed `.hd` files are 1,032,312 bytes long. A 120-byte PJL kernel wrapper contains a build tag and payload length. Within the payload, three `$ZIP` sections hold ordinary zlib streams. The checker reads these sections only for the two exact reference images. It limits each expansion to 512 KiB, requires a complete stream and never executes the contents. Most of the image remains uninterpreted.

For reproducible results, use `--offline --package FILE --json` on each ZIP. Under `package.components`, compare `spl_sha256`, `engine_sha256` and the six entries in `profile_sha256`. The `engine_cleaning_states` list captures labels. The separate `cleaning_transitions` map requires a named state, a handler in the engine image, and incoming and outgoing transitions. The warm-up table has six states and seven transition records. The image table has ten states and nineteen records.

[The parser](../driver/firmware.py) accepts a local `.hd` or a ZIP containing exactly one such image. It limits the input and image to 4 MiB each and the ZIP to 32 entries. It reads the image in memory, checks the wrapper, date and length, and computes SHA-256 for the image and, separately, its archive. It compares both to observed vendor files. An altered ZIP can contain an unchanged image. A matching filename or version string alone earns neither match. Even an exact file match leaves hardware compatibility unverified.

The [tests](../tests/test_firmware.py) use fabricated data, including truncated images, damaged ZIPs, broken state tables and conflicting build records. No printer firmware, vendor applications, hardware identifiers or raw diagnostics are distributed with this project.
