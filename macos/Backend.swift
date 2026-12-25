import Foundation

// 裏側（Python）とやりとりするデータと、その通り道。画面には依存しない。

struct AppState: Decodable, Equatable {
    var paused = false
    var working = true
    var busy: String?
    var hours: [String] = []
    var needsSetup = false
    var live = "off"
    var liveError: String?
    var errors: [String] = []
    var notices: [Notice] = []
    var runs: [Run] = []
    var workflows: [Workflow] = []
    var spent = Spent()
    var scope: [Scope] = []
    var log: [LogLine] = []
}

struct Notice: Decodable, Equatable, Identifiable {
    var id: Int
    var wfName: String
    var title: String
    var text: String
    var url: String
    var place: String
    var created: Double
}

/// ワークフロー1回分の実行。state が waiting のものが「確認待ち」。
struct Run: Decodable, Equatable, Identifiable {
    struct Trail: Decodable, Equatable {
        var label: String
        var note: String
    }
    var id: Int
    var wfName: String
    var title: String?
    var state: String
    var trail: [Trail]
    var pending: String?
    var pendingLabel: String?
    var note: String?
    var error: String?
    var test: Bool
    var created: Double
    var url: String?
    var place: String?
}

struct Pair: Codable, Equatable {
    var key = ""
    var value = ""
}

/// 起動引数「--edit ワークフローのID [--edit-place 場所のID]」。自動チェックが編集画面を撮るために使う。
/// 見本データ（--demo）のときだけ読む。本物のデータでは、引数ひとつで画面や定義が動くことがないようにする。
struct LaunchEdit: Equatable {
    var id: String
    var place: String?
    /// 場所の選択肢が1つもない状態（設定に受け取る場所を入れていないとき）の見た目を撮るため
    var noPlaces = false
    /// 開いたあとに選ぶ、別のきっかけ。切り替えで「すべて」になったときの表示を撮るため
    var event: String?

    init?(_ args: [String]) {
        guard args.contains("--demo"), let i = args.firstIndex(of: "--edit"), i + 1 < args.count else { return nil }
        id = args[i + 1]
        if let j = args.firstIndex(of: "--edit-place"), j + 1 < args.count { place = args[j + 1] }
        noPlaces = args.contains("--edit-no-places")
        if let j = args.firstIndex(of: "--edit-switch"), j + 1 < args.count { event = args[j + 1] }
    }
}

/// 編集画面の「場所」「種類」の選び方。
/// 先頭の「すべて」は画面の上だけの選択肢で、定義には値を足さない。定義では、何も選んでいないことがすべてを表す。
enum Narrow {
    /// 先頭の「すべて」が選ばれて見えるか
    static func isAll(_ chosen: [String]) -> Bool { chosen.isEmpty }

    /// 「すべて」を押したあとの並び。ほかの選択は外れる。すでに「すべて」のときに押しても、すべてのまま
    static func pickAll(_ chosen: [String]) -> [String] { [] }

    /// 個別のボタンを押したあとの並び。最後の1つを外すと空になり、「すべて」に戻る
    static func pick(_ chosen: [String], _ key: String, on: Bool) -> [String] {
        chosen.filter { $0 != key } + (on ? [key] : [])
    }

    /// きっかけを切り替えたあとの定義。新しいきっかけの選択肢にない場所と種類は外し、ある分は残す
    /// （残すと画面から外せず、どの出来事にも当てはまらないか、保存を断られる）。
    /// widened は、選択がすべて外れて「すべて」になった欄。続けて切り替えても、選び直すまでは覚えておく
    static func switched(_ t: Trigger, to kind: Catalog.EventKind, widened: Widened) -> (trigger: Trigger, widened: Widened) {
        var out = t
        out.event = kind.key
        out.places = t.places.filter { key in kind.places.contains { $0.key == key } }
        out.when = t.when.filter { key in kind.when.contains { $0.key == key } }
        return (out, Widened(places: out.places.isEmpty && (widened.places || !t.places.isEmpty),
                             when: out.when.isEmpty && (widened.when || !t.when.isEmpty)))
    }

    /// きっかけの切り替えで、選択が外れて「すべて」になった欄
    struct Widened: Equatable {
        var places = false
        var when = false
    }

    static func widenedNote(_ all: String) -> String {
        "きっかけを変えたので、前の選択を外しました。いまは「\(all)」が対象です。"
    }

    /// 「この言葉を含むときだけ」の欄の文字を、言葉に区切る。言葉の前後の空白と、空の言葉は捨てる
    static func words(in text: String) -> [String] {
        text.components(separatedBy: CharacterSet(charactersIn: ",、\n"))
            .map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
    }

