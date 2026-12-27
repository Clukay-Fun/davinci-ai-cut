// macOS, offline. Supply either a local MP4/MOV or an already decoded PNG:
// swift scripts/match_reference_fonts.swift --frame 87 --stream 0 CLIP regions.json NEW_DIR [font-receipt.json]
// swift scripts/match_reference_fonts.swift frame.png regions.json NEW_DIR [font-receipt.json]
// Add --compare FRAME STREAM MOVIE REGIONS_JSON at the end for a decoded
// glyph-to-glyph check. Mark the same visible copy in the same reading order.
// Frame numbers count decoded frames from zero. Pass the verified main video stream's
// absolute ffprobe index. Rectangles use the displayed frame's top-left origin in pixels.
// regions.json: {"title":[{"text":"主题","rect":[450,200,180,90],"ink":"#FBDD00"}],
//                 "subtitle":[{"text":"字幕","rect":[460,990,160,92],"ink":"#FFFFFF"}]}
// Optional Fusion FontManager inventory: {"fonts":"Family:Regular,Bold|Other:Black"}.
// Mark one tightly bounded, fully revealed, uniform-colour run per rectangle (top-left
// coordinates). Use CJK and digits, without spaces. Strongly textured backgrounds,
// touching glyphs or antialiasing can distort a ranking. Verify the actual Text+ render.
import CoreText
import Foundation
import ImageIO

func check(_ condition: Bool, _ message: String) throws {
    if !condition { throw NSError(domain: "font-match", code: 1, userInfo: [NSLocalizedDescriptionKey: message]) }
}

struct Run: Codable {
    let text: String
    let rect: [Int]
    let ink: String
}

struct Position: Encodable {
    let frame, stream: Int

    func decode(_ url: URL) throws -> CGImageSource? {
        try check(["mp4", "mov"].contains(url.pathExtension.lowercased()),
                  "Use a local MP4/MOV or supply a decoded PNG")
        let p = Process(), pipe = Pipe()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/env")
        p.arguments = [
            "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "file",
            "-f", "mov", "-i", url.path, "-map", "0:\(stream)",
            "-vf", "select=eq(n\\,\(frame))", "-frames:v", "1", "-pix_fmt", "rgb24",
            "-c:v", "png", "-f", "image2pipe", "pipe:1"
        ]
        p.standardOutput = pipe
        try p.run()
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()
        try check(p.terminationStatus == 0 && !data.isEmpty, "Cannot decode requested frame/stream")
        return CGImageSourceCreateWithData(data as CFData, nil)
    }
}

struct Frame {
    let image: CGImage
    let pixels: [UInt8]

    init(_ url: URL, _ position: Position?) throws {
        let input: CGImageSource?
        if let position { input = try position.decode(url) }
        else { input = CGImageSourceCreateWithURL(url as CFURL, nil) }
        // The ink samples are decoded RGB byte values. A tagged BT.709 PNG and
        // an untagged copy of those same bytes must yield the same masks.
        guard let source = input,
              let decoded = CGImageSourceCreateImageAtIndex(source, 0, nil),
              let image = decoded.copy(colorSpace: CGColorSpaceCreateDeviceRGB()),
              image.width <= 8192, image.height <= 8192,
              let c = bitmap(image.width, image.height) else { throw CocoaError(.fileReadCorruptFile) }
        self.image = image
        c.draw(image, in: CGRect(x: 0, y: 0, width: image.width, height: image.height))
        pixels = Array(UnsafeBufferPointer(start: c.data!.assumingMemoryBound(to: UInt8.self),
                                          count: c.bytesPerRow * image.height))
    }
}

func bitmap(_ w: Int, _ h: Int) -> CGContext? {
    CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
              space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
}

// Compare strokes in tight per-glyph boxes; retain original dimensions and weight
// separately, so changing letter spacing cannot masquerade as a different font.
struct Mask {
    let width, height: Int
    let samples: [Double]
    let density: Double

    init?(_ pixels: [UInt8], _ stride: Int) {
        var x0 = stride, y0 = pixels.count / stride, x1 = 0, y1 = 0
        for (i, p) in pixels.enumerated() where p >= 128 {
            x0 = min(x0, i % stride); x1 = max(x1, i % stride)
            y0 = min(y0, i / stride); y1 = max(y1, i / stride)
        }
        guard x1 > x0, y1 > y0 else { return nil }
        width = x1 - x0 + 1
        height = y1 - y0 + 1
        var values = [Double]()
        let side = 48
        for y in 0..<side {
            let row = (y0 + (2 * y + 1) * height / (2 * side)) * stride
            for x in 0..<side {
                values.append(Double(pixels[row + x0 + (2 * x + 1) * width / (2 * side)]) / 255)
            }
        }
        samples = values
        density = values.reduce(0, +) / Double(values.count)
    }

