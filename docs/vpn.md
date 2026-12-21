# Print over a VPN

[All guides](README.md) · [Home Wi-Fi printing](printing.md) · [Print Desk](print-desk.md)

At home, print directly to the Pi. Away from home, connect to your existing VPN and send jobs to a private relay on your home server. Both routes use the same queue, so you can check a remote job when you get home.

```text
At home    Phone or laptop ─── Wi-Fi ────────────────────┐
                                                         ├── Pi Zero ── USB ── M2026
Away       Phone or laptop ─── VPN ─── home server ──────┘
                                       TCP relay
```

The image includes the print queue. You supply the VPN, the TCP relay and any private DNS or HTTPS service. Print Desk is optional unless you want it to serve an AirPrint profile.

## Set up the relay

1. Give the Pi a stable LAN address, for example with a DHCP reservation. From the home server, check `http://m2026.local:631/printers/M2026` or use the Pi’s address if the server cannot resolve `.local`.
2. On the home server, bind a TCP listener to **only the VPN interface’s private address on port 631**. Forward connections to the Pi’s LAN address on port 631. Restrict access to trusted VPN clients. The server opens the connection to the Pi over the LAN, which the [Pi’s CUPS policy](../pi/cups.py) allows.
3. If you also host a dashboard, give it a trusted HTTPS certificate and configure private DNS so VPN clients resolve its name to the relay. Set `DASHBOARD_HOST` on the Pi to that name. This permits the name in CUPS and sets **Show Printer Web Page**. Apply it when [building the card](setup.md#optional-settings) or by [updating an existing Pi](updates.md). Without a dashboard, use the relay’s private IPv4 address directly.

**Keep TCP 631 off the public internet.** The VPN protects the trip to the home server. The remaining hop uses the trusted LAN. CUPS administration stays local to the Pi.

## Connect a client

Join the VPN. Bonjour discovery of `m2026.local` normally stays on the home LAN. Use the private relay address instead. For a relay named `desk.example.test`, the queue is `ipp://desk.example.test:631/printers/M2026`. Replace the example with your own host.

```sh
./printer jobs --host desk.example.test
```

Once the queue responds, `./printer print document.pdf --host desk.example.test` sends a real job. For repeated use, set `PRINTER_HOST` to the relay hostname or IPv4 address in your local `.env`. Remove the override to return to the default LAN host.

## Add an AirPrint destination on iPhone or iPad

If the printer doesn’t appear while away, [Print Desk](print-desk.md#deployment) can serve an optional, removable [AirPrint profile](../desk/airprint.py). Home Wi-Fi printing needs no profile.

1. Set these **Print Desk service variables** on the home server, substituting the private IPv4 address of the VPN listener and a stable reverse DNS identifier.

   ```dotenv
   AIRPRINT_RELAY_IP=172.20.50.1
   AIRPRINT_PROFILE_ID=test.example.desk.vpn
   ```

2. Restart Print Desk. With the VPN connected, open your dashboard in Safari, choose **Device** and download the profile.
3. Review the destination in Settings before installing. The unsigned profile carries a single [Apple AirPrint payload](https://github.com/apple/device-management/blob/release/mdm/profiles/com.apple.airprint.yaml) with the relay IP and queue path. It contains no certificates, account details, VPN keys or device management settings.
4. Keep the VPN connected when you use that printer entry. On home Wi-Fi you can still select the locally discovered Samsung.

## Verify the relay without printing

On a Mac with the VPN connected and the dashboard certificate trusted, set `DASHBOARD_HOST` and the expected `AIRPRINT_RELAY_IP` in the checkout’s `.env`. This second copy of the IP lets the test check the downloaded profile independently. It does not configure the server.

```sh
bash tests/wireguard.sh
```

The [test](../tests/wireguard.sh) checks the profile destination, job acceptance, admin restrictions and supported formats using IPP 1.1 and 2.0. If you also have access to home Wi-Fi, compare all three queue identities by supplying the Pi’s LAN name and the relay’s DNS name.

```sh
bash tests/wireguard.sh m2026.local desk.example.test
```

The test validates jobs without submitting a document. Physical output from an off-site phone still needs an end-to-end check.