    /// 区切った言葉を、欄に見せる文字に戻す
    static func text(of words: [String]) -> String { words.joined(separator: "、") }

    /// きっかけごとの、場所の呼び名と、設定画面での入れ先
    private static func place(_ event: String) -> (name: String, section: String, field: String)? {
        switch event {
        case "slack.message": return ("チャンネル", "Slack", "受け取るチャンネル")
        case "github.notification": return ("リポジトリ", "GitHub", "受け取るリポジトリ")
        case "jira.updated", "jira.due": return ("プロジェクト", "Jira・Confluence", "Jira のプロジェクトキー")
        case "confluence.mention": return ("スペース", "Jira・Confluence", "Confluence のスペースキー")
        default: return nil
        }
    }

    static func allPlaces(_ event: String) -> String {
        "設定したすべての" + (place(event)?.name ?? "場所")
    }

    static func allKinds(_ event: String) -> String {
        switch event {
        case "slack.message": return "すべての投稿"
        case "github.notification": return "すべての通知"
        case "jira.due": return "期限前も、当日・超過も"
        default: return "すべて"
        }
    }

    /// 場所の選択肢が1つもないときの案内。場所を持たないきっかけでは nil
    static func placeHint(_ event: String) -> String? {
        guard let p = place(event) else { return nil }
        return "選べる\(p.name)が、まだありません。「設定」の「\(p.section)」にある「\(p.field)」に入れると、ここで選べるようになります。"
    }
}

/// 「自分で始める」のワークフローの「実行」を開いて、文章を入れている状態。
struct ManualStart: Equatable {
    var id: String
    /// 入れられる字数。裏側が決めた値（Catalog の startMax）を受け取る
    let max: Int
    var text = ""
    /// 開くたびに作る番号。返事が来ずに押し直しても、裏側が同じものと見分けて、2回は動かさない
    let key = UUID().uuidString
    private(set) var sending = false

    init(id: String, max: Int) { (self.id, self.max) = (id, max) }

    /// 前後の空白と改行を除いた字数。裏側（Python）と同じ数え方にする（絵文字などを、見た目の1文字で数えない）
    var count: Int { text.trimmingCharacters(in: .whitespacesAndNewlines).unicodeScalars.count }
    var over: Int { Swift.max(0, count - max) }
    var ready: Bool { !sending && count > 0 && over == 0 }

    /// 欄の下に出す字数
    var countNote: String {
        "\(Self.comma(count)) / \(Self.comma(max))字" + (over > 0 ? "　あと\(Self.comma(over))字減らすと始められます" : "")
    }

    private static func comma(_ n: Int) -> String {
        String(String(n).reversed().enumerated().flatMap { i, c in i > 0 && i % 3 == 0 ? [",", c] : [c] }.reversed())
    }

    /// 「始める」を押したとき。返事を待つ間にもう一度押しても、何も送らない
    mutating func press() -> StartArgs? {
        guard ready else { return nil }
        sending = true
        return StartArgs(id: id, text: text, key: key)
    }

    /// 断られたとき。入れた文章は残し、また押せるようにする
    mutating func refused() { sending = false }
}

/// 自動チェック用の起動引数（--selftest 名前、--edit ID）を読んだ結果。
/// どちらも見本データ（--demo）のときだけ動かす。本物のデータで動くと、自己テストは保存してあるワークフローを
/// 本当に消したり足したりする。2つを並べたときは、同じ編集画面を取り合うので、どちらも動かさない。
enum LaunchCheck: Equatable {
    case selfTest(String)
    case edit(LaunchEdit)
    /// 動かさない。標準エラーに書く行（理由）を持つ
    case refused([String])

    static func read(_ args: [String]) -> LaunchCheck? {
        let edit = LaunchEdit(args)
        guard let i = args.firstIndex(of: "--selftest"), i + 1 < args.count else { return edit.map { .edit($0) } }
        let name = args[i + 1]
        guard args.contains("--demo") else { return .refused(["selftest: ng \(name) 見本データ（--demo）のときだけ使えます"]) }
        guard !args.contains("--edit") else {
            return .refused(["selftest: ng \(name) --edit と一緒には使えません"]
                + (edit.map { ["editor: ng \($0.id) --selftest と一緒には使えません"] } ?? []))
        }
        return .selfTest(name)
    }
}

struct Workflow: Codable, Equatable, Identifiable {
    var id: String
    var name: String
    var enabled: Bool
    var always: Bool
    var maxPerHour: Int
    var trigger: Trigger
    var steps: [Step]
}

