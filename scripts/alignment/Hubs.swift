// A USB 3 dock can enumerate its two hubs independently. Only the USB 2
// side carries the M2026. A vendor ID alone can also match a card reader.
struct Hubs {
  private(set) var hasUSB2 = false
  private var hasUSB3 = false
  private var unknown = false

  mutating func observe(deviceClass: Int?, version: Int?) {
    guard deviceClass == 9 else { return }
    switch version ?? 0 {
    case 0x0200..<0x0300: hasUSB2 = true
    case 0x0300...0xFFFF: hasUSB3 = true
    default: unknown = true
    }
  }

  var detected: Bool { hasUSB2 || hasUSB3 || unknown }

  var printerHint: String {
    if hasUSB2 { return "USB 2 hub visible • check printer power and cable" }
    if unknown { return "Waiting for the Samsung printer" }
    if hasUSB3 { return "USB 3 hub only • USB 2 missing • check the Mac plug" }
    return "Waiting for a USB data connection"
  }
}
