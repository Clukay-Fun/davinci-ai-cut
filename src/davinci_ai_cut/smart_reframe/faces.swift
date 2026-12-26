import Foundation
import Vision

// Files are an ordered batch of display-oriented frames in a private temp dir.
for path in CommandLine.arguments.dropFirst() {
  try autoreleasepool {
    let handler = VNImageRequestHandler(url: URL(fileURLWithPath: path), options: [:])
    let request = VNDetectFaceRectanglesRequest()
    try handler.perform([request])
    let faces = (request.results ?? []).map { f -> [Double] in
      let r = f.boundingBox
      return [r.minX, r.minY, r.maxX, r.maxY, Double(f.confidence)]
    }
    print(String(decoding: try JSONEncoder().encode(faces), as: UTF8.self))
  }
}
