import Foundation

let test = Record()
precondition(test.speed.capacity == 16 * 60)
precondition(Speed.single.capacity == 11 * 60)
var project = test
project.a.tracks = [
    Track(title: "One", seconds: 310.2),
    Track(title: "Two", seconds: 347.8)
]
precondition(project.a.used == 660 && project.canFit)
project.speed = .single
precondition(project.canFit)
project.a.tracks[1].seconds += 0.01
precondition(project.a.used == 661 && !project.canFit)
project.move(project.a.tracks[1], from: .a)
precondition(project.a.used == 311 && project.b.used == 348 && project.canFit)
precondition(clock(0) == "0:00" && clock(661) == "11:01")
let url = URL(fileURLWithPath: "Kroog/Media/Palette.json")
let palettes = try JSONDecoder().decode([Finish].self, from: Data(contentsOf: url))
precondition(palettes.count == 32 && Set(palettes.map(\.id)) == Set(0...31))
for item in palettes {
    precondition(FileManager.default.fileExists(atPath: "Kroog/Media/Vinyl-\(item.id).jpg"))
}
let checks = try String(contentsOfFile: "Checks/calculator.csv", encoding: .utf8)
let rows = checks.split(separator: "\n")
for row in rows {
    let f = row.split(separator: ",").map { Int($0)! }
    project.copies = f[1]
    project.sleeve = f[2] == 1
    project.printedLabel = f[3] == 1
    project.rush = f[4] == 1
    let result = project.price(for: f[0])
    precondition(result.unit == f[5] && result.total == f[6])
}
let encoded = try JSONEncoder().encode(project)
let decoded = try JSONDecoder().decode(Record.self, from: encoded)
precondition(project == decoded)
print("KROOG PASS • duration, gap, sides, persistence, \(palettes.count) finishes, \(rows.count) server price cases")
