// Draws the app icon for Agent Sessions.app: swift tray/make_icon.swift <out.iconset>
// then iconutil -c icns <out.iconset> -o tray/AppIcon.icns. A macOS-style rounded square in the page's purple,
// with the two speech bubbles of the menu bar icon and an amber dot for "waiting for you".
import AppKit

func draw(_ size: CGFloat) -> NSBitmapImageRep {
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size), pixelsHigh: Int(size), bitsPerSample: 8,
                               samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    let s = size / 1024  // drawn on a 1024 grid; macOS icons keep a margin around the shape
    let tile = NSRect(x: 100 * s, y: 100 * s, width: 824 * s, height: 824 * s)
    let shape = NSBezierPath(roundedRect: tile, xRadius: 185 * s, yRadius: 185 * s)

    // A soft drop shadow under the tile.
    NSGraphicsContext.saveGraphicsState()
    let shadow = NSShadow()
    shadow.shadowColor = NSColor.black.withAlphaComponent(0.35)
    shadow.shadowBlurRadius = 24 * s
    shadow.shadowOffset = NSSize(width: 0, height: -10 * s)
    shadow.set()
    NSColor(red: 0.36, green: 0.29, blue: 0.84, alpha: 1).setFill()
    shape.fill()
    NSGraphicsContext.restoreGraphicsState()

    // The tile: the page's purple, lighter at the top.
    NSGradient(starting: NSColor(red: 0.55, green: 0.47, blue: 0.98, alpha: 1),
               ending: NSColor(red: 0.30, green: 0.22, blue: 0.74, alpha: 1))!.draw(in: shape, angle: -90)
    // A faint highlight along the top edge.
    NSGraphicsContext.saveGraphicsState()
    shape.addClip()
    NSGradient(starting: NSColor.white.withAlphaComponent(0.22), ending: NSColor.white.withAlphaComponent(0))!
        .draw(in: NSRect(x: tile.minX, y: tile.midY, width: tile.width, height: tile.height / 2), angle: -90)
    NSGraphicsContext.restoreGraphicsState()

    // The two speech bubbles, white.
    let config = NSImage.SymbolConfiguration(pointSize: 380 * s, weight: .medium)
        .applying(NSImage.SymbolConfiguration(paletteColors: [.white]))
    if let bubbles = NSImage(systemSymbolName: "bubble.left.and.bubble.right.fill", accessibilityDescription: nil)?.withSymbolConfiguration(config) {
        let b = bubbles.size
        bubbles.draw(in: NSRect(x: tile.midX - b.width / 2, y: tile.midY - b.height / 2 - 24 * s, width: b.width, height: b.height))
    }

    // An amber dot at the top right: a chat waiting for you.
    let dot = NSRect(x: 712 * s, y: 712 * s, width: 150 * s, height: 150 * s)
    NSColor(red: 0.30, green: 0.22, blue: 0.74, alpha: 1).setFill()
    NSBezierPath(ovalIn: dot.insetBy(dx: -18 * s, dy: -18 * s)).fill()
    NSColor(red: 0.96, green: 0.69, blue: 0.25, alpha: 1).setFill()
    NSBezierPath(ovalIn: dot).fill()

    NSGraphicsContext.restoreGraphicsState()
    return rep
}

let folder = CommandLine.arguments[1]
try? FileManager.default.createDirectory(atPath: folder, withIntermediateDirectories: true)
for (name, size) in [("16x16", 16), ("16x16@2x", 32), ("32x32", 32), ("32x32@2x", 64), ("128x128", 128), ("128x128@2x", 256),
                     ("256x256", 256), ("256x256@2x", 512), ("512x512", 512), ("512x512@2x", 1024)] {
    let png = draw(CGFloat(size)).representation(using: .png, properties: [:])!
    try! png.write(to: URL(fileURLWithPath: "\(folder)/icon_\(name).png"))
}
