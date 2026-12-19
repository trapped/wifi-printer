import AppKit
import IOKit

let options = Set(CommandLine.arguments.dropFirst())
guard options.isSubset(of: ["--card", "--check"]) else {
  fputs("Usage: ./printer align [--card] [--check]\n", stderr)
  exit(2)
}
let cardMode = options.contains("--card")

// Read only the IORegistry. Never claim the interface or wake a sleeping printer.
@Sendable func devices() -> (Hubs, UInt64?) {
  var iterator: io_iterator_t = 0
  guard
    IOServiceGetMatchingServices(
      kIOMainPortDefault, IOServiceMatching("IOUSBHostDevice"), &iterator) == KERN_SUCCESS
  else { return (Hubs(), nil) }
  defer { IOObjectRelease(iterator) }
  var hubs = Hubs()
  var printer: UInt64?
  while true {
    let d = IOIteratorNext(iterator)
    if d == 0 { break }
    defer { IOObjectRelease(d) }
    func prop(_ name: String) -> Int? {
      IORegistryEntryCreateCFProperty(d, name as CFString, kCFAllocatorDefault, 0)?
        .takeRetainedValue() as? Int
    }
    let vendor = prop("idVendor")
    hubs.observe(deviceClass: prop("bDeviceClass"), version: prop("bcdUSB"))
    if vendor == 0x04e8 && prop("idProduct") == 0x3321 {
      var id: UInt64 = 0
      IORegistryEntryGetRegistryEntryID(d, &id)
      printer = id
    }
  }
  return (hubs, printer)
}

// A hub can lose its USB 3 card reader while its USB 2 printer still works.
// Check the whole removable medium so an empty reader cannot look connected.
@Sendable func usbParent(_ entry: io_registry_entry_t) -> Bool {
  var child = entry
  IOObjectRetain(child)
  defer { IOObjectRelease(child) }
  while true {
    var parent: io_registry_entry_t = 0
    guard IORegistryEntryGetParentEntry(child, kIOServicePlane, &parent) == KERN_SUCCESS
    else { return false }
    IOObjectRelease(child)
    child = parent
    if IOObjectConformsTo(child, "IOUSBHostDevice") != 0 { return true }
  }
}

@Sendable func usbMedia() -> [(id: UInt64, label: String)] {
  var iterator: io_iterator_t = 0
  guard
    IOServiceGetMatchingServices(
      kIOMainPortDefault, IOServiceMatching("IOMedia"), &iterator
    ) == KERN_SUCCESS
  else { return [] }
  defer { IOObjectRelease(iterator) }
  var result: [(UInt64, String)] = []
  while true {
    let entry = IOIteratorNext(iterator)
    if entry == 0 { break }
    defer { IOObjectRelease(entry) }
    func prop(_ name: String) -> Any? {
      IORegistryEntryCreateCFProperty(
        entry, name as CFString, kCFAllocatorDefault, 0
      )?.takeRetainedValue()
    }
    var id: UInt64 = 0
    guard prop("Whole") as? Bool == true, prop("Removable") as? Bool == true,
      let size = prop("Size") as? UInt64, size >= 4 * 1024 * 1024 * 1024,
      let name = prop("BSD Name") as? String, usbParent(entry),
      IORegistryEntryGetRegistryEntryID(entry, &id) == KERN_SUCCESS
    else { continue }
    result.append((id, String(format: "%.1f GB • /dev/%@", Double(size) / 1e9, name)))
  }
  return result
}

@Sendable func target() -> (hub: Bool, id: UInt64?, detail: String) {
  let (hubs, printer) = devices()
  let hub = hubs.detected
  if cardMode {
    let disks = usbMedia()
    if disks.count > 1 { return (true, nil, "Multiple removable USB disks detected") }
    if let card = disks.first { return (true, card.id, card.label) }
    return (
      hub || printer != nil, nil,
      printer == nil
        ? "Waiting for a removable USB disk of at least 4 GiB"
        : "Printer connected • waiting for the card reader"
    )
  }
  if let id = printer { return (hub, id, "M2026") }
  return (hub, nil, hubs.printerHint)
}

if options.contains("--check") {
  let snapshot = target()
  print(snapshot.detail)
  exit(snapshot.id == nil ? 1 : 0)
}

// These additional diagnostics are optional on other Mac models.
@Sendable func portInfo() -> (String, Int) {
  var ports = [String]()
  var failures = 0
  for kind in ["AppleTCControllerType10", "AppleUSB20XHCIARMPort"] {
    var iterator: io_iterator_t = 0
    guard
      IOServiceGetMatchingServices(kIOMainPortDefault, IOServiceMatching(kind), &iterator)
        == KERN_SUCCESS
    else { continue }
    defer { IOObjectRelease(iterator) }
    while true {
      let d = IOIteratorNext(iterator)
      if d == 0 { break }
      defer { IOObjectRelease(d) }
      func field(_ name: String) -> Any? {
        IORegistryEntryCreateCFProperty(d, name as CFString, kCFAllocatorDefault, 0)?
          .takeRetainedValue()
      }
      if let number = field("PortNumber") as? Int {
        let active = field("ConnectionActive") as? Bool == true
        let side = field("PlugOrientation") as? Int ?? 0
        let status = active ? "plug detected (\(side))" : "empty"
        ports.append("USB-C \(number)   \(status)")
      }
      if let counters = field("port-statistics") as? [String: Any] {
        failures += counters["kPortStatEnumerationFailureCount"] as? Int ?? 0
      }
    }
  }
  return (ports.sorted().joined(separator: "       "), failures)
}

