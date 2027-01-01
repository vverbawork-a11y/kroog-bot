import SwiftUI
import UniformTypeIdentifiers
import AVFoundation

private enum ImportTrack {
    static func read(_ url: URL) async throws -> Track {
        let granted = url.startAccessingSecurityScopedResource()
        defer { if granted { url.stopAccessingSecurityScopedResource() } }
        let asset = AVURLAsset(url: url, options: [AVURLAssetPreferPreciseDurationAndTimingKey: true])
        let duration = try await asset.load(.duration)
        let seconds = duration.seconds
        guard seconds.isFinite, seconds > 0, seconds < 86400 else { throw CocoaError(.fileReadCorruptFile) }
        return Track(title: url.lastPathComponent, seconds: seconds)
    }
}

struct TracksScreen: View {
    @EnvironmentObject private var studio: Studio
    @State private var picking = false
    @State private var target = Face.a
    private var current: Face { studio.face }
    private var side: Side { studio.project[current] }
    private var remaining: Int { studio.project.speed.capacity - side.used }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                HStack {
                    Text("Трек-лист").font(.onest(27))
                    Spacer()
                    SpeedSelect()
                }
                VStack(alignment: .leading, spacing: 16) {
                    HStack {
                        FaceSelect()
                        Spacer()
                        Text(remaining < 0 ? "Лишние \(clock(-remaining))" : "Свободно \(clock(remaining))")
                            .font(.onest(16)).monospacedDigit()
                            .foregroundStyle(remaining < 0 ? Color.red : Color.wine)
                    }
                    ProgressView(value: min(1, Double(side.used) / Double(studio.project.speed.capacity)))
                        .tint(remaining < 0 ? Color.red : Color.tangerine)
                        .accessibilityLabel("Длительность стороны \(current.rawValue)")
                    HStack {
                        Text(clock(side.used)).monospacedDigit()
                        Spacer()
                        Text(clock(studio.project.speed.capacity)).monospacedDigit()
                    }.font(.onest(14))
                    if side.tracks.count > 1 {
                        Stepper("Пауза между треками · \(side.gap) с",
                            value: Binding(get: { side.gap }, set: { studio.project[current].gap = $0 }),
                            in: 0...10)
                        .font(.onest(14))
                    }
                }.panel()
                if side.tracks.isEmpty {
                    VStack(spacing: 10) {
                        Image("Mascot").resizable().scaledToFit().frame(height: 102)
                        Text("Добавь музыку на \(current.rawValue)").font(.onest(21))
                        Text("Выбери аудио в «Файлах». Учтём длину треков и паузы между ними.")
                            .font(.onest(15)).foregroundStyle(Color.wine.opacity(0.74))
                    }.multilineTextAlignment(.center).frame(maxWidth: .infinity).padding(.vertical, 12)
                } else {
                    VStack(spacing: 8) {
                        ForEach(Array(side.tracks.enumerated()), id: \.element.id) { index, track in
                            row(index, track: track)
                        }
                    }
                }
                Button {
                    target = current
                    picking = true
                } label: {
                    Label(studio.importing ? "Читаем файлы…" : "Добавить треки на \(current.rawValue)", systemImage: "plus")
                }.buttonStyle(WineButton()).disabled(studio.importing)
                Text("В макете останутся только имена файлов и длительность. Аудио не копируется на сервер.")
                    .font(.onest(14)).foregroundStyle(Color.wine.opacity(0.72))
            }.padding(.horizontal, 20).padding(.vertical, 14)
        }.scrollIndicators(.hidden)
        .fileImporter(isPresented: $picking, allowedContentTypes: [.audio], allowsMultipleSelection: true) { result in
            switch result {
            case .success(let urls):
                if !urls.isEmpty { add(urls, to: target) }
            case .failure(let error):
                if (error as NSError).code != NSUserCancelledError {
                    studio.warning = "Не получилось открыть «Файлы»."
                }
            }
        }
    }

    private func row(_ index: Int, track: Track) -> some View {
        HStack(spacing: 10) {
            Text("\(index + 1)").font(.onest(13)).frame(width: 24)
            Text(track.title).font(.onest(15)).lineLimit(2).truncationMode(.middle)
            Spacer(minLength: 0)
            Text(clock(Int(ceil(track.seconds)))).font(.onest(14)).monospacedDigit()
            Menu {
                Button("Выше", systemImage: "arrow.up") {
                    reorder(track, by: -1)
                }.disabled(index == 0)
                Button("Ниже", systemImage: "arrow.down") {
                    reorder(track, by: 1)
                }.disabled(index + 1 == side.tracks.count)
                Button("На сторону \(current.opposite.rawValue)", systemImage: "arrow.left.arrow.right") {
                    studio.project.move(track, from: current)
                }
                Button("Удалить", systemImage: "trash", role: .destructive) {
                    studio.project[current].tracks.removeAll { $0.id == track.id }
                }
            } label: {
                Image(systemName: "ellipsis").frame(width: 42, height: 46)
            }.accessibilityLabel("Действия с треком \(track.title)")
        }
        .padding(.leading, 10).padding(.trailing, 3).padding(.vertical, 3)
        .background(.white.opacity(0.84), in: RoundedRectangle(cornerRadius: 17))
    }

    private func reorder(_ track: Track, by change: Int) {
        guard let source = side.tracks.firstIndex(where: { $0.id == track.id }),
              side.tracks.indices.contains(source + change) else { return }
        studio.project[current].tracks.swapAt(source, source + change)
    }

    private func add(_ files: [URL], to destination: Face) {
        studio.importing = true
        Task { @MainActor in
            defer { studio.importing = false }
            var tracks: [Track] = []
            for file in files {
                if let track = try? await ImportTrack.read(file) { tracks.append(track) }
            }
            studio.project[destination].tracks.append(contentsOf: tracks)
            let missed = files.count - tracks.count
            if missed > 0 {
                studio.warning = "Не удалось определить длительность у \(missed) из \(files.count) файлов. Проверь доступ к ним и формат."
            } else if studio.project[destination].used > studio.project.speed.capacity {
                studio.warning = "На стороне \(destination.rawValue) слишком много музыки. Можно перенести часть треков на другую сторону через меню «…»."
            }
        }
    }
}
