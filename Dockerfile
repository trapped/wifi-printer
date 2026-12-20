FROM debian:trixie-slim AS tools
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    cargo rustfmt gcc libcups2-dev cups cups-filters cups-ipp-utils avahi-daemon \
    python3 python3-yaml mtools avahi-utils libnss-mdns dbus fonts-dejavu-core xz-utils fdisk parted e2fsprogs dosfstools ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /work

# CUPS normally advertises computer sharing and builds both web links from its listening address.
# Use the same signed Raspberry Pi OS source as the card, including its
# distribution patches. Only source packages come from the Pi archive.
FROM tools AS scheduler
RUN curl -fsSL --retry 3 https://archive.raspberrypi.com/debian/pool/main/r/raspberrypi-archive-keyring/raspberrypi-archive-keyring_2025.1+rpt1_all.deb -o /tmp/keyring.deb \
    && echo '2e727149d7acb8cc7f604e66d0049161039c8aa1eaf1175e54f9e69d963d60e4  /tmp/keyring.deb' | sha256sum -c - \
    && dpkg-deb -x /tmp/keyring.deb /tmp/raspi \
    && echo 'deb-src [signed-by=/tmp/raspi/usr/share/keyrings/raspberrypi-archive-keyring.pgp] https://archive.raspberrypi.com/debian trixie main' >/etc/apt/sources.list.d/raspi.list \
    && apt-get update -o APT::Update::Error-Mode=any \
    && apt-get source --only-source cups \
    && DEBIAN_FRONTEND=noninteractive apt-get -y --no-install-recommends build-dep ./cups-*/ \
    && cd cups-*/ && dpkg-parsechangelog -SVersion >/cups-version \
    && debian/rules override_dh_auto_configure
COPY pi/cups-airprint.patch /tmp/
RUN cd cups-*/ && patch -p1 --fuzz=0 < /tmp/cups-airprint.patch \
    && make -C cups -j4 libcups.so.2 \
    && make -C scheduler -j4 cupsd \
    && install -s -m 755 scheduler/cupsd /cupsd

FROM tools AS project
COPY --from=scheduler /cupsd /usr/sbin/cupsd
COPY --from=scheduler /cups-version /usr/lib/m2026/cups-version
COPY . .
RUN cargo build --release --locked --offline \
    && install target/release/rastertom2026 /usr/lib/cups/filter/ \
    && bash pi/install.sh \
    && python3 driver/ppd.py > /etc/cups/ppd/M2026.ppd \
    && cupstestppd /etc/cups/ppd/M2026.ppd \
    && python3 pi/cups.py desk.example.test < /usr/share/cups/cupsd.conf.default > /etc/cups/cupsd.conf \
    && install -m 600 pi/printers.conf /etc/cups/printers.conf \
    && cupsd -t

FROM project AS emulator
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    qemu-system-arm device-tree-compiler && rm -rf /var/lib/apt/lists/*

FROM project AS release