MainActor.assumeIsolated {
  let app = NSApplication.shared
  app.setActivationPolicy(.regular)
  let window = NSWindow(
    contentRect: NSRect(x: 0, y: 0, width: 580, height: 367),
    styleMask: [.titled, .closable, .miniaturizable], backing: .buffered, defer: false)
  window.title = cardMode ? "Pi Zero microSD  •  USB alignment" : "Samsung M2026  •  USB alignment"
  window.center()
  window.appearance = NSAppearance(named: .darkAqua)
  @MainActor func label(_ y: Int, _ size: CGFloat, _ weight: NSFont.Weight) -> NSTextField {
    let v = NSTextField(labelWithString: "")
    v.frame = NSRect(x: 14, y: y, width: 552, height: Int(size * 1.55))
    v.font = .monospacedDigitSystemFont(ofSize: size, weight: weight)
    v.alignment = .center
    v.textColor = .white
    window.contentView!.addSubview(v)
    return v
  }
  let ports = label(321, 16, .semibold)
  let errors = label(288, 15, .medium)
  let initialFailures = portInfo().1
  var lastPorts = portInfo().0
  let title = label(194, 43, .bold)
  let detail = label(158, 18, .medium)
  let meter = NSProgressIndicator(frame: NSRect(x: 56, y: 122, width: 468, height: 16))
  meter.isIndeterminate = false
  meter.maxValue = 5
  window.contentView!.addSubview(meter)
  let stats = label(73, 16, .medium)
  let sound = NSButton(checkboxWithTitle: "Sound on connection changes", target: nil, action: nil)
  sound.state = .on
  sound.frame = NSRect(x: 174, y: 22, width: 260, height: 28)
  window.contentView!.addSubview(sound)
  var previous: UInt64?
  var lastHub = false
  var lastHint: String?
  var stable = false
  var since = ProcessInfo.processInfo.systemUptime
  var best = 0.0
  var drops = 0
  @MainActor func chime(_ name: String) {
    if sound.state == .on { NSSound(named: NSSound.Name(name))?.play() }
  }
  let update: @MainActor @Sendable () -> Void = {
    let (hub, id, description) = target()
    let (info, failures) = portInfo()
    if info != lastPorts && id == nil { chime("Tink") }
    lastPorts = info
    ports.stringValue = info
    errors.stringValue =
      info.isEmpty
      ? "" : "USB device recognition failures this session: \(max(0,failures-initialFailures))"
    let now = ProcessInfo.processInfo.systemUptime
    if previous != id {
      if previous != nil { drops += 1 }
      chime(id != nil ? "Ping" : "Basso")
      since = now
      stable = false
    } else if id == nil, hub != lastHub || (lastHint != nil && description != lastHint) {
      chime(hub ? "Pop" : "Basso")
    }
    previous = id
    lastHub = hub
    lastHint = description
    let seconds = id == nil ? 0 : now - since
    best = max(best, seconds)
    if seconds >= 5 && !stable {
      stable = true
      chime("Glass")
    }
    let connected = cardMode ? "USB disk connected" : "Printer connected"
    let absent = cardMode ? "No USB disk" : "No USB printer"
    title.stringValue =
      stable ? connected : id != nil ? "Hold still" : hub ? "Hub detected" : absent
    detail.stringValue =
      id == nil ? description : description + String(format: "  •  %.1f s", seconds)
    meter.doubleValue = min(5, seconds)
    stats.stringValue = String(format: "Best  %.1f s      •      Disconnects  %d", best, drops)
    window.backgroundColor =
      stable
      ? NSColor(red: 0.02, green: 0.32, blue: 0.23, alpha: 1)
      : hub || id != nil
        ? NSColor(red: 0.46, green: 0.28, blue: 0.04, alpha: 1)
        : NSColor(red: 0.42, green: 0.08, blue: 0.12, alpha: 1)
  }
  _ = NotificationCenter.default.addObserver(
    forName: NSWindow.willCloseNotification, object: window, queue: .main
  ) { _ in
    Task { @MainActor in NSApp.terminate(nil) }
  }
  update()
  _ = Timer.scheduledTimer(withTimeInterval: 0.12, repeats: true) { _ in
    Task { @MainActor in update() }
  }
  window.makeKeyAndOrderFront(nil)
  app.activate(ignoringOtherApps: true)
  app.run()
}
