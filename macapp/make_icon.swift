// Zeichnet das App-Symbol (1024 × 1024 PNG). Neutrales Symbol, kein Firmenlogo.
//   swift macapp/make_icon.swift ausgabe.png
import Cocoa

let size = 1024.0
let out = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "icon.png"
let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size), pixelsHigh: Int(size),
                           bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                           colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
NSGraphicsContext.saveGraphicsState()
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)

func color(_ hex: Int) -> NSColor {
    NSColor(red: CGFloat(hex >> 16 & 255) / 255, green: CGFloat(hex >> 8 & 255) / 255,
            blue: CGFloat(hex & 255) / 255, alpha: 1)
}

// Grundfläche im macOS-Raster (824 px mit Rand), dunkelgrün
let rect = NSRect(x: 100, y: 100, width: 824, height: 824)
let base = NSBezierPath(roundedRect: rect, xRadius: 185, yRadius: 185)
NSGradient(starting: color(0x0F4A37), ending: color(0x0A2F24))!.draw(in: base, angle: -90)

// grüner Balken
let bar = NSBezierPath(roundedRect: NSRect(x: 230, y: 300, width: 564, height: 34), xRadius: 17, yRadius: 17)
color(0x3DCD58).setFill()
bar.fill()

// Schrift
func draw(_ text: String, font: NSFont, color c: NSColor, y: CGFloat) {
    let attrs: [NSAttributedString.Key: Any] = [.font: font, .foregroundColor: c]
    let s = NSAttributedString(string: text, attributes: attrs)
    let w = s.size().width
    s.draw(at: NSPoint(x: (size - w) / 2, y: y))
}
let big = NSFont(name: "Century Gothic Bold", size: 300) ?? NSFont.systemFont(ofSize: 300, weight: .bold)
let small = NSFont(name: "Century Gothic", size: 96) ?? NSFont.systemFont(ofSize: 96, weight: .regular)
draw("32U", font: big, color: .white, y: 390)
draw("LEXIUM", font: small, color: color(0x8AE19B), y: 170)

NSGraphicsContext.restoreGraphicsState()
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: out))
print("Symbol geschrieben: \(out)")
