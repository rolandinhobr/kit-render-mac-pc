import AVFoundation
// uso: junta saida.mov audio_fonte parte1 parte2 ...
let args = CommandLine.arguments
let saida = URL(fileURLWithPath: args[1]); let fonte = URL(fileURLWithPath: args[2])
let comp = AVMutableComposition()
let sem = DispatchSemaphore(value: 0)
Task {
  let tv = comp.addMutableTrack(withMediaType: .video, preferredTrackID: kCMPersistentTrackID_Invalid)!
  var t = CMTime.zero
  for p in args[3...] {
    let a = AVURLAsset(url: URL(fileURLWithPath: p))
    let v = try await a.loadTracks(withMediaType: .video)[0]
    let d = try await a.load(.duration)
    try tv.insertTimeRange(CMTimeRange(start: .zero, duration: d), of: v, at: t)
    t = t + d
  }
  let fa = AVURLAsset(url: fonte)
  if let au = try await fa.loadTracks(withMediaType: .audio).first {
    let ta = comp.addMutableTrack(withMediaType: .audio, preferredTrackID: kCMPersistentTrackID_Invalid)!
    let fd = try await fa.load(.duration)
    try ta.insertTimeRange(CMTimeRange(start: .zero, duration: min(fd, t)), of: au, at: .zero)
  }
  let ex = AVAssetExportSession(asset: comp, presetName: AVAssetExportPresetPassthrough)!
  try? FileManager.default.removeItem(at: saida)
  try await ex.export(to: saida, as: saida.pathExtension.lowercased() == "mov" ? .mov : .mp4)
  print("ok"); sem.signal()
}
sem.wait()
