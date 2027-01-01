import SwiftUI

struct EstimateScreen: View {
    @EnvironmentObject private var studio: Studio
    let openShop: () -> Void
    @State private var sharing: Poster?
    private var record: Record { studio.project }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Text("Расчёт тиража").font(.onest(27))
                VStack(alignment: .leading, spacing: 14) {
                    HStack(spacing: 14) {
                        Disc(id: record.finishID, face: .a, artwork: record.a.art).frame(width: 78, height: 78)
                        VStack(alignment: .leading, spacing: 5) {
                            Text(record.finish.name).font(.onest(19))
                            Text("12″ · \(record.speed.label) об/мин").font(.onest(15))
                            Text("A   \(clock(record.a.used))     B   \(clock(record.b.used))")
                                .font(.onest(14)).monospacedDigit()
                        }
                    }
                    if !record.canFit {
                        Button("Сократи трек-лист, чтобы он поместился") { studio.selected = .tracks }
                            .foregroundStyle(.red).font(.onest(15))
                    }
                    Divider()
                    Stepper("Тираж · \(record.copies) шт.", value: $studio.project.copies, in: 1...100)
                    Toggle("Печать конверта", isOn: $studio.project.sleeve)
                    Toggle("Печать яблок", isOn: $studio.project.printedLabel).disabled(record.hasArtwork)
                    if record.hasArtwork {
                        Text("Печать включена, пока на яблоке есть фото.").font(.onest(13))
                    }
                    Toggle("Вне очереди · +25%", isOn: $studio.project.rush)
                    Divider()
                    HStack {
                        Text("\(roubles(record.pricePerCopy)) × \(record.copies)").font(.onest(15))
                        Spacer()
                        if record.discount > 0 { Text("−\(record.discount)%").font(.onest(15)) }
                    }
                    Text("≈ \(roubles(record.total))").font(.onest(32))
                    Text("Без доставки. Скидка от 10 шт. — 5%, от 25 шт. — 10%. Точные цены и наличие смотри в магазине.")
                        .font(.onest(14)).foregroundStyle(Color.wine.opacity(0.73))
                }.panel()
                Button { share() } label: {
                    Label("Поделиться макетом", systemImage: "square.and.arrow.up")
                }.buttonStyle(WineButton())
                Text("Включает изображения яблок и названия треков с обеих сторон.").font(.onest(14))
                Button(action: openShop) {
                    Label("Перейти в магазин", systemImage: "arrow.up.right")
                        .frame(maxWidth: .infinity, minHeight: 50)
                        .background(.white.opacity(0.84), in: Capsule())
                }.buttonStyle(.plain)
            }.padding(.horizontal, 20).padding(.vertical, 14)
        }.scrollIndicators(.hidden)
        .sheet(item: $sharing) { poster in
            ShareView(image: poster.image, summary: poster.summary)
        }
    }

    @MainActor private func share() {
        let renderer = ImageRenderer(content: PosterArt(project: record).environment(\.colorScheme, .light))
        renderer.scale = 3
        renderer.isOpaque = true
        guard let image = renderer.uiImage else {
            studio.warning = "Не удалось собрать изображение. Попробуй ещё раз."
            return
        }
        sharing = Poster(image: image, summary: record.summary)
    }
}

struct Poster: Identifiable {
    let id = UUID()
    let image: UIImage
    let summary: String
}

struct PosterArt: View {
    let project: Record
    var body: some View {
        VStack(spacing: 18) {
            Image("Logo").resizable().scaledToFit().frame(width: 112)
            HStack(spacing: -38) {
                Disc(id: project.finishID, face: .a, artwork: project.a.art)
                    .frame(width: 184, height: 184)
                    .shadow(color: .wine.opacity(0.20), radius: 10, y: 10).zIndex(1)
                Disc(id: project.finishID, face: .b, artwork: project.b.art)
                    .frame(width: 184, height: 184)
                    .shadow(color: .wine.opacity(0.18), radius: 10, y: 10)
            }.padding(.vertical, 12)
            Text(project.finish.name).font(.onest(26)).lineLimit(1).minimumScaleFactor(0.70)
            Text("12″   ·   \(project.speed.label) об/мин   ·   \(project.copies) шт.").font(.onest(16))
            Text("A   \(clock(project.a.used))         B   \(clock(project.b.used))")
                .font(.onest(15)).monospacedDigit()
            Text("kroogvinyl.ru").font(.onest(13)).padding(.top, 6)
        }
        .frame(width: 360, height: 480)
        .background(LinearGradient(colors: [.milk, .lilac, .milk], startPoint: .topLeading, endPoint: .bottomTrailing))
        .foregroundStyle(Color.wine)
    }
}

struct ShareView: UIViewControllerRepresentable {
    let image: UIImage
    let summary: String
    func makeUIViewController(context: Context) -> UIActivityViewController {
        UIActivityViewController(activityItems: [image, summary], applicationActivities: nil)
    }
    func updateUIViewController(_ uiViewController: UIActivityViewController, context: Context) {}
}