    func dice(_ other: Mask) -> Double {
        var overlap = 0.0
        for i in samples.indices { overlap += min(samples[i], other.samples[i]) }
        return 2 * overlap / (Double(samples.count) * (density + other.density))
    }
}

// Samples outside the visible fill. Compare upper/lower and left/right
// falloff on flat backgrounds. These are decoded green-channel levels, not a unique
// inversion of the editor's blur radius, stroke width or alpha.
struct Edges: Encodable {
    let bounds: [Int]
    let top, bottom, left, right: [Double?]

    init(_ frame: Frame, _ rect: [Int], _ alpha: [UInt8]) throws {
        let w = rect[2], h = rect[3]
        var up = [Int:Int](), down = up, before = up, after = up
        for (i, v) in alpha.enumerated() where v >= 128 {
            let x = rect[0] + i % w, y = rect[1] + i / w
            up[x] = min(up[x] ?? y, y)
            down[x] = max(down[x] ?? y, y)
            before[y] = min(before[y] ?? x, x)
            after[y] = max(after[y] ?? x, x)
        }
        try check(w > 0 && h > 0 && !before.isEmpty, "No visible ink")
        bounds = [up.keys.min()!, before.keys.min()!, up.keys.max()!, before.keys.max()!]
        func trace(_ edges: [Int:Int], vertical: Bool, sign: Int) -> [Double?] {
            (1...16).map { d in
                let values = edges.compactMap { (a, b) -> Double? in
                    let x = vertical ? a : b + sign * d
                    let y = vertical ? b + sign * d : a
                    guard (0..<frame.image.width).contains(x), (0..<frame.image.height).contains(y)
                        else { return nil }
                    let i = 4 * (y * frame.image.width + x)
                    return Double(frame.pixels[i + 1])
                }
                return values.isEmpty ? nil : median(values)
            }
        }
        top = trace(up, vertical: true, sign: -1)
        bottom = trace(down, vertical: true, sign: 1)
        left = trace(before, vertical: false, sign: -1)
        right = trace(after, vertical: false, sign: 1)
    }
}

struct Sample {
    let text: String
    let box: CGRect
    let rgb: [Int]
    let edges: Edges
    let masks: [Mask]
    let pitch: Double

    init(_ run: Run, _ frame: Frame) throws {
        let r = run.rect
        try check(r.count == 4 && r.allSatisfy { (0...8192).contains($0) }
                  && r[0] + r[2] <= frame.image.width && r[1] + r[3] <= frame.image.height,
                  "Invalid rectangle")
        text = run.text
        let chars = Array(text.utf16)
        try check(!chars.isEmpty && chars.count <= 64 &&
                  chars.allSatisfy { (48...57).contains($0) || (0x3400...0x9fff).contains($0) },
                  "Use a continuous run of CJK or digits")
        guard run.ink.first == "#", run.ink.count == 7,
              let hex = Int(run.ink.dropFirst(), radix: 16), hex >= 0 else { throw CocoaError(.fileReadCorruptFile) }
        let color = [hex >> 16, (hex >> 8) & 255, hex & 255]
        rgb = color
        let w = r[2], h = r[3]
        box = CGRect(x: r[0], y: r[1], width: w, height: h)
        var levels = [UInt8]()
        var projection = [Int](repeating: 0, count: w)
        for y in r[1]..<(r[1] + h) {
            for x in 0..<w {
                let p = 4 * (y * frame.image.width + r[0] + x)
                var distance = 0
                for channel in 0..<3 {
                    distance = max(distance, abs(color[channel] - Int(frame.pixels[p + channel])))
                }
                // Chroma subsampling bleeds yellow edges further than white ones.
                let tolerance = color[2] < 100 ? 220 : 66
                let value = UInt8(max(0, 255 - 255 * distance / tolerance))
                levels.append(value)
                if value >= 128 { projection[x] += 1 }
            }
        }
        edges = try Edges(frame, r, levels)
        let widths = chars.map { $0 < 128 ? 0.58 : 1.0 }
        let step = Double(w) / widths.reduce(0, +)
        try check(h >= 12 && step >= 12 && step <= 512, "Insufficient letter resolution")
        var left = 0, location = 0.0, parts = [Mask](), centers = [Double]()
        // Use the nearest gap around each estimated boundary, never split a CJK
        // radical simply because there is an empty column in the middle.
        for i in chars.indices {
            location += step * widths[i]
            let expected = Int(location.rounded()), delta = Int(0.17 * step)
            var right = w
            if i < chars.count - 1 {
                let range = max(left + 1, expected - delta)...min(w - 1, expected + delta)
                func cost(_ x: Int) -> Int { projection[x] * w + abs(x - expected) }
                right = range.min { cost($0) < cost($1) }!
            }
            var data = [UInt8]()
            for y in 0..<h { data += levels[(y * w + left)..<(y * w + right)] }
            guard let m = Mask(data, right - left) else { throw CocoaError(.fileReadCorruptFile) }
            parts.append(m)
            let cols = (left..<right).filter { projection[$0] > 0 }
            centers.append(Double(cols.first! + cols.last!) * 0.5)
            left = right
        }
        let gaps = chars.indices.dropFirst().filter { chars[$0] >= 128 && chars[$0 - 1] >= 128 }
        pitch = gaps.isEmpty ? step : median(gaps.map { centers[$0] - centers[$0 - 1] })
        masks = parts
    }
}

