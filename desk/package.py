"""Build the reproducible, portable private deployment artifact. No secrets."""

import hashlib
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from .web import ASSETS

ROOT = Path(__file__).resolve().parents[1]
INCLUDE = (
    "LICENSE",
    "desk/__init__.py",
    "desk/__main__.py",
    "desk/airprint.py",
    "desk/storage.py",
    "desk/monitor.py",
    "desk/web.py",
    "driver/__init__.py",
    "driver/ipp.py",
    *("desk/static/" + name for name in ASSETS),
)


def build(destination):
    with ZipFile(destination, "w", compression=ZIP_STORED) as archive:

        def add(name, data):
            info = ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)

        add("__main__.py", b"from desk.__main__ import main\nmain()\n")
        for path in sorted(INCLUDE):
            add(path, (ROOT / path).read_bytes())
    return hashlib.sha256(destination.read_bytes()).hexdigest()


if __name__ == "__main__":
    path = ROOT / "dist" / "print-desk.pyz"
    path.parent.mkdir(mode=0o700, exist_ok=True)
    print(build(path), path.name)
