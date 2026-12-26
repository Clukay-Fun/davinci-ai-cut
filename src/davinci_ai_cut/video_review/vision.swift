// 在本机识别显示方向已纠正的抽样帧。原点从 Vision 左下转为左上。
import Foundation
import Vision

func box(_ b: CGRect) -> [Double] { [b.minX, 1 - b.maxY, b.maxX, 1 - b.minY] }

for path in CommandLine.arguments.dropFirst() {
    try autoreleasepool {
        let handler = VNImageRequestHandler(url: URL(fileURLWithPath: path), options: [:])
        let text = VNRecognizeTextRequest()
        text.recognitionLevel = .accurate
        text.recognitionLanguages = ["zh-Hans", "en-US"]
        text.usesLanguageCorrection = false
        let face = VNDetectFaceRectanglesRequest()
        try handler.perform([text, face])
        let lines: [[String: Any]] = (text.results ?? []).compactMap { observation in
            guard let candidate = observation.topCandidates(1).first else { return nil }
            return ["text": candidate.string, "confidence": candidate.confidence,
                    "box": box(observation.boundingBox)]
        }
        let faces = (face.results ?? []).map { box($0.boundingBox) }
        let data = try JSONSerialization.data(withJSONObject: ["lines": lines, "faces": faces])
        print(String(decoding: data, as: UTF8.self))
    }
}