func median(_ values: [Double]) -> Double {
    let a = values.sorted()
    return (a[(a.count - 1) / 2] + a[a.count / 2]) / 2
}

func glyphs(_ font: CTFont, _ text: String) -> [CGGlyph]? {
    let chars = Array(text.utf16)
    var result = [CGGlyph](repeating: 0, count: chars.count)
    guard CTFontGetGlyphsForCharacters(font, chars, &result, chars.count) else { return nil }
    return result
}

struct Candidate: Encodable {
    let postscript, family, face: String
    let meanDice, medianEM, inkDensity, widthErrorPixels: Double
    let perGlyphDice: [Double]
    let listedByResolve: Bool?

    init?(_ name: String, _ rows: [Sample], _ available: Set<String>?) {
        let em = 72.0
        let font = CTFontCreateWithName(name as CFString, em, nil)
        guard CTFontCopyPostScriptName(font) as String == name,
              let glyphs = glyphs(font, rows.map(\.text).joined()),
              let c = CGContext(data: nil, width: 128, height: 128, bitsPerComponent: 8,
                                bytesPerRow: 128, space: CGColorSpaceCreateDeviceGray(),
                                bitmapInfo: CGImageAlphaInfo.none.rawValue) else { return nil }
        var masks = [Mask]()
        for glyph in glyphs {
            c.clear(CGRect(x: 0, y: 0, width: 128, height: 128))
            c.setFillColor(gray: 1, alpha: 1)
            CTFontDrawGlyphs(font, [glyph], [CGPoint(x: 24, y: 36)], 1, c)
            let data = UnsafeBufferPointer(start: c.data!.assumingMemoryBound(to: UInt8.self), count: 128 * 128)
            guard let mask = Mask(Array(data), 128) else { return nil }
            masks.append(mask)
        }
        let pairs = zip(rows.flatMap(\.masks), masks)
        let count = Double(masks.count)
        let scale = median(pairs.map { Double($0.height) / Double($1.height) })
        medianEM = em * scale
        widthErrorPixels = pairs.map { abs(Double($1.width) * scale - Double($0.width)) }.reduce(0, +) / count
        inkDensity = masks.map(\.density).reduce(0, +) / count
        perGlyphDice = pairs.map { $0.dice($1) }
        meanDice = perGlyphDice.reduce(0, +) / count
        postscript = name
        family = CTFontCopyFamilyName(font) as String
        face = (CTFontCopyName(font, kCTFontStyleNameKey) as String?) ?? ""
        listedByResolve = available?.contains(family + ":" + face)
    }
}

func render(_ sample: Sample, _ match: Candidate, _ context: CGContext, _ x: Double, _ y: Double) {
    let font = CTFontCreateWithName(match.postscript as CFString, match.medianEM, nil)
    guard let g = glyphs(font, sample.text) else { return }
    var widths = [CGSize](repeating: .zero, count: g.count)
    CTFontGetAdvancesForGlyphs(font, .horizontal, g, &widths, g.count)
    var positions = [CGPoint](), pen = 0.0
    var bounds = CGRect.null
    for i in g.indices {
        let b = CTFontGetBoundingRectsForGlyphs(font, .horizontal, [g[i]], nil, 1)
        positions.append(CGPoint(x: pen, y: 0))
        bounds = bounds.union(b.offsetBy(dx: pen, dy: 0))
        pen += widths[i].width + sample.pitch - match.medianEM
    }
    let points = positions.map { CGPoint(x: $0.x + x - bounds.midX, y: y - bounds.midY) }
    let ink = sample.rgb.map { Double($0) / 255 }
    context.textMatrix = .identity
    context.setFillColor(red: ink[0], green: ink[1], blue: ink[2], alpha: 1)
    CTFontDrawGlyphs(font, g, points, g.count, context)
}