struct Trigger: Codable, Equatable {
    var event: String
    var places: [String]
    var when: [String]
    var contains: [String]
    var time: String
}

struct Step: Codable, Equatable {
    var type: String
    var title: String
    var text: String
    var prompt: String
    var access: String
    var folder: String
    var model: String
    var connectors: String
    var stopIfUnneeded: Bool
    var alert: Bool
    var channel: String
    var status: String
    var confirm: Bool
}

/// 編集画面に並べる選択肢。裏側が設定から作る。
struct Catalog: Decodable, Equatable {
    struct EventKind: Decodable, Equatable {
        var key: String
        var label: String
        var when: [Pair]
        var places: [Pair]
        var steps: [String]
        /// このきっかけで、文面に差し込める言葉
        var vars: [String]
    }
    struct StepKind: Decodable, Equatable {
        var key: String
        var label: String
        var blank: Step
    }
    var events: [EventKind]
    var steps: [StepKind]
    var access: [Pair]
    var vars: [Pair]
    var folders: [String]
    var channels: [Pair]
    /// 「自分で始める」で入れられる字数
    var startMax: Int
    var blank: Workflow
}

struct Spent: Decodable, Equatable {
    var day = 0.0
    var month = 0.0
    var dayCap = 1.0
    var monthCap = 15.0
}

struct Scope: Decodable, Equatable {
    var name: String
    var places: [String]
}

struct LogLine: Decodable, Equatable, Identifiable {
    var id: Int
    var created: Double
    var kind: String
    var text: String
}

struct Config: Codable, Equatable {
    struct Budget: Codable, Equatable {
        var dailyUsd: Double
        var monthlyUsd: Double
        var callUsd: Double
        var toolCallUsd: Double
    }
    struct Slack: Codable, Equatable {
        var enabled: Bool
        var channels: [Pair]
    }
    struct Atlassian: Codable, Equatable {
        var enabled: Bool
        var site: String
        var email: String
        var jiraProjects: [String]
        var confluenceSpaces: [String]
        var dueWithinDays: Int
    }
    struct GitHub: Codable, Equatable {
        var enabled: Bool
        var repos: [String]
    }
    var aboutMe: String
    var watchSeconds: Int
    var gatherSeconds: Int
    var workHours: [String]
    var workdays: [Int]
    var notify: Bool
    var keepAwake: Bool
    var retentionDays: Int
    var claudePath: String
    var budget: Budget
    var slack: Slack
    var atlassian: Atlassian
    var github: GitHub
    var workFolders: [Pair]
}

struct Check: Decodable, Equatable {
    var ok: Bool
    var text: String
}

struct Reply: Decodable {
    var ok: Bool
    var error: String?
    var config: Config?
    var saved: [String: Bool]?
    /// 設定（config）が見本のものか
    var demo: Bool?
    /// 設定画面の目のボタン（secret_show）の返事にだけ入る、トークンの値。受け取った画面が隠すときに捨てる。ほかへ写さない、記録しない
    var value: String?
    var checks: [Check]?
    var catalog: Catalog?
    var templates: [Workflow]?
    var workflow: Workflow?
}

struct Command<Args: Encodable>: Encodable {
    var id: Int
    var op: String
    var args: Args
}

struct NoArgs: Encodable {}
struct PauseArgs: Encodable { var on: Bool }
struct NoticeArgs: Encodable { var id: Int }
struct RunArgs: Encodable { var id: Int; var act: String; var text: String? }
struct FlowArgs: Encodable { var workflow: Workflow }
struct FlowIdArgs: Encodable { var id: String; var on: Bool? }
struct StartArgs: Encodable, Equatable { var id: String; var text: String; var key: String }
/// demo は、この設定を読んだときの返事にあった印。見本の設定が本当の設定に書かれるのを、裏側でも断るために渡す
struct SaveArgs: Encodable { var config: Config; var secrets: [String: String]; var demo: Bool }
struct SecretArgs: Encodable { var name: String }

/// 設定画面が読み込んだ設定。読めていない間は中身を持たない。前に読んだ設定（見本のものを含む）が残っていると、
/// それを「保存」で本当の設定に書けてしまうため。画面に依存しないのは、tests/bridge から確かめるため。
struct LoadedSettings {
    var config: Config?
    private(set) var demo = false
    /// 読み込めなかった理由
    private(set) var error: String?
    private var turn = 0

    /// 読み込みを始める。前の中身は、返事を待たずに捨てる。返す番号を finish に渡す
    mutating func begin() -> Int {
        turn += 1
        config = nil
        error = nil
        return turn
    }

