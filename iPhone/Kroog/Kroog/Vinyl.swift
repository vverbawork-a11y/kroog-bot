import SwiftUI
import PhotosUI
import ImageIO

enum Media {
    static let backdrop = jpg("Backdrop")
    private static let cache = NSCache<NSNumber, UIImage>()
    static func jpg(_ name: String) -> UIImage? {
        guard let path = Bundle.main.path(forResource: name, ofType: "jpg", inDirectory: "Media") else { return nil }
        return UIImage(contentsOfFile: path)
    }
    static func vinyl(_ index: Int) -> UIImage? {
        let key = NSNumber(value: index)
        if let image = cache.object(forKey: key) { return image }
        guard let image = jpg("Vinyl-\(index)") else { return nil }
        cache.countLimit = 36
        cache.setObject(image, forKey: key)
        return image
    }

    static func thumbnail(_ original: Data) -> Data? {
        let options: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceThumbnailMaxPixelSize: 1024
        ]
        guard let source = CGImageSourceCreateWithData(original as CFData, nil),
              let frame = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary) else { return nil }
        return UIImage(cgImage: frame).jpegData(compressionQuality: 0.90)
    }
}

struct MaterialSample: View {
    let id: Int
    var body: some View {
        ZStack {
            Color.lilac
            if let image = Media.vinyl(id) {
                Image(uiImage: image).resizable().scaledToFill()
            }
            Circle().strokeBorder(Color.wine.opacity(0.11), lineWidth: 0.7)
        }.aspectRatio(1, contentMode: .fit).clipShape(Circle())
    }
}

struct Disc: View {
    let id: Int
    let face: Face
    let artwork: Data?
    var body: some View {
        GeometryReader { geo in
            let size = min(geo.size.width, geo.size.height)
            ZStack {
                MaterialSample(id: id)
                Canvas { context, bounds in
                    let width = bounds.width
                    let step = width * 0.005
                    for i in 0..<58 {
                        let r = width * 0.201 + CGFloat(i) * step
                        let oval = CGRect(x: width/2-r, y: width/2-r, width: r*2, height: r*2)
                        context.stroke(Path(ellipseIn: oval),
                                       with: .color(i % 3 == 0 ? .white.opacity(0.15) : .black.opacity(0.10)),
                                       lineWidth: width * 0.00175)
                    }
                }
                Circle().fill(Color.milk).frame(width: size * 0.339)
                if let image = artwork.flatMap({ UIImage(data: $0) }) {
                    Image(uiImage: image).resizable().scaledToFill()
                        .frame(width: size * 0.338, height: size * 0.338).clipShape(Circle())
                } else {
                    Image("Logo").resizable().scaledToFit().frame(width: size * 0.162).offset(y: -size * 0.077)
                    Text(face.rawValue).font(.system(size: size * 0.054, weight: .semibold, design: .rounded))
                        .foregroundStyle(Color.wine).offset(y: size * 0.079)
                }
                Circle().fill(Color.wine.opacity(0.9)).frame(width: size * 0.025)
            }.frame(width: size, height: size)
        }.aspectRatio(1, contentMode: .fit)
    }
}

// Keep the vinyl and label on a single spindle. Only the reflections stay still.
struct Turntable: View {
    let id: Int
    let face: Face
    let art: Data?
    let speed: Speed
    @Binding var playing: Bool
    @Environment(\.scenePhase) private var scenePhase
    @State private var epoch = Date()
    @State private var base = 0.0
    @State private var dragAngle: Double?
    @State private var running = false
    private var degreesPerSecond: Double { speed.rpm * 6 }
    private func angle(_ now: Date, rate: Double) -> Double {
        base + (running ? max(0,now.timeIntervalSince(epoch)) * rate : 0)
    }
    private func update(_ next: Bool, rate: Double? = nil) {
        let now = Date()
        base = angle(now, rate: rate ?? degreesPerSecond).truncatingRemainder(dividingBy: 360)
        epoch = now
        running = next
    }
    var body: some View {
        GeometryReader { geo in
            let center = geo.size.width / 2
            let disc = Disc(id: id, face: face, artwork: art)
            TimelineView(.animation(minimumInterval: 1.0 / 60, paused: !running)) { time in
                disc.rotationEffect(.degrees(angle(time.date, rate: degreesPerSecond)))
                    .overlay {
                        Circle().fill(AngularGradient(colors: [.clear, .white.opacity(0.20), .clear, .clear, .white.opacity(0.18), .clear, .clear], center: .center))
                    }
            }
            .shadow(color: Color.wine.opacity(0.20), radius: 13, y: 12)
            .contentShape(Circle())
            .gesture(DragGesture(minimumDistance: 4, coordinateSpace: .local)
                .onChanged { value in
                    let x = value.location.x - center
                    let y = value.location.y - center
                    guard hypot(x,y) > center * 0.14 else { return }
                    let next = Double(atan2(y,x)) * 180 / Double.pi
                    if let previous = dragAngle { base += next - previous }
                    else { update(false) }
                    dragAngle = next
                }
                .onEnded { _ in
                    dragAngle = nil
                    update(playing && scenePhase == .active)
                })
            .onTapGesture { playing.toggle() }
            .onAppear { update(playing && scenePhase == .active) }
            .onChange(of: playing) { _, new in update(new && scenePhase == .active) }
            .onChange(of: speed) { old, _ in update(running, rate: old.rpm * 6) }
            .onChange(of: scenePhase) { _, phase in update(playing && phase == .active && dragAngle == nil) }
        }.aspectRatio(1, contentMode: .fit)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Пластинка, сторона \(face.rawValue)")
        .accessibilityAction { playing.toggle() }
    }
}