// Original pixels on top; actual unoutlined CoreText renders below. No media
// from this comparison sheet is used to composite a new video.
func makeSheet(_ frame: Frame, _ rows: [Sample], _ matches: [Candidate], _ url: URL) throws {
    let left = rows.map { $0.box.minX }.min()!, right = rows.map { $0.box.maxX }.max()!
    let top = rows.map { $0.box.minY }.min()!, bottom = rows.map { $0.box.maxY }.max()!
    let area = CGRect(x: left, y: top, width: right - left, height: bottom - top)
    let w = max(460, area.width + 50), h = area.height + 50, full = h * Double(matches.count + 1)
    guard w <= 4096, full <= 4096, let c = bitmap(Int(w * 2), Int(full * 2)),
          let crop = frame.image.cropping(to: area) else { throw CocoaError(.fileReadCorruptFile) }
    c.scaleBy(x: 2, y: 2)
    c.setFillColor(gray: 0.30, alpha: 1)
    c.fill(CGRect(x: 0, y: 0, width: w, height: full))
    c.interpolationQuality = .none
    c.draw(crop, in: CGRect(x: (w - area.width) / 2, y: full - h + 9, width: area.width, height: area.height))
    for i in 0...matches.count {
        let base = full - h * Double(i + 1)
        var label = "Reference / 2x"
        if i > 0 {
            let f = matches[i - 1]
            label = f.family + " / " + f.face + String(format: "   %.1f px em   Dice %.3f", f.medianEM, f.meanDice)
            for r in rows { render(r, f, c, w / 2 + r.box.midX - area.midX, base + 9 + bottom - r.box.midY) }
        }
        c.setFillColor(gray: 0.13, alpha: 1)
        c.fill(CGRect(x: 0, y: base + h - 30, width: w, height: 30))
        let attributes: [NSAttributedString.Key: Any] = [
            .init(kCTFontAttributeName as String): CTFontCreateWithName("Menlo" as CFString, 14, nil),
            .init(kCTForegroundColorAttributeName as String): CGColor(gray: 1, alpha: 1)]
        c.textMatrix = .identity
        c.textPosition = CGPoint(x: 15, y: base + h - 21)
        CTLineDraw(CTLineCreateWithAttributedString(NSAttributedString(string: label, attributes: attributes)), c)
    }
    guard let out = CGImageDestinationCreateWithURL(url as CFURL, "public.png" as CFString, 1, nil),
          let image = c.makeImage() else { throw CocoaError(.fileWriteUnknown) }
    CGImageDestinationAddImage(out, image, nil)
    try check(CGImageDestinationFinalize(out), "PNG write failed")
}

struct Report: Encodable {
    let position: Position?
    let runs: [Run]
    let edges: [Edges]
    let runPitch, pixelHeights, pixelWidths: [Double]
    let referenceDensity: Double
    let sheetOrder: [String]
    let ranked: [Candidate]
}

struct FusionReceipt: Decodable { let fonts: String }

struct RenderComparison: Encodable {
    let position: Position
    let runs: [Run]
    let edges: [Edges]
    let pitch: [Double]
    let heights, widths: [Int]
    let meanDice, density, meanAbsWidthError, meanAbsHeightError: Double
    let perGlyphDice: [Double]

    init(_ original: [Sample], _ comparison: (Position, Frame, [String: [Run]]), _ role: String) throws {
        position = comparison.0
        runs = comparison.2[role] ?? []
        let actual = try runs.map { try Sample($0, comparison.1) }
        try check(original.map(\.text) == actual.map(\.text), "Mismatched text or line break")
        edges = actual.map(\.edges)
        pitch = actual.map(\.pitch)
        let glyphs = actual.flatMap(\.masks)
        let pairs = zip(original.flatMap(\.masks), glyphs)
        let count = Double(glyphs.count)
        heights = glyphs.map(\.height)
        widths = glyphs.map(\.width)
        perGlyphDice = pairs.map { $0.dice($1) }
        meanDice = perGlyphDice.reduce(0, +) / count
        density = glyphs.map(\.density).reduce(0, +) / count
        meanAbsWidthError = Double(pairs.map { abs($0.width - $1.width) }.reduce(0, +)) / count
        meanAbsHeightError = Double(pairs.map { abs($0.height - $1.height) }.reduce(0, +)) / count
    }
}