    /// 返事を受け取る。使える設定が入ったときだけ true。あとから始めた読み込みがあれば、遅れて届いた返事は使わない
    mutating func finish(_ mine: Int, _ r: Reply) -> Bool {
        guard mine == turn else { return false }
        guard r.ok, let c = r.config, let from = r.demo else {
            error = r.error ?? "裏側の返事に設定が入っていませんでした"
            return false
        }
        config = c
        demo = from
        return true
    }

    /// 裏側が入れ替わったときに、読み直しが要るか。見本と通常が同じままなら、入力の途中の内容を残す
    func needsReload(demo now: Bool) -> Bool { config == nil || demo != now }
}

/// Python を子プロセスとして動かし、1行1件の JSON で会話する。呼び出しも通知もメインスレッドで行う。
final class Backend {
    var onState: ((AppState) -> Void)?
    var onNotify: ((String, String, String) -> Void)?
    var onEnd: ((String?) -> Void)?

    private struct Head: Decodable {
        var id: Int?
        var event: String?
        var title: String?
        var text: String?
        var page: String?
    }
    private struct StateLine: Decodable { var state: AppState }

    private let process = Process()
    private let input = Pipe()
    private let output = Pipe()
    private var buffer = Data()
    private var waiting: [Int: (Reply) -> Void] = [:]
    private var nextID = 1
    private var fatal: String?
    private var stopped = false
    /// 裏側が動いていない理由。入っている間は、返事が来ることがないので、送らずにすぐ失敗を返す
    private var gone: String?
    private let encoder: JSONEncoder
    private let decoder: JSONDecoder

    init() {
        encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
    }

    func start(python: String, code: String, demo: Bool, log: String?) throws {
        process.executableURL = URL(fileURLWithPath: python)
        process.arguments = ["-B", "-m", "andoon"] + (demo ? ["--demo"] : [])
        process.currentDirectoryURL = URL(fileURLWithPath: code)
        var env = ProcessInfo.processInfo.environment
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        process.environment = env
        process.standardInput = input
        process.standardOutput = output
        if let log {
            FileManager.default.createFile(atPath: log, contents: nil, attributes: [.posixPermissions: 0o600])
            process.standardError = FileHandle(forWritingAtPath: log) ?? FileHandle.nullDevice
        }
        output.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler = nil }
            DispatchQueue.main.async { self?.receive(data) }
        }
        process.terminationHandler = { [weak self] _ in
            DispatchQueue.main.async { self?.ended() }
        }
        do {
            try process.run()
        } catch {
            gone = "裏側を起動できませんでした"
            throw error
        }
    }

    /// quietly でなければ、裏側がひとりでに止まったときと同じように知らせる（自己テスト用）
    func stop(quietly: Bool = true) {
        stopped = quietly
        try? input.fileHandleForWriting.close()
    }

    func send<A: Encodable>(_ op: String, _ args: A, done: @escaping (Reply) -> Void = { _ in }) {
        if let gone { return done(Reply(ok: false, error: gone)) }
        let id = nextID
        nextID += 1
        waiting[id] = done
        do {
            var line = try encoder.encode(Command(id: id, op: op, args: args))
            line.append(0x0A)
            try input.fileHandleForWriting.write(contentsOf: line)
        } catch {
            waiting[id] = nil
            done(Reply(ok: false, error: "裏側に伝えられませんでした"))
        }
    }

    private func receive(_ data: Data) {
        buffer.append(data)
        while let end = buffer.firstIndex(of: 0x0A) {
            let line = Data(buffer[buffer.startIndex..<end])
            buffer = Data(buffer[buffer.index(after: end)...])
            handle(line)
        }
    }

    private func handle(_ line: Data) {
        guard let head = try? decoder.decode(Head.self, from: line) else { return }
        if let id = head.id {
            let done = waiting.removeValue(forKey: id)
            do {
                done?(try decoder.decode(Reply.self, from: line))
            } catch {
                done?(Reply(ok: false, error: "応答を読めませんでした: \(error)"))
            }
            return
        }
        switch head.event {
        case "state":
            do {
                onState?(try decoder.decode(StateLine.self, from: line).state)
            } catch {
                fatal = "状態を読めませんでした: \(error)"
                onEnd?(fatal)
            }
        case "notify":
            onNotify?(head.title ?? "", head.text ?? "", head.page ?? "notices")
        case "fatal":
            fatal = head.text
        default:
            break
        }
    }

    private func ended() {
        gone = "裏側が止まりました"
        for done in waiting.values { done(Reply(ok: false, error: "裏側が止まりました")) }
        waiting = [:]
        if !stopped { onEnd?(fatal ?? "裏側が止まりました") }
    }
}
