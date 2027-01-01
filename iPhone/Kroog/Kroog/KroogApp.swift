import SwiftUI
import SafariServices
import UIKit

extension Color {
    static let wine = Color(red: 74/255, green: 21/255, blue: 19/255)
    static let tangerine = Color(red: 252/255, green: 62/255, blue: 9/255)
    static let lilac = Color(red: 218/255, green: 211/255, blue: 1)
    static let milk = Color(red: 252/255, green: 250/255, blue: 245/255)
}

extension Font {
    static func onest(_ size: CGFloat) -> Font {
        .custom("Onest-Regular", size: size, relativeTo: .body)
    }
}

enum SectionID: String, CaseIterable, Identifiable {
    case record = "Винил", tracks = "Треки", estimate = "Расчёт"
    var id: String { rawValue }
    var symbol: String {
        switch self {
        case .record: return "opticaldisc"
        case .tracks: return "waveform"
        case .estimate: return "list.bullet.rectangle"
        }
    }
}

@MainActor
final class Studio: ObservableObject {
    @Published var project: Record { didSet { save() } }
    @Published var face = Face.a
    @Published var selected = SectionID.record
    @Published var warning: String?
    @Published var importing = false
    private let directory: URL
    private let file: URL

    init() {
        let dir = URL.applicationSupportDirectory.appending(path: "Kroog", directoryHint: .isDirectory)
        let path = dir.appending(path: "project-v1.json")
        directory = dir
        file = path
        if let value = try? Data(contentsOf: path),
           let draft = try? JSONDecoder().decode(Record.self, from: value) {
            project = draft
        } else {
            project = Record()
        }
        #if DEBUG
        if let i = ProcessInfo.processInfo.arguments.firstIndex(of: "-KroogPreview"),
           let section = ProcessInfo.processInfo.arguments.dropFirst(i + 1).first {
            selected = SectionID.allCases.first(where: { $0.rawValue == section }) ?? .record
        }
        #endif
    }

    private func save() {
        do {
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            var folder = directory
            var values = URLResourceValues()
            values.isExcludedFromBackup = true
            try folder.setResourceValues(values)
            try JSONEncoder().encode(project).write(to: file, options: [.atomic, .completeFileProtection])
        } catch {
            warning = "Не удалось сохранить макет на iPhone. Проверь свободное место."
        }
    }

    func reset() {
        guard !importing else { return }
        face = .a
        project = Record()
        selected = .record
    }
}

@main
struct KroogApp: App {
    var body: some Scene {
        WindowGroup { StudioRoot().preferredColorScheme(.light) }
    }
}

struct StudioRoot: View {
    @StateObject private var studio = Studio()
    @State private var asksShop = false
    @State private var showShop = false
    @State private var reset = false
    @State private var info = false

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                Button { info = true } label: {
                    Image("Logo").resizable().scaledToFit().frame(width: 88, height: 38)
                }.accessibilityLabel("О приложении Круг")
                Spacer()
                Button { asksShop = true } label: {
                    Label("Магазин", systemImage: "arrow.up.right")
                        .font(.onest(15)).padding(.horizontal, 14).padding(.vertical, 10)
                        .background(.white.opacity(0.8), in: Capsule())
                }
                Menu {
                    Button("О приложении", systemImage: "info.circle") { info = true }
                    Button("Сбросить макет", systemImage: "trash", role: .destructive) { reset = true }
                        .disabled(studio.importing)
                } label: {
                    Image(systemName: "ellipsis").font(.headline).frame(width: 40, height: 44)
                }.accessibilityLabel("Меню макета")
            }
            .buttonStyle(.plain).padding(.leading, 20).padding(.trailing, 10).padding(.vertical, 5)

            Group {
                switch studio.selected {
                case .record: VinylScreen()
                case .tracks: TracksScreen()
                case .estimate: EstimateScreen(openShop: { asksShop = true })
                }
            }.frame(maxWidth: .infinity, maxHeight: .infinity)
            HStack(spacing: 6) {
                ForEach(SectionID.allCases) { item in
                    Button {
                        studio.selected = item
                    } label: {
                        VStack(spacing: 4) {
                            Image(systemName: item.symbol).font(.system(size: 19, weight: .medium))
                            Text(item.rawValue).font(.onest(12))
                        }
                        .foregroundStyle(studio.selected == item ? Color.white : Color.wine)
                        .frame(maxWidth: .infinity, minHeight: 54)
                        .background(studio.selected == item ? Color.wine : Color.clear, in: Capsule())
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityAddTraits(studio.selected == item ? .isSelected : [])
                }
            }
            .padding(5)
            .background(.regularMaterial, in: Capsule())
            .overlay(Capsule().stroke(.white.opacity(0.65), lineWidth: 1))
            .padding(.horizontal, 18).padding(.vertical, 6)
        }
        .background {
            ZStack {
                Color.milk
                if let image = Media.backdrop {
                    GeometryReader { area in
                        Image(uiImage: image).resizable().scaledToFill()
                            .frame(width: area.size.width, height: area.size.height).clipped()
                    }
                }
            }.ignoresSafeArea()
        }
        .font(.onest(16)).foregroundStyle(Color.wine).tint(Color.wine)
        .environmentObject(studio)
        .sensoryFeedback(.selection, trigger: studio.selected)
        .confirmationDialog("Открыть действующий магазин?", isPresented: $asksShop, titleVisibility: .visible) {
            Button("Открыть kroogvinyl.ru") { showShop = true }
            Button("Остаться в макете", role: .cancel) {}
        } message: {
            Text("На сайте оформляются реальные заказы. Макет, фото и трек-лист остаются на iPhone. Для заказа выбери цвет и добавь оригиналы файлов в магазине.")
        }
        .fullScreenCover(isPresented: $showShop) {
            ShopBrowser().ignoresSafeArea()
        }
        .confirmationDialog("Удалить этот макет с iPhone?", isPresented: $reset, titleVisibility: .visible) {
            Button("Удалить макет", role: .destructive) { studio.reset() }
            Button("Отмена", role: .cancel) {}
        } message: {
            Text("Фото яблок, трек-лист и настройки будут сброшены. Оригиналы файлов и заказы в магазине сохранятся.")
        }
        .alert("Круг", isPresented: Binding(get: { studio.warning != nil }, set: { if !$0 { studio.warning = nil } })) {
            Button("Понятно", role: .cancel) {}
        } message: { Text(studio.warning ?? "") }
        .sheet(isPresented: $info) {
            VStack(spacing: 18) {
                Image("Mascot").resizable().scaledToFit().frame(height: 100)
                Text("Круг · пробная версия").font(.onest(23))
                Text("Один макет сохраняется на этом iPhone. Добавь фото, собери трек-лист по сторонам и оцени стоимость. В разделе «Расчёт» можно поделиться макетом.")
                Text("Для оформления заказа открой «Магазин». Цены и наличие уточняй на сайте.").font(.onest(15))
                Button("Готово") { info = false }.buttonStyle(WineButton())
            }
            .multilineTextAlignment(.center).padding(24)
            .presentationDetents([.fraction(0.68), .large])
        }
    }
}