struct VinylScreen: View {
    @EnvironmentObject private var studio: Studio
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var playing = true
    @State private var item: PhotosPickerItem?
    @State private var allColors = false
    private var project: Record { studio.project }

    var body: some View {
        GeometryReader { frame in
            ScrollView {
                VStack(spacing: 14) {
                    HStack {
                        FaceSelect()
                        Spacer()
                        Button { playing.toggle() } label: {
                            Image(systemName: playing ? "pause.fill" : "play.fill")
                                .frame(width: 46, height: 46).background(.thinMaterial, in: Circle())
                        }.buttonStyle(.plain).accessibilityLabel(playing ? "Остановить" : "Вращать")
                        Spacer()
                        SpeedSelect()
                    }.padding(.horizontal, 20)
                    let size = min(frame.size.width - 48, max(230, frame.size.height * 0.51), 405)
                    Turntable(id: project.finishID, face: studio.face,
                              art: project[studio.face].art, speed: project.speed, playing: $playing)
                        .frame(width: size, height: size).padding(.vertical, 5)
                    HStack {
                        VStack(alignment: .leading, spacing: 3) {
                            Text(project.finish.name).font(.onest(24)).lineLimit(2).minimumScaleFactor(0.80)
                            Text("12″   ·   от \(roubles(project.finish.price))").font(.onest(15))
                        }
                        Spacer(minLength: 10)
                        Button { allColors = true } label: {
                            Image(systemName: "square.grid.2x2").frame(width: 44, height: 44)
                                .background(.white.opacity(0.80), in: Circle())
                        }.accessibilityLabel("Все 32 цвета")
                    }.padding(.horizontal, 22)
                    swatches
                    HStack(spacing: 10) {
                        PhotosPicker(selection: $item, matching: .images, photoLibrary: .shared()) {
                            Label(project[studio.face].art == nil ? "Фото на яблоко \(studio.face.rawValue)" : "Заменить фото \(studio.face.rawValue)",
                                  systemImage: "photo")
                                .font(.onest(16)).frame(maxWidth: .infinity, minHeight: 49)
                                .background(.white.opacity(0.83), in: Capsule())
                        }
                        .disabled(studio.importing)
                        if project[studio.face].art != nil {
                            Button {
                                var next = project
                                next[studio.face].art = nil
                                if !next.hasArtwork { next.printedLabel = false }
                                studio.project = next
                            } label: {
                                Image(systemName: "trash").frame(width: 48, height: 48)
                                    .background(.white.opacity(0.80), in: Circle())
                            }.accessibilityLabel("Убрать фото").disabled(studio.importing)
                        }
                    }.padding(.horizontal, 20)
                    Text(studio.importing ? "Обрабатываем файлы…" : "Макет сохраняется на этом iPhone")
                        .font(.onest(13)).foregroundStyle(Color.wine.opacity(0.72))
                }.padding(.vertical, 8)
            }.scrollIndicators(.hidden)
        }
        .onAppear { if reduceMotion { playing = false } }
        .onChange(of: reduceMotion) { _, reduce in if reduce { playing = false } }
        .onChange(of: item) { _, choice in
            guard let choice else { return }
            let side = studio.face
            studio.importing = true
            Task { @MainActor in
                defer { item = nil; studio.importing = false }
                guard let data = try? await choice.loadTransferable(type: Data.self),
                      let art = await Task.detached(priority: .userInitiated, operation: { Media.thumbnail(data) }).value else {
                    studio.warning = "Не удалось открыть фотографию. Попробуй выбрать другой снимок."
                    return
                }
                var next = studio.project
                next[side].art = art
                next.printedLabel = true
                studio.project = next
            }
        }
        .sheet(isPresented: $allColors) { ColorPickerSheet() }
        .sensoryFeedback(.selection, trigger: studio.project.finishID)
    }

    private var swatches: some View {
        ScrollViewReader { proxy in
            ScrollView(.horizontal) {
                HStack(spacing: 11) {
                    ForEach(Finish.all) { finish in
                        Button { studio.project.finishID = finish.id } label: {
                            MaterialSample(id: finish.id).frame(width: 42, height: 42).padding(4)
                                .overlay(Circle().stroke(finish.id == project.finishID ? Color.wine : .clear, lineWidth: 2))
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel(finish.name)
                        .accessibilityAddTraits(finish.id == project.finishID ? .isSelected : [])
                        .id(finish.id)
                    }
                }.padding(.horizontal, 20).padding(.vertical, 3)
            }.scrollIndicators(.hidden)
            .onAppear { proxy.scrollTo(project.finishID, anchor: .center) }
            .onChange(of: project.finishID) { _, id in
                withAnimation(reduceMotion ? nil : .easeOut(duration: 0.22)) { proxy.scrollTo(id, anchor: .center) }
            }
        }
    }
}

struct ColorPickerSheet: View {
    @EnvironmentObject private var studio: Studio
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        NavigationStack {
            ScrollView {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 95),spacing: 12)], spacing: 20) {
                    ForEach(Finish.all) { finish in
                        Button {
                            studio.project.finishID = finish.id
                            dismiss()
                        } label: {
                            VStack(spacing: 5) {
                                MaterialSample(id: finish.id).padding(4)
                                    .overlay(Circle().stroke(finish.id == studio.project.finishID ? Color.wine : .clear, lineWidth: 2))
                                Text(finish.name).font(.onest(14))
                                Text(roubles(finish.price)).font(.onest(13)).foregroundStyle(.secondary)
                            }.frame(maxHeight: .infinity, alignment: .top)
                        }.buttonStyle(.plain)
                    }
                }.padding(18)
            }
            .navigationTitle("Все цвета").navigationBarTitleDisplayMode(.inline)
            .toolbar { Button("Закрыть") { dismiss() } }
        }
    }
}
