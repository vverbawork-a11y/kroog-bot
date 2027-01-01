import Foundation

struct Finish: Codable, Identifiable, Equatable {
    let id: Int
    let name: String
    let price: Int

    static let all: [Finish] = {
        let fallback = [Finish(id: 14, name: "Красный марбл", price: 6400)]
        guard let url = Bundle.main.url(forResource: "Palette", withExtension: "json", subdirectory: "Media"),
              let data = try? Data(contentsOf: url),
              let values = try? JSONDecoder().decode([Finish].self, from: data),
              !values.isEmpty else { return fallback }
        return values
    }()
}

enum Speed: Int, Codable, CaseIterable, Identifiable {
    case album = 33, single = 45
    var id: Int { rawValue }
    var label: String { self == .album ? "33⅓" : "45" }
    var capacity: Int { self == .album ? 960 : 660 }
    var rpm: Double { self == .album ? 100.0 / 3 : 45 }
}

enum Face: String, Codable, Identifiable, CaseIterable {
    case a = "A", b = "B"
    var id: String { rawValue }
    var opposite: Face { self == .a ? .b : .a }
}

struct Track: Codable, Identifiable, Equatable {
    var id = UUID()
    var title: String
    var seconds: Double
}

struct Side: Codable, Equatable {
    var art: Data?
    var tracks: [Track] = []
    var gap = 2
    var used: Int {
        let total = tracks.reduce(0.0) { $0 + $1.seconds }
        return max(0, Int(ceil(total + Double(gap * max(0, tracks.count - 1)) - 0.0000001)))
    }
}

struct Record: Codable, Equatable {
    var finishID = 14
    var speed = Speed.album
    var a = Side()
    var b = Side()
    var copies = 1
    var printedLabel = false
    var sleeve = false
    var rush = false
    subscript(face: Face) -> Side {
        get { face == .a ? a : b }
        set { if face == .a { a = newValue } else { b = newValue } }
    }

    var finish: Finish { Finish.all.first(where: { $0.id == finishID }) ?? Finish.all[0] }
    var canFit: Bool { max(a.used, b.used) <= speed.capacity }
    var hasArtwork: Bool { a.art != nil || b.art != nil }
    var discount: Int { copies >= 25 ? 10 : (copies >= 10 ? 5 : 0) }
    var pricePerCopy: Int { price(for: finish.price).unit }
    var total: Int { price(for: finish.price).total }

    // Catalogue snapshot. The final quote and actual stock belong to the store.
    func price(for base: Int) -> (unit: Int, total: Int) {
        let baseWithPrinting = base + (printedLabel ? 500 : 0) + (sleeve ? 1000 : 0)
        let unit = rush ? Int((Double(baseWithPrinting) * 1.25).rounded(.toNearestOrEven)) : baseWithPrinting
        let subtotal = unit * copies
        let deduction = Int((Double(subtotal * discount) / 100).rounded(.toNearestOrEven))
        return (unit, subtotal - deduction)
    }

    mutating func move(_ track: Track, from side: Face) {
        guard let i = self[side].tracks.firstIndex(where: { $0.id == track.id }) else { return }
        self[side].tracks.remove(at: i)
        self[side.opposite].tracks.append(track)
    }

    var summary: String {
        var lines = ["Круг · 12″ · \(speed.label) об/мин", finish.name, "Тираж \(copies) шт."]
        if sleeve { lines.append("Печать конверта") }
        if printedLabel { lines.append("Печать яблок") }
        if rush { lines.append("Вне очереди") }
        for side in Face.allCases {
            let face = self[side]
            lines.append("\nСторона \(side.rawValue) · \(clock(face.used))")
            if face.tracks.count > 1 { lines.append("Паузы по \(face.gap) с") }
            for (index, track) in face.tracks.enumerated() {
                lines.append("\(index + 1). \(track.title) · \(clock(Int(ceil(track.seconds))))")
            }
        }
        if !canFit { lines.append("\nПревышена длительность стороны") }
        lines.append("\nПредварительно \(roubles(total)) без доставки")
        return lines.joined(separator: "\n")
    }
}

func clock(_ seconds: Int) -> String {
    String(format: "%d:%02d", seconds / 60, seconds % 60)
}

func roubles(_ value: Int) -> String {
    let digits = String(value)
    var text = ""
    for (i, char) in digits.enumerated() {
        if i > 0 && (digits.count - i).isMultiple(of: 3) { text.append("\u{00a0}") }
        text.append(char)
    }
    return text + "\u{00a0}₽"
}
