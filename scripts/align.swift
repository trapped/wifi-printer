import AppKit
import IOKit

// Read only the IORegistry. Never claim the interface or wake a sleeping printer.
func devices() -> (Bool, UInt64?) {
    var iterator: io_iterator_t = 0
    guard IOServiceGetMatchingServices(kIOMainPortDefault, IOServiceMatching("IOUSBHostDevice"), &iterator) == KERN_SUCCESS else { return (false,nil) }
    defer { IOObjectRelease(iterator) }
    var hub = false
    var printer: UInt64?
    while true {
        let d = IOIteratorNext(iterator)
        if d == 0 { break }
        defer { IOObjectRelease(d) }
        func prop(_ name: String) -> Int? {
            IORegistryEntryCreateCFProperty(d, name as CFString, kCFAllocatorDefault, 0)?.takeRetainedValue() as? Int
        }
        let vendor = prop("idVendor")
        if prop("bDeviceClass") == 9 || vendor == 0x05e3 { hub = true }
        if vendor == 0x04e8 && prop("idProduct") == 0x3321 {
            var id: UInt64 = 0
            IORegistryEntryGetRegistryEntryID(d, &id)
            printer = id
        }
    }
    return (hub, printer)
}

// These additional diagnostics are optional on other Mac models.
func portInfo() -> (String, Int) {
    var ports = [String]()
    var failures = 0
    for kind in ["AppleTCControllerType10", "AppleUSB20XHCIARMPort"] {
        var iterator: io_iterator_t = 0
        guard IOServiceGetMatchingServices(kIOMainPortDefault, IOServiceMatching(kind), &iterator) == KERN_SUCCESS else { continue }
        defer { IOObjectRelease(iterator) }
        while true {
            let d = IOIteratorNext(iterator)
            if d == 0 { break }
            defer { IOObjectRelease(d) }
            func field(_ name:String) -> Any? {
                IORegistryEntryCreateCFProperty(d, name as CFString, kCFAllocatorDefault, 0)?.takeRetainedValue()
            }
            if let number = field("PortNumber") as? Int {
                let active = field("ConnectionActive") as? Bool == true
                let side = field("PlugOrientation") as? Int ?? 0
                let status = active ? "plug detected (\(side))" : "empty"
                ports.append("USB-C \(number)   \(status)")
            }
            if let counters = field("port-statistics") as? [String:Any] {
                failures += counters["kPortStatEnumerationFailureCount"] as? Int ?? 0
            }
        }
    }
    return (ports.sorted().joined(separator:"       "),failures)
}

let app = NSApplication.shared
app.setActivationPolicy(.regular)
let window = NSWindow(contentRect: NSRect(x:0,y:0,width:580,height:367),
                      styleMask:[.titled,.closable,.miniaturizable],backing:.buffered,defer:false)
window.title = "Samsung M2026  •  USB alignment"
window.center()
window.appearance = NSAppearance(named:.darkAqua)
func label(_ y:Int, _ size:CGFloat, _ weight:NSFont.Weight) -> NSTextField {
    let v = NSTextField(labelWithString:"")
    v.frame = NSRect(x:14,y:y,width:552,height:Int(size*1.55))
    v.font = .monospacedDigitSystemFont(ofSize:size,weight:weight)
    v.alignment = .center
    v.textColor = .white
    window.contentView!.addSubview(v)
    return v
}
let ports = label(321,16,.semibold), errors = label(288,15,.medium)
let initialFailures = portInfo().1
var lastPorts = portInfo().0
let title = label(194,43,.bold), detail = label(158,18,.medium)
let meter = NSProgressIndicator(frame:NSRect(x:56,y:122,width:468,height:16))
meter.isIndeterminate = false
meter.maxValue = 5
window.contentView!.addSubview(meter)
let stats = label(73,16,.medium)
let sound = NSButton(checkboxWithTitle:"Sound on connection changes",target:nil,action:nil)
sound.state = .on
sound.frame = NSRect(x:174,y:22,width:260,height:28)
window.contentView!.addSubview(sound)
var previous: UInt64?
var lastHub = false, stable = false
var since = ProcessInfo.processInfo.systemUptime, best = 0.0, drops = 0
func chime(_ name:String) {
    if sound.state == .on { NSSound(named:NSSound.Name(name))?.play() }
}
func update() {
    let (hub,id) = devices()
    let (info, failures) = portInfo()
    if info != lastPorts && id == nil { chime("Tink") }
    lastPorts = info
    ports.stringValue = info
    errors.stringValue = info.isEmpty ? "" : "USB device recognition failures this session: \(max(0,failures-initialFailures))"
    let now = ProcessInfo.processInfo.systemUptime
    if previous != id {
        if previous != nil { drops += 1 }
        chime(id != nil ? "Ping":"Basso")
        since = now
        stable = false
    } else if id == nil && hub != lastHub { chime(hub ? "Pop":"Basso") }
    previous = id
    lastHub = hub
    let seconds = id == nil ? 0 : now-since
    best = max(best, seconds)
    if seconds >= 5 && !stable { stable = true; chime("Glass") }
    title.stringValue = stable ? "Printer connected" : id != nil ? "Hold still" : hub ? "Hub detected" : "No USB printer"
    detail.stringValue = id != nil ? String(format:"M2026  •  %.1f seconds connected",seconds) :
        hub ? "Waiting for the Samsung printer" : "Waiting for a USB data connection"
    meter.doubleValue = min(5,seconds)
    stats.stringValue = String(format:"Best  %.1f s      •      Disconnects  %d",best,drops)
    window.backgroundColor = stable ? NSColor(red:0.02,green:0.32,blue:0.23,alpha:1) :
        hub || id != nil ? NSColor(red:0.46,green:0.28,blue:0.04,alpha:1) : NSColor(red:0.42,green:0.08,blue:0.12,alpha:1)
}
let observer = NotificationCenter.default.addObserver(forName:NSWindow.willCloseNotification,object:window,queue:.main) { _ in NSApp.terminate(nil) }
update()
let timer = Timer.scheduledTimer(withTimeInterval:0.12,repeats:true) { _ in update() }
window.makeKeyAndOrderFront(nil)
app.activate(ignoringOtherApps:true)
app.run()