// Apple handles the web session, uploads, login and redirects in a separate browser.
// No native-to-web bridge, cookies, injected scripts, app API keys or automatic checkout.
struct ShopBrowser: UIViewControllerRepresentable {
    @Environment(\.dismiss) private var dismiss
    func makeCoordinator() -> Coordinator { Coordinator(dismiss: dismiss) }
    func makeUIViewController(context: Context) -> SFSafariViewController {
        let vc = SFSafariViewController(url: URL(string: "https://kroogvinyl.ru/")!)
        vc.preferredControlTintColor = UIColor(Color.wine)
        vc.preferredBarTintColor = UIColor(Color.milk)
        vc.dismissButtonStyle = .done
        vc.delegate = context.coordinator
        return vc
    }
    func updateUIViewController(_ uiViewController: SFSafariViewController, context: Context) {}
    final class Coordinator: NSObject, SFSafariViewControllerDelegate {
        let dismiss: DismissAction
        init(dismiss: DismissAction) { self.dismiss = dismiss }
        func safariViewControllerDidFinish(_ controller: SFSafariViewController) { dismiss() }
    }
}

struct WineButton: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(.onest(17)).frame(maxWidth: .infinity, minHeight: 52)
            .foregroundStyle(.white).background(Color.wine, in: Capsule())
            .opacity(configuration.isPressed ? 0.72 : 1)
    }
}

extension View {
    func panel() -> some View {
        self.padding(18).background(.white.opacity(0.74), in: RoundedRectangle(cornerRadius: 24, style: .continuous))
    }
}

struct FaceSelect: View {
    @EnvironmentObject private var studio: Studio
    var body: some View {
        HStack(spacing: 4) {
            ForEach(Face.allCases) { face in
                Button { studio.face = face } label: {
                    Text(face.rawValue).font(.onest(16)).frame(width: 45, height: 40)
                        .background(studio.face == face ? Color.wine : Color.clear, in: Capsule())
                        .foregroundStyle(studio.face == face ? Color.white : Color.wine)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Сторона \(face.rawValue)")
                .accessibilityAddTraits(studio.face == face ? .isSelected : [])
            }
        }
        .padding(3).background(.white.opacity(0.75), in: Capsule())
        .sensoryFeedback(.selection, trigger: studio.face)
    }
}

struct SpeedSelect: View {
    @EnvironmentObject private var studio: Studio
    var body: some View {
        HStack(spacing: 3) {
            ForEach(Speed.allCases) { speed in
                Button {
                    if max(studio.project.a.used, studio.project.b.used) > speed.capacity {
                        studio.warning = "При \(speed.label) об/мин доступно \(speed.capacity / 60) мин на сторону. Сначала сократи трек-лист."
                    } else { studio.project.speed = speed }
                } label: {
                    Text(speed.label).font(.onest(16)).frame(width: 58, height: 40)
                        .background(studio.project.speed == speed ? Color.wine : Color.clear, in: Capsule())
                        .foregroundStyle(studio.project.speed == speed ? Color.white : Color.wine)
                }.buttonStyle(.plain)
                .accessibilityLabel("\(speed.label) оборотов в минуту")
                .accessibilityAddTraits(studio.project.speed == speed ? .isSelected : [])
            }
        }.padding(3).background(.white.opacity(0.75), in: Capsule())
    }
}
