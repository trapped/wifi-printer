# Build and test the print stack

[All guides](README.md) · [Print protocol](protocol.md) · [USB diagnostics](usb.md) · [Print Desk development](../desk/README.md)

Use the [build computer prerequisites](setup.md#prepare-the-build-computer). Run these commands from the repository root. The test suites use synthetic credentials, temporary queues and capture backends. You can run them without a printer, a microSD card or your own Wi-Fi configuration.

## Driver and client tests

```sh
./printer test
```

This runs the Rust, Python and dashboard tests, simulates USB replies, exercises a real CUPS scheduler with a capture backend and checks a stock Linux USB backend without a physical device. The [independent decoder](../tests/decode.py) verifies the output stream. The LAN tests check service discovery, IPP and access restrictions.

On macOS, the Mac’s own rasterizer and IPP client also send Apple Raster and PDF to a temporary queue on loopback. The test leaves the Mac’s printer list unchanged. For print quality checks, [generate a calibration page](troubleshooting.md#pages-have-streaks-or-repeated-marks). Generating it uses no paper.

## Boot and migration tests

```sh
./printer boot-test
./printer boot-test --update
```

The first command boots a throwaway image under ARM64 QEMU with a 512 MiB memory limit and the Pi OS kernel. QEMU emulates a Pi 3B with serial and watchdog adaptations. The test verifies partition and filesystem expansion on a sparse 32 GiB card, discovers AirPrint on a virtual interface and checks the queue at `lab-printer.local`. It cannot exercise the Zero’s radio, a physical microSD or the printer’s USB link.

The second command recreates the original queue, PPD and stock scheduler in a disposable container. It works from a source snapshot and runs offline after building the emulator. It uses a throwaway SSH key generated inside the guest, checks that the original queue and network identity survive, rejects the wrong key and off-subnet access, and exercises a signed update over SSH.

## Rebuild the base image

`./printer prepare` caches a credential-free OS with CUPS. The [launcher](../printer) pins the Raspberry Pi OS download and checksum. [pi/base.sh](../pi/base.sh) installs the base packages. To refresh packages, remove `.cache/system/system.img.xz` and rebuild. Refresh the tools and OS together when the [CUPS scheduler](protocol.md#driverless-discovery) changes.

[Reflash](flashing.md) for OS, USB backend or raster filter changes. See [in-place updates](updates.md) for the narrower set of changes that the installed updater accepts.

## Check a live installation

The [AirPrint discovery check](protocol.md#driverless-discovery) and [WireGuard relay check](vpn.md#verify-the-relay-without-printing) run against your own network. They use IPP Validate-Job without submitting a document. See [verification and limits](protocol.md#verification-and-limits) for what has been exercised on physical hardware.
