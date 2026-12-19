FROM debian:trixie-slim AS tools
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    cargo rustfmt gcc libcups2-dev cups cups-filters cups-ipp-utils avahi-daemon \
    python3 python3-yaml mtools avahi-utils libnss-mdns dbus fonts-dejavu-core xz-utils fdisk parted e2fsprogs dosfstools ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /work

FROM tools AS project
COPY . .
RUN cargo build --release --locked --offline \
    && install target/release/rastertom2026 /usr/lib/cups/filter/ \
    && bash pi/install.sh \
    && python3 driver/ppd.py > /etc/cups/ppd/M2026.ppd \
    && cupstestppd /etc/cups/ppd/M2026.ppd \
    && python3 pi/cups.py < /usr/share/cups/cupsd.conf.default > /etc/cups/cupsd.conf \
    && install -m 600 pi/printers.conf /etc/cups/printers.conf \
    && cupsd -t

FROM project AS emulator
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    qemu-system-arm device-tree-compiler && rm -rf /var/lib/apt/lists/*

FROM project AS release