func run() throws {
    var args = Array(CommandLine.arguments.dropFirst())
    var comparison: (Position, Frame, [String: [Run]])?
    if let i = args.firstIndex(of: "--compare") {
        guard args.count == i + 5, let n = Int(args[i+1]), n >= 0,
              let stream = Int(args[i+2]), stream >= 0 else { throw CocoaError(.fileReadCorruptFile) }
        let pos = Position(frame: n, stream: stream)
        let other = try Frame(URL(fileURLWithPath: args[i+3]), pos)
        let data = try Data(contentsOf: URL(fileURLWithPath: args[i+4]))
        comparison = (pos, other, try JSONDecoder().decode([String: [Run]].self, from: data))
        args.removeSubrange(i...)
    }
    var position: Position?
    if args.first == "--frame" {
        guard args.count >= 7, args[2] == "--stream", let n = Int(args[1]), n >= 0,
              let stream = Int(args[3]), stream >= 0 else {
            throw NSError(domain: "font-match", code: 1, userInfo: [
                NSLocalizedDescriptionKey: "Expected --frame N --stream I CLIP regions.json NEW_DIR [font-receipt.json]"])
        }
        position = Position(frame: n, stream: stream)
        args.removeFirst(4)
    }
    try check((3...4).contains(args.count), "Expected frame.png regions.json NEW_DIR [font-receipt.json]")
    let input = args.map { URL(fileURLWithPath: $0) }
    let frame = try Frame(input[0], position)
    let regions = try JSONDecoder().decode([String: [Run]].self, from: Data(contentsOf: input[1]))
    try check(!regions.isEmpty && Set(regions.keys).isSubset(of: ["title", "subtitle"]), "Unknown text role")
    var available: Set<String>?
    if input.count == 4 {
        let list = try JSONDecoder().decode(FusionReceipt.self, from: Data(contentsOf: input[3])).fonts
        available = Set(list.split(separator: "|").flatMap { entry -> [String] in
            let p = entry.split(separator: ":", maxSplits: 1)
            return p.count == 2 ? p[1].split(separator: ",").map { String(p[0]) + ":" + $0 } : []
        })
    }
    let names = (CTFontManagerCopyAvailablePostScriptNames() as! [String]).sorted()
    try FileManager.default.createDirectory(at: input[2], withIntermediateDirectories: false)
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
    func save<T: Encodable>(_ value: T, _ stem: String) throws {
        try encoder.encode(value).write(to: input[2].appendingPathComponent(stem + ".json"), options: .withoutOverwriting)
    }
    try save(names, "installed")
    for (role, lines) in regions {
        try check(!lines.isEmpty && lines.count <= 4, "Expected 1 to 4 runs")
        let rows = try lines.map { try Sample($0, frame) }
        if let comparison {
            try save(RenderComparison(rows, comparison, role), role + "-comparison")
        }
        let ranked = names.compactMap { Candidate($0, rows, available) }.sorted {
            if $0.meanDice == $1.meanDice { return $0.family.hasSuffix(" SC") && !$1.family.hasSuffix(" SC") }
            return $0.meanDice > $1.meanDice
        }
        let eligible = ranked.filter { $0.listedByResolve != false }
        try check(!eligible.isEmpty, "No installed font covered the entire run with the required glyphs")
        // Suppress duplicate regional variants in the contact sheet only.
        // Show different weights when a family dominates the top matches.
        var seen = Set<String>()
        let shown = eligible.filter { f in
            let family = f.family.replacingOccurrences(of: "(SC|MO|TC|HK)$", with: "", options: .regularExpression)
            return seen.insert(family + ":" + f.face).inserted
        }.prefix(4)
        let masks = rows.flatMap(\.masks)
        let report = Report(position: position, runs: lines, edges: rows.map(\.edges),
                            runPitch: rows.map(\.pitch),
                            pixelHeights: masks.map { Double($0.height) },
                            pixelWidths: masks.map { Double($0.width) },
                            referenceDensity: masks.map(\.density).reduce(0, +) / Double(masks.count),
                            sheetOrder: shown.map(\.postscript), ranked: ranked)
        try save(report, role)
        try makeSheet(frame, rows, Array(shown), input[2].appendingPathComponent(role + ".png"))
        print(role, "candidates", eligible.count, "sheet", report.sheetOrder)
    }
}

do { try run() } catch {
    FileHandle.standardError.write(Data((error.localizedDescription + "\n").utf8))
    exit(1)
}
