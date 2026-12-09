// Render Finder, Dock and menu bar artwork from the same mark as the workspace.
import AppKit

let input = URL(fileURLWithPath: CommandLine.arguments[1])
let iconset = URL(fileURLWithPath: CommandLine.arguments[2])
let menuFile = URL(fileURLWithPath: CommandLine.arguments[3])
let svg = try Data(contentsOf: input)
guard let mark = NSImage(data: svg) else { fatalError("Could not read BREMEN artwork") }

// The note's stem needs a little extra weight at menu bar and small Dock sizes.
let compactArtwork = try XMLDocument(data: svg)
guard let note = try compactArtwork.nodes(forXPath: "//*[@id='eighth-note']").first as? XMLElement,
      let ink = compactArtwork.rootElement()?.attribute(forName: "fill")?.stringValue else {
    fatalError("Missing BREMEN note or ink color")
}
for (name, value) in [("stroke", ink), ("stroke-width", String(Double(mark.size.height) * 0.024)),
                      ("stroke-linejoin", "round")] {
    note.addAttribute(XMLNode.attribute(withName: name, stringValue: value) as! XMLNode)
}
guard let compactMark = NSImage(data: compactArtwork.xmlData) else { fatalError("Could not read compact BREMEN artwork") }

func drawMark(_ image: NSImage, in bounds: CGRect) {
    let scale = min(bounds.width / image.size.width, bounds.height / image.size.height)
    let width = image.size.width * scale, height = image.size.height * scale
    image.draw(in: CGRect(x: bounds.midX - width / 2, y: bounds.midY - height / 2, width: width, height: height))
}

func png(_ width: Int, _ height: Int, at url: URL, draw: () -> Void) throws {
    let context = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
                            space: CGColorSpace(name: CGColorSpace.sRGB)!,
                            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    context.clear(CGRect(x: 0, y: 0, width: width, height: height))
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(cgContext: context, flipped: false)
    draw()
    NSGraphicsContext.restoreGraphicsState()
    let bitmap = NSBitmapImageRep(cgImage: context.makeImage()!)
    try bitmap.representation(using: .png, properties: [:])!.write(to: url)
}

let tileColor = NSColor(srgbRed: 24/255, green: 35/255, blue: 51/255, alpha: 1)
func drawIcon(_ size: Int, compact: Bool, square: Bool = false, at url: URL) throws {
    try png(size, size, at: url) {
        let n = CGFloat(size)
        let bounds = CGRect(x: 0, y: 0, width: n, height: n)
        let tile = bounds.insetBy(dx: n * 0.075, dy: n * 0.075)
        tileColor.setFill()
        if square {
            NSBezierPath(rect: bounds).fill()
        } else {
            NSBezierPath(roundedRect: tile, xRadius: n * 0.18, yRadius: n * 0.18).fill()
        }
        drawMark(compact ? compactMark : mark, in: tile.insetBy(dx: n * 0.075, dy: n * 0.075))
    }
}

for side in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let size = side * scale
        let filename = "icon_\(side)x\(side)" + (scale == 2 ? "@2x.png" : ".png")
        try drawIcon(size, compact: side <= 32, at: iconset.appendingPathComponent(filename))
    }
}

// The system supplies the foreground color for the menu bar template.
try png(60, 60, at: menuFile) { drawMark(compactMark, in: CGRect(x: 1, y: 1, width: 58, height: 58)) }

// Hosts that mask avatars supply their own shape and need an opaque square.
if CommandLine.arguments.count > 4 {
    let out = URL(fileURLWithPath: CommandLine.arguments[4])
    for size in [180, 192] {
        try drawIcon(size, compact: false, at: out.appendingPathComponent("bremen-\(size).png"))
    }
    try drawIcon(1024, compact: false, square: true, at: out.appendingPathComponent("bremen-square-1024.png"))
}
