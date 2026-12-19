"""Small synchronous libusb binding for the single M2020 interface.

No driver detachment, configuration changes, endpoint resets or bus resets.
The protocol layer owns all request numbers and expected response sizes.
"""

import ctypes as c
import sys
import time
from contextlib import contextmanager
from functools import lru_cache

VID, PID = 0x04E8, 0x3321
OUT, IN = 0x02, 0x81
MAX_READ = 256 * 1024
TIMEOUT = 2500


class DeviceError(Exception):
    pass


class Missing(DeviceError):
    pass


class Busy(DeviceError):
    pass


class TimedOut(DeviceError):
    pass


@lru_cache(maxsize=1)
def _load():
    names = (
        (
            "/opt/homebrew/lib/libusb-1.0.dylib",
            "/usr/local/lib/libusb-1.0.dylib",
            "libusb-1.0.dylib",
        )
        if sys.platform == "darwin"
        else ("libusb-1.0.so.0",)
    )
    for name in names:
        try:
            lib = c.CDLL(name)
            break
        except OSError:
            pass
    else:
        raise DeviceError(
            "Install libusb (brew install libusb on macOS, libusb-1.0-0 on Debian)"
        )
    ptr, integer, u8, u16, uint = c.c_void_p, c.c_int, c.c_uint8, c.c_uint16, c.c_uint
    signatures = {
        "init": (integer, c.POINTER(ptr)),
        "exit": (None, ptr),
        "get_device_list": (c.c_ssize_t, ptr, c.POINTER(c.POINTER(ptr))),
        "free_device_list": (None, c.POINTER(ptr), integer),
        "get_device_descriptor": (integer, ptr, ptr),
        "get_device": (ptr, ptr),
        "get_device_speed": (integer, ptr),
        "open": (integer, ptr, c.POINTER(ptr)),
        "close": (None, ptr),
        "claim_interface": (integer, ptr, integer),
        "release_interface": (integer, ptr, integer),
        "control_transfer": (integer, ptr, u8, u8, u16, u16, ptr, u16, uint),
        "bulk_transfer": (integer, ptr, u8, ptr, integer, c.POINTER(integer), uint),
    }
    for name, signature in signatures.items():
        fn = getattr(lib, "libusb_" + name)
        fn.restype, fn.argtypes = signature[0], signature[1:]
    return lib


def _check(result):
    if result == -4:
        raise Missing("Printer disconnected")
    if result == -6:
        raise Busy("Printer USB interface is in use")
    if result == -7:
        raise TimedOut("USB transfer timed out")
    if result < 0:
        msg = {-3: "access denied", -9: "unsupported request"}.get(result, str(result))
        raise DeviceError("USB error — " + msg)
    return result


@contextmanager
def _device():
    lib = _load()
    ctx = c.c_void_p()
    _check(lib.libusb_init(c.byref(ctx)))
    try:
        devices = c.POINTER(c.c_void_p)()
        count = _check(lib.libusb_get_device_list(ctx, c.byref(devices)))
        try:
            matches = []
            for index in range(count):
                # libusb_device_descriptor contains 18 bytes. VID and PID
                # occupy native-endian uint16_t fields at offsets 8 and 10.
                desc = (c.c_uint16 * 9)()
                if lib.libusb_get_device_descriptor(devices[index], desc) == 0 and (
                    desc[4],
                    desc[5],
                ) == (VID, PID):
                    matches.append(devices[index])
            if not matches:
                raise Missing("No Samsung M2020 Series on USB (04e8:3321)")
            if len(matches) != 1:
                raise DeviceError("Connect only one M2020 Series printer")
            yield lib, matches[0]
        finally:
            lib.libusb_free_device_list(devices, 1)
    finally:
        lib.libusb_exit(ctx)


def present():
    """Read only cached USB descriptors even while CUPS owns the interface."""
    try:
        with _device():
            return True
    except Missing:
        return False


@contextmanager
def connect():
    with _device() as (lib, dev):
        handle = c.c_void_p()
        _check(lib.libusb_open(dev, c.byref(handle)))
        try:
            _check(lib.libusb_claim_interface(handle, 0))
            try:
                yield Transport(lib, handle)
            finally:
                lib.libusb_release_interface(handle, 0)
        finally:
            lib.libusb_close(handle)


