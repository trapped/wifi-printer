@main
struct TestHubs {
  static func main() {
    var hubs = Hubs()
    // The empty Genesys reader also uses vendor 05e3, but isn't a hub.
    hubs.observe(deviceClass: 0, version: 0x0310)
    precondition(!hubs.detected)
    precondition(!hubs.hasUSB2)

    hubs.observe(deviceClass: 9, version: 0x0320)
    precondition(hubs.detected && !hubs.hasUSB2)
    precondition(hubs.printerHint.contains("USB 2 missing"))
    hubs.observe(deviceClass: 9, version: 0x0210)
    precondition(hubs.hasUSB2)
    precondition(hubs.printerHint.contains("USB 2 hub visible"))

    var reversed = Hubs()
    reversed.observe(deviceClass: 9, version: 0x0200)
    reversed.observe(deviceClass: 9, version: 0x0300)
    precondition(reversed.printerHint == hubs.printerHint)

    var unknown = Hubs()
    unknown.observe(deviceClass: 9, version: nil)
    unknown.observe(deviceClass: 9, version: 0x0300)
    precondition(unknown.detected && !unknown.hasUSB2)
    precondition(!unknown.printerHint.contains("USB 2 missing"))
    print("USB alignment distinguishes USB 2, USB 3, unknown hubs and readers.")
  }
}
