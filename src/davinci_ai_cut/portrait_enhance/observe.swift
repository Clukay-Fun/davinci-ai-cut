import Foundation
import Vision

// No face templates or images are stored. Coordinates use Vision's lower-left origin.
let landmarks = VNDetectFaceLandmarksRequest()
let hands = VNDetectHumanHandPoseRequest()
hands.maximumHandCount = 4
for path in CommandLine.arguments.dropFirst() {
  try autoreleasepool {
    let handler = VNImageRequestHandler(url: URL(fileURLWithPath: path), options: [:])
    try handler.perform([landmarks, hands])
    let faces = (landmarks.results ?? []).map { f -> [Double] in
      let r = f.boundingBox
      let l = f.landmarks
      let valid = [l?.leftEye, l?.rightEye, l?.nose, l?.outerLips].allSatisfy {
        ($0?.pointCount ?? 0) > 2
      }
      return [r.minX, r.minY, r.maxX, r.maxY, Double(f.confidence),
              f.yaw?.doubleValue ?? 99, f.roll?.doubleValue ?? 99, valid ? 1 : 0]
    }
    let boxes = try (hands.results ?? []).compactMap { h -> [Double]? in
      let points = try h.recognizedPoints(.all).values.filter { $0.confidence >= 0.40 }
      guard points.count >= 4 else { return nil }
      let x = points.map { $0.location.x }, y = points.map { $0.location.y }
      return [x.min()!, y.min()!, x.max()!, y.max()!]
    }
    print(String(decoding: try JSONEncoder().encode([faces, boxes]), as: UTF8.self))
  }
}