class Transport:
    def __init__(self, lib, handle):
        self.lib, self.handle = lib, handle

    def control(self, request, size=8, *, value=0, index=0, printer_class=False):
        return self._get(0xA1 if printer_class else 0xC1, request, size, value, index)

    def _get(self, kind, request, size, value=0, index=0):
        if not 0 < size <= 1024:
            raise DeviceError("Invalid control request length")
        buf = c.create_string_buffer(size)
        n = _check(
            self.lib.libusb_control_transfer(
                self.handle,
                kind,
                request,
                value,
                index,
                buf,
                size,
                TIMEOUT,
            )
        )
        return buf.raw[:n]

    def link(self):
        # Standard USB GET_DESCRIPTOR and GET_STATUS only. Reading the halt
        # bits leaves them untouched. Never clear a stall under another job.
        config = self._get(0x80, 6, 1024, value=0x200)
        speed = self.lib.libusb_get_device_speed(
            self.lib.libusb_get_device(self.handle)
        )
        info = link_info(config, speed)
        for key, endpoint in (
            ("self_powered", 0),
            ("input_stalled", IN),
            ("output_stalled", OUT),
        ):
            try:
                data = self._get(0x82 if endpoint else 0x80, 0, 2, index=endpoint)
                info[key] = bool(data[0] & 1) if len(data) == 2 else None
            except (Busy, Missing):
                raise
            except DeviceError:
                info[key] = None
        return info

    def _bulk(self, endpoint, buf, timeout):
        actual = c.c_int()
        _check(
            self.lib.libusb_bulk_transfer(
                self.handle, endpoint, buf, len(buf), c.byref(actual), timeout
            )
        )
        return actual.value

    def send(self, request):
        if not 1 <= len(request) <= 4096:
            raise DeviceError("Invalid USB message length")
        if self._bulk(
            OUT, c.create_string_buffer(request, len(request)), TIMEOUT
        ) != len(request):
            raise DeviceError("Incomplete USB request")

    def exchange(self, request, size):
        if not 0 < size <= MAX_READ:
            raise DeviceError("Invalid USB response length")
        self.send(request)
        return self.receive(size)

    def receive(self, size):
        if not 0 < size <= MAX_READ:
            raise DeviceError("Invalid USB response length")
        # A device may fragment a reply. Align the last read to wMaxPacketSize
        # and bound both the number of bytes and the total transfer time.
        end = time.monotonic() + (TIMEOUT / 1000 if size <= 16 else 5.0)
        data = bytearray()
        while len(data) < size:
            remaining = int((end - time.monotonic()) * 1000)
            if remaining <= 0:
                raise TimedOut("USB reply timed out")
            buf = c.create_string_buffer(
                min(16384, ((size - len(data) + 511) // 512) * 512)
            )
            n = self._bulk(IN, buf, remaining)
            if not n or len(data) + n > size:
                raise DeviceError("Unexpected USB reply length")
            data.extend(buf.raw[:n])
        return bytes(data)


def link_info(config, speed):
    """Decode the single bidirectional printer interface without serials."""
    if (
        len(config) < 9
        or config[:2] != b"\x09\x02"
        or int.from_bytes(config[2:4], "little") != len(config)
    ):
        raise DeviceError("Malformed USB configuration")
    offset = 9
    printer = False
    packets = {}
    interfaces = set()
    alternate_settings = 0
    dfu = False
    while offset < len(config):
        n = config[offset]
        if n < 2 or offset + n > len(config):
            raise DeviceError("Malformed USB descriptor")
        part = config[offset : offset + n]
        if part[1] == 4:
            if n < 9:
                raise DeviceError("Malformed USB interface")
            interfaces.add(part[2])
            alternate_settings += int(part[3] != 0)
            if part[5:8] in (b"\xfe\x01\x01", b"\xfe\x01\x02"):
                dfu = True
            printer = part[2:4] == b"\0\0" and part[5:8] == b"\x07\x01\x02"
        elif printer and part[1] == 5 and n >= 7 and part[3] & 3 == 2:
            packets[part[2]] = int.from_bytes(part[4:6], "little") & 0x7FF
        offset += n
    if len(interfaces) != config[4]:
        raise DeviceError("Inconsistent USB interface count")
    if not packets.get(IN) or not packets.get(OUT):
        raise DeviceError("Expected a bidirectional M2026 printer interface")
    return {
        "interface_count": len(interfaces),
        "alternate_settings": alternate_settings,
        "dfu_interface": dfu,
        "speed_mbps": {1: 1.5, 2: 12, 3: 480, 4: 5000, 5: 10000}.get(speed),
        "max_bus_current_ma": config[8] * (8 if speed >= 4 else 2),
        "can_wake_host": bool(config[7] & 0x20),
        "input_packet_bytes": packets[IN],
        "output_packet_bytes": packets[OUT],
    }
