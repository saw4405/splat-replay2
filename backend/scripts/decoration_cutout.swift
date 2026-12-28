import Vision
import CoreImage
import Foundation
let a = CommandLine.arguments
let ctx = CIContext()
var i = 1
while i + 1 < a.count {
  let img = CIImage(contentsOf: URL(fileURLWithPath: a[i]))!
  let h = VNImageRequestHandler(ciImage: img)
  let r = VNGenerateForegroundInstanceMaskRequest()
  try h.perform([r])
  if let o = r.results?.first {
    let b = try o.generateScaledMaskForImage(forInstances: o.allInstances, from: h)
    try ctx.writePNGRepresentation(of: CIImage(cvPixelBuffer: b), to: URL(fileURLWithPath: a[i+1]), format: .L8, colorSpace: CGColorSpaceCreateDeviceGray())
    print(a[i], o.allInstances.count)
  } else { print(a[i], "none") }
  i += 2
}
