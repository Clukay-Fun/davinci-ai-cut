import AppKit

// Render a selected, authorized local PNG or an original line illustration.
// A transparent full frame lets the still remain replaceable on its own track.
let args = CommandLine.arguments
guard args.count == 5, let width = Int(args[1]), let height = Int(args[2]),
  let rep = NSBitmapImageRep(
    bitmapDataPlanes: nil, pixelsWide: width,
    pixelsHigh: height, bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
    colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0),
  let ctx = NSGraphicsContext(bitmapImageRep: rep)
else { exit(1) }
NSGraphicsContext.current = ctx
let g = ctx.cgContext
g.clear(CGRect(x: 0, y: 0, width: width, height: height))
let side = Double(width) * 0.145
g.translateBy(x: Double(width) * 0.19 - side / 2, y: Double(height) * 0.854 - side / 2)
g.scaleBy(x: side / 100, y: side / 100)
if args[3] == "phone" || args[3] == "message" {
  g.setStrokeColor(NSColor(srgbRed: 0.15, green: 0.91, blue: 0.78, alpha: 1).cgColor)
  g.setLineWidth(6)
  g.setLineCap(.round)
  g.setLineJoin(.round)
  if args[3] == "phone" {
    g.addPath(
      CGPath(
        roundedRect: CGRect(x: 23, y: 5, width: 54, height: 90), cornerWidth: 10, cornerHeight: 10,
        transform: nil))
    g.move(to: CGPoint(x: 42, y: 85))
    g.addLine(to: CGPoint(x: 58, y: 85))
    g.move(to: CGPoint(x: 46, y: 16))
    g.addLine(to: CGPoint(x: 54, y: 16))
    g.strokePath()
  } else {
    g.addLines(between: [
      CGPoint(x: 9, y: 83), CGPoint(x: 91, y: 83), CGPoint(x: 91, y: 27),
      CGPoint(x: 44, y: 27), CGPoint(x: 24, y: 9), CGPoint(x: 24, y: 27), CGPoint(x: 9, y: 27),
      CGPoint(x: 9, y: 83),
    ])
    for i in [46, 63] {
      g.move(to: CGPoint(x: 27, y: i))
      g.addLine(to: CGPoint(x: 73, y: i))
    }
    g.strokePath()
  }
} else {
  guard let src = NSBitmapImageRep(data: try Data(contentsOf: URL(fileURLWithPath: args[3]))),
    let image = src.cgImage
  else { exit(2) }
  let scale = 98.0 / Double(max(image.width, image.height))
  let w = Double(image.width) * scale
  let h = Double(image.height) * scale
  g.draw(image, in: CGRect(x: (100 - w) / 2, y: (100 - h) / 2, width: w, height: h))
}
guard let data = rep.representation(using: .png, properties: [:]) else { exit(3) }
try data.write(to: URL(fileURLWithPath: args[4]), options: .withoutOverwriting)
