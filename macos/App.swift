import AppKit
import ServiceManagement
import SwiftUI
import UserNotifications

enum Page: String, CaseIterable, Identifiable {
    case notices, review, flows, runs, settings
    var id: String { rawValue }
    var label: String {
        switch self {
        case .notices: return "知らせ"
        case .review: return "確認待ち"
        case .flows: return "ワークフロー"
        case .runs: return "実行の記録"
        case .settings: return "設定"
        }
    }
    var symbol: String {
        switch self {
        case .notices: return "bell"
        case .review: return "tray.full"
        case .flows: return "arrow.triangle.branch"
        case .runs: return "clock"
        case .settings: return "gearshape"
        }
    }
}

@MainActor
final class Model: ObservableObject {
    static let shared = Model()

    @Published var state = AppState()
    @Published var page: Page? = .notices
    @Published var drafts: [Int: String] = [:]
    @Published var catalog: Catalog?
    @Published var templates: [Workflow] = []
    @Published var editing: Workflow?
    /// 一覧で「実行」を開いて、文章を入れているワークフロー
    @Published var starting: ManualStart?
    @Published var message: String?
    @Published var dead: String?
    @Published var demo = false
    /// 最後に画面に出た編集画面のワークフローの ID。自動チェックが、編集画面が本当に出たかを確かめるのに使う
    var editorShown: String?
    /// 編集画面に、場所の設定先の案内が出たか。自動チェックが確かめるのに使う
    var placeHintShown = false
    /// 編集画面に、きっかけの切り替えで「すべて」になったことの表示が出たか。自動チェックが確かめるのに使う
    var widenedShown = false
    /// 設定画面で値を表示している項目の名前（値そのものは Model に置かない。設定画面の中だけで持つ）。
    /// 自動チェックが、表示されたことと隠れたことを確かめるのに使う
    var secretShown: String?
    /// 表示中のトークンを隠す合図。アプリが後ろに回った、ウィンドウを閉じた、Mac や画面が眠った、のときに進める
    @Published var cover = 0
    /// 自動チェックが、設定画面の目のボタンと同じ処理を頼む口。項目の名前だけを運ぶ。見本データのときだけ効く
    @Published var eye: EyePress?
    /// 裏側を起動するたびに進める。設定画面が、前の裏側から読んだ設定を捨てるきっかけにする
    @Published private(set) var launch = 0
    /// 設定画面に、設定の読み直しを頼むたびに進める
    @Published var reread = 0
    /// 設定画面にいま出ているものと、「保存」が押せるか。自動チェックが確かめるのに使う
    var settingsShown: SettingsShown?
    var settingsSavable = false
    var openMain: (() -> Void)?
    private var backend: Backend?

    var review: [Run] { state.runs.filter { $0.state == "waiting" } }
    var active: [Run] { state.runs.filter { $0.state == "running" || $0.state == "sending" } }

    func start(demo: Bool = false) {
        backend?.onEnd = nil
        backend?.onState = nil
        backend?.onNotify = nil
        backend?.stop()
        self.demo = demo
        launch += 1
        cover += 1  // 裏側を入れ替えるので、前の裏側から取った値は見せたままにしない
        state = AppState()
        drafts = [:]
        catalog = nil
        editing = nil
        starting = nil
        dead = nil
        message = nil
        let b = Backend()
        backend = b
        b.onState = { [weak self] s in MainActor.assumeIsolated { self?.state = s } }
        b.onNotify = { [weak self] title, text, page in MainActor.assumeIsolated { self?.post(title, text, page) } }
        b.onEnd = { [weak self] why in MainActor.assumeIsolated { self?.dead = why } }
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        let logs = home + "/Library/Logs/Andoon"
        try? FileManager.default.createDirectory(atPath: logs, withIntermediateDirectories: true)
        do {
            let code = (Bundle.main.resourcePath ?? "") + "/python"
            try b.start(python: "/usr/bin/python3", code: code, demo: demo, log: logs + "/error.log")
        } catch {
            dead = "裏側を起動できません: \(error.localizedDescription)"
        }
        loadMeta()
    }

    func stop(quietly: Bool = true) { backend?.stop(quietly: quietly) }

    /// 設定画面の「もう一度読み込む」。裏側が止まっていれば読み直しても同じなので、動かし直す（画面は launch を見て読み直す）
    func retrySettings() {
        if dead != nil { start(demo: demo) } else { reread += 1 }
    }

    func pressEye(_ name: String) { eye = EyePress(name: name, n: (eye?.n ?? 0) + 1) }

    func send<A: Encodable>(_ op: String, _ args: A, done: @escaping @MainActor (Reply) -> Void = { _ in }) {
        message = nil
        guard let backend else { return }
        backend.send(op, args) { [weak self, weak backend] r in
            MainActor.assumeIsolated {
                // 待っている間に裏側が入れ替わったら、前の裏側の返事（見本の設定など）は渡さない。いまの画面にも理由は出さない
                guard let self, let backend, self.backend === backend else {
                    return done(Reply(ok: false, error: "裏側を動かし直したので、前の結果は使いませんでした"))
                }
                if !r.ok { self.message = r.error }
                done(r)
            }
        }
    }

    /// 編集画面の選択肢は設定から作られるので、設定を変えたら読み直す。
    func loadMeta() {
        send("wf_meta", NoArgs()) { [weak self] r in
            if let c = r.catalog { self?.catalog = c }
            if let t = r.templates { self?.templates = t }
        }
    }

    /// 一覧の「実行」。入れられる字数は選択肢（catalog）と一緒に届くので、届くまでは開かない
    func openStart(_ id: String) {
        if let max = catalog?.startMax { starting = ManualStart(id: id, max: max) }
    }

    /// 一覧の「始める」。始められたら実行の記録へ移り、断られたら文章を残す（理由は message に出る）
    func pressStart() {
        guard let args = starting?.press() else { return }
        send("wf_start", args) { [weak self] r in
            guard let self, self.starting?.key == args.key else { return }
            if r.ok {
                self.starting = nil
                if self.page == .flows { self.page = .runs }
            } else {
                self.starting?.refused()
            }
        }
    }

    func saveFlow(_ w: Workflow, thenTest: Bool) {
        send("wf_save", FlowArgs(workflow: w)) { [weak self] r in
            guard r.ok, let saved = r.workflow else { return }
            self?.editing = nil
            if thenTest {
                self?.send("wf_test", FlowIdArgs(id: saved.id, on: nil))
                self?.page = .runs
            }
        }
    }

    func show(_ page: Page) {
        self.page = page
        openMain?()
        NSApplication.shared.activate(ignoringOtherApps: true)
    }

    private func post(_ title: String, _ text: String, _ page: String) {
        let c = UNMutableNotificationContent()
        c.title = title
        c.body = text
        c.sound = .default
        c.userInfo = ["page": page]
        UNUserNotificationCenter.current().add(
            UNNotificationRequest(identifier: UUID().uuidString, content: c, trigger: nil), withCompletionHandler: nil)
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, UNUserNotificationCenterDelegate {
    private var activity: NSObjectProtocol?

    func applicationDidFinishLaunching(_ notification: Notification) {
        // 裏にいる間も、届いた出来事にすぐ反応できるようにする
        activity = ProcessInfo.processInfo.beginActivity(options: .userInitiatedAllowingIdleSystemSleep, reason: "出来事の受信")
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        center.requestAuthorization(options: [.alert, .sound]) { _, _ in }
        _ = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didWakeNotification, object: nil, queue: .main) { _ in
            MainActor.assumeIsolated { Model.shared.send("wake", NoArgs()) }
        }
        // 表示中のトークンを隠すきっかけ。画面を見ていない間に、値が出たままにならないようにする
        coverSecrets(on: NotificationCenter.default, [NSApplication.didResignActiveNotification])
        coverSecrets(on: NSWorkspace.shared.notificationCenter, [
            NSWorkspace.willSleepNotification, NSWorkspace.screensDidSleepNotification,
            NSWorkspace.sessionDidResignActiveNotification])
        _ = NotificationCenter.default.addObserver(forName: NSWindow.willCloseNotification, object: nil, queue: .main) { _ in
            // 閉じ終わってから数える。道具のパネルなどが閉じただけなら、メインのウィンドウは残っている
            MainActor.assumeIsolated { self.after(0.1) { if self.mainWindows == 0 { Model.shared.cover += 1 } } }
        }
        // --demo と --page は、自動チェックで画面を撮るために使う
        let args = CommandLine.arguments
        Model.shared.start(demo: args.contains("--demo"))
        if let i = args.firstIndex(of: "--page"), i + 1 < args.count, let page = Page(rawValue: args[i + 1]) {
            Model.shared.page = page
        }
        // メニューバー常駐の構成では、起動時にウィンドウが開かないことがある。開いていなければ開く
        for delay in [0.6, 2.0] {
            DispatchQueue.main.asyncAfter(deadline: .now() + delay) {
                MainActor.assumeIsolated {
                    if self.mainWindows == 0 { Model.shared.show(Model.shared.page ?? .notices) }
                }
            }
        }
        // 自己テストと編集画面の撮影は、見本データのときだけ、どちらか一方だけを動かす（Backend.swift の LaunchCheck）
        switch LaunchCheck.read(args) {
        case .selfTest(let name): selfTest(name)
        case .edit(let edit): openEditor(edit)
        case .refused(let lines): lines.forEach { _ = fputs($0 + "\n", stderr) }
        case nil: break
        }
        if args.contains("--demo") {
            // 自動チェックが、ウィンドウが出たかを記録から確かめる
            DispatchQueue.main.asyncAfter(deadline: .now() + 6) {
                MainActor.assumeIsolated { _ = fputs("windows: \(self.mainWindows)\n", stderr) }
            }
        }
    }

    private func coverSecrets(on center: NotificationCenter, _ names: [Notification.Name]) {
        for name in names {
            _ = center.addObserver(forName: name, object: nil, queue: .main) { _ in
                MainActor.assumeIsolated { Model.shared.cover += 1 }
            }
        }
    }

    private func after(_ seconds: Double, _ work: @escaping @MainActor () -> Void) {
        DispatchQueue.main.asyncAfter(deadline: .now() + seconds) { MainActor.assumeIsolated { work() } }
    }

    /// 自動チェック用（--selftest 名前）。編集画面を出し、ボタンと同じ処理で閉じて、結果を標準エラーに1行書く。
    /// 画面の再描画で落ちる不具合は裏側のテストでは拾えないので、実際のウィンドウで確かめる。
    private func selfTest(_ name: String, tries: Int = 150) {
        let model = Model.shared
        func report(_ problem: String?) {
            _ = fputs("selftest: \(problem == nil ? "ok" : "ng") \(name)\(problem.map { " " + $0 } ?? "")\n", stderr)
        }
        // LaunchCheck が --demo を見ているが、呼び出し方が変わっても、待つ間に「見本を終わる」で本物に切り替わっても、
        // 本物のワークフローを消したり足したりしないよう、待ち直しのたびにここでも確かめる
        guard model.demo else { return report(Self.demoOnly) }
        guard ["editor-cancel", "editor-save", "editor-delete", "editor-multiline",
               "editor-kinds-all", "editor-kinds-one", "editor-kinds-keep", "editor-words-return", "editor-words-typing",
               "editor-switch-service", "editor-switch-jira", "manual-start", "manual-start-open", "manual-start-over",
               "secret-toggle", "secret-timeout", "secret-leave",
               "settings-load-failure", "settings-load-retry"].contains(name) else {
            return report("その名前の自己テストはありません")
        }
        if name.hasPrefix("secret-") { return secretTest(name, report: report) }
        if name.hasPrefix("settings-") { return settingsTest(name, report: report) }
        // 見本データ（選択肢とワークフロー）が届き、ウィンドウが出るまで待つ
        guard let catalog = model.catalog, let saved = model.state.workflows.first, mainWindows > 0 else {
            if tries == 0 { return report("見本データかウィンドウの用意ができませんでした") }
            return after(0.2) { self.selfTest(name, tries: tries - 1) }
        }
        model.page = .flows
        switch name {
        case "editor-delete": model.editing = saved
        case "editor-multiline": model.editing = multiline(catalog)
        case "editor-kinds-all", "editor-kinds-one":
            var w = catalog.blank
            w.name = "種類の選び方"
            model.editing = w
        case "editor-switch-service", "editor-switch-jira":  // 場所を1つ選んである状態から始める
            let id = name == "editor-switch-jira" ? "t-jira-update" : "t-slack-mention"
            guard var w = model.state.workflows.first(where: { $0.id == id }),
                  let place = catalog.events.first(where: { $0.key == w.trigger.event })?.places.first else {
                return report("見本のワークフローか、場所の選択肢がありません")
            }
            w.trigger.places = [place.key]
            model.editing = w
        case "manual-start", "manual-start-open", "manual-start-over":
            var w = catalog.blank
            w.name = "自分で頼む"
            model.editing = w
        case "editor-words-return", "editor-words-typing":
            var w = catalog.blank
            w.name = "含む言葉"
            model.editing = w
        case "editor-kinds-keep":  // 種類を2つ選んである見本
            guard let kept = model.state.workflows.first(where: { $0.id == "t-slack-mention" }) else {
                return report("見本のワークフローがありません")
            }
            model.editing = kept
        default: model.editing = catalog.blank
        }
        // 編集画面が実際に描かれてから操作する。描かれる前に閉じると、再描画で落ちる不具合があっても通ってしまう
        func whenShown(_ tries: Int, _ work: @escaping @MainActor () -> Void) {
            guard model.demo else { return report(Self.demoOnly) }
            guard let open = model.editing else { return report("編集画面が開いていません") }
            if model.editorShown == open.id && mainWindows > 0 { return after(2) { work() } }
            if tries == 0 { return report("編集画面が出ていません") }
            after(0.2) { whenShown(tries - 1, work) }
        }
        whenShown(50) {
            // 操作（裏側への送信）の直前にも確かめる
            guard model.demo else { return report(Self.demoOnly) }
            guard let open = model.editing else { return report("編集画面が開いていません") }
            switch name {
            case "editor-kinds-all", "editor-kinds-one", "editor-kinds-keep":
                return self.kindsTest(name, open, report)
            case "editor-switch-service", "editor-switch-jira":
                return self.switchTest(name == "editor-switch-jira" ? "jira.due" : "github.notification", report)
            case "manual-start", "manual-start-open", "manual-start-over":
                return self.manualTest(name, report)
            case "editor-words-return":
                return self.wordsReturnTest(report)
            case "editor-words-typing":
                return self.wordsTypingTest(report)
            case "editor-save":
                model.saveFlow(open, thenTest: false)
            case "editor-multiline":
                model.saveFlow(open, thenTest: false)
                return self.after(3) {
                    guard model.editing == nil else { return report("編集画面が閉じていません") }
                    // 裏側から届いた一覧（保存された定義）の文面を見る
                    let texts = model.state.workflows.first { $0.name == open.name }?.steps.map(\.text)
                    let counts = (texts ?? []).map { String($0.components(separatedBy: "\n").count) }
                    _ = fputs("saved-lines: \(counts.joined(separator: " "))\n", stderr)
                    report(texts == open.steps.map(\.text) ? nil : "保存された文面が、入れた文面と違います")
                }
            case "editor-delete":
                model.send("wf_delete", FlowIdArgs(id: open.id, on: nil))
                model.editing = nil
            default:
                model.editing = nil
            }
            self.after(3) { report(model.editing == nil ? nil : "編集画面が閉じていません") }
        }
    }

    private static let demoOnly = "見本データのときだけ使えます"

    /// 種類の「すべて」と個別の選択を、ボタンと同じ処理（Narrow）で切り替えて保存し、保存された定義の種類を標準エラーに1行書く。
    /// selfTest が、編集画面が描かれるのを待ってから呼ぶ。
    private func kindsTest(_ name: String, _ opened: Workflow, _ report: @escaping @MainActor (String?) -> Void) {
        let model = Model.shared
        var open = opened
        switch name {
        case "editor-kinds-all":
            open.trigger.when = Narrow.pick(Narrow.pickAll(open.trigger.when), "mention", on: true)
            guard !Narrow.isAll(open.trigger.when) else { return report("種類を選んだのに、「すべて」が選ばれたままです") }
            open.trigger.when = Narrow.pickAll(open.trigger.when)
            guard Narrow.isAll(open.trigger.when) else { return report("「すべて」を選んだのに、選ばれていません") }
        case "editor-kinds-one":
            open.trigger.when = Narrow.pick(Narrow.pickAll(open.trigger.when), "thread", on: true)
            guard !Narrow.isAll(open.trigger.when) else { return report("種類を選んだのに、「すべて」が選ばれたままです") }
        default:
            break  // 何も変えずに保存する。種類が残ることは、シナリオが saved-kinds の行で確かめる
        }
        model.editing = open
        // 新しい選択で画面が描き直されたあとに保存する
        after(1) {
            // 待つ間に「見本を終わる」で本物に切り替わっていれば、保存しない
            guard model.demo else { return report(Self.demoOnly) }
            guard let open = model.editing else { return report("編集画面が開いていません") }
            model.saveFlow(open, thenTest: false)
            self.after(3) {
                guard model.editing == nil else { return report("編集画面が閉じていません") }
                // 裏側から届いた一覧（保存された定義）の種類を見る。新しく作ったものは、保存で ID が付くので名前で探す
                guard let saved = model.state.workflows.first(where: { open.id.isEmpty ? $0.name == open.name : $0.id == open.id }) else {
                    return report("保存されたワークフローが見つかりません")
                }
                _ = fputs("saved-kinds: \(saved.trigger.when.joined(separator: " "))\n", stderr)
                report(saved.trigger.when == open.trigger.when ? nil : "保存された種類が、画面で選んだ種類と違います")
            }
        }
    }

    /// 画面の「何が起きたら」で別のきっかけを選んで保存し、「すべて」になったことの表示と、保存された場所・種類を標準エラーに書く。
    private func switchTest(_ event: String, _ report: @escaping @MainActor (String?) -> Void) {
        let model = Model.shared
        pickEvent(event) { problem in
            if let problem { return report(problem) }
            guard model.demo else { return report(Self.demoOnly) }
            guard let open = model.editing else { return report("編集画面が開いていません") }
            _ = fputs("widened-shown: \(model.widenedShown)\n", stderr)
            model.saveFlow(open, thenTest: false)
            self.after(3) {
                guard model.editing == nil else { return report("保存できません: \(model.message ?? "")") }
                guard let saved = model.state.workflows.first(where: { $0.id == open.id }) else {
                    return report("保存されたワークフローが見つかりません")
                }
                _ = fputs("saved-event: \(saved.trigger.event)\n", stderr)
                _ = fputs("saved-places: \(saved.trigger.places.joined(separator: " "))\n", stderr)
                _ = fputs("saved-kinds: \(saved.trigger.when.joined(separator: " "))\n", stderr)
                report(nil)
            }
        }
    }

    /// きっかけを「自分で始める」にして保存し、一覧の「実行」を開いて、欄に実際に文章を入れる。
    ///   manual-start: 「始める」を続けて2回押し、動いた回数と知らせを標準エラーに書く ／ manual-start-open: 押さずに開いたまま終える（CI が撮る）
    ///   manual-start-over: 上限より12字多く入れて押し、動いた回数と欄の下の字数を書いて、開いたまま終える（CI が撮る）
    private func manualTest(_ name: String, _ report: @escaping @MainActor (String?) -> Void) {
        let model = Model.shared
        pickEvent("manual") { problem in
            if let problem { return report(problem) }
            guard model.demo else { return report(Self.demoOnly) }
            guard let open = model.editing else { return report("編集画面が開いていません") }
            model.saveFlow(open, thenTest: false)
            self.after(3) {
                guard model.editing == nil else { return report("保存できません: \(model.message ?? "")") }
                guard let saved = model.state.workflows.first(where: { $0.name == open.name }) else {
                    return report("保存されたワークフローが見つかりません")
                }
                model.openStart(saved.id)
                self.after(1.5) {
                    guard model.demo else { return report(Self.demoOnly) }
                    guard let area = self.textArea() else { return report("始めるときの文章の欄が見つかりません") }
                    area.window?.makeFirstResponder(area)
                    let over = name == "manual-start-over"
                    let text = over ? String(repeating: "あ", count: (model.starting?.max ?? 0) + 12) : "来週の会議の案内を作る"
                    area.insertText(text, replacementRange: area.selectedRange())
                    if let box = area.enclosingScrollView {
                        // 一覧のいちばん下にあるので、撮った画像に入るよう、上のボタンと下の流れ図ごと見える所まで送る
                        box.scrollToVisible(box.bounds.insetBy(dx: 0, dy: -160))
                    }
                    if over {
                        return self.after(1) {
                            guard model.demo else { return report(Self.demoOnly) }
                            guard let start = model.starting, start.text == text else { return report("入れた文章が届いていません") }
                            model.pressStart()
                            self.after(3) {
                                _ = fputs("manual-runs: \(model.state.runs.filter { $0.wfName == open.name }.count)\n", stderr)
                                _ = fputs("manual-count: \(start.countNote)\n", stderr)
                                report(model.starting == start ? nil : "上限を超えているのに、「始める」が効きました")
                            }
                        }
                    }
                    guard name == "manual-start" else { return self.after(1) { report(model.starting?.ready == true ? nil : "入れた文章が届いていません") } }
                    self.after(1) {
                        guard model.demo else { return report(Self.demoOnly) }
                        model.pressStart()
                        model.pressStart()
                        self.after(5) {
                            let runs = model.state.runs.filter { $0.wfName == open.name && !$0.test }
                            let notices = model.state.notices.filter { $0.wfName == open.name }
                            _ = fputs("manual-runs: \(runs.count)\n", stderr)
                            _ = fputs("manual-notices: \(notices.map(\.text).joined(separator: "|"))\n", stderr)
                            report(model.starting == nil ? nil : "始まっていません: \(model.message ?? "")")
                        }
                    }
                }
            }
        }
    }

    /// 画面に出ている複数行の欄（1行の欄が入力中に使うエディタは除く）。
    private func textArea() -> NSTextView? {
        func find(_ view: NSView) -> NSTextView? {
            if let t = view as? NSTextView, t.isEditable, !t.isFieldEditor { return t }
            for sub in view.subviews { if let t = find(sub) { return t } }
            return nil
        }
        for window in NSApplication.shared.windows where window.isVisible {
            if let content = window.contentView, let t = find(content) { return t }
        }
        return nil
    }

    /// 編集画面の「何が起きたら」のメニューで、利用者が選ぶのと同じ項目を選ぶ。切り替わったことを確かめてから続ける。
    private func pickEvent(_ event: String, done: @escaping @MainActor (String?) -> Void) {
        let model = Model.shared
        let label: (String?) -> String? = { key in model.catalog?.events.first { $0.key == key }?.label }
        func find(_ view: NSView, _ title: String) -> NSPopUpButton? {
            if let b = view as? NSPopUpButton, b.titleOfSelectedItem == title { return b }
            for sub in view.subviews { if let b = find(sub, title) { return b } }
            return nil
        }
        var menu: NSPopUpButton?
        for window in NSApplication.shared.windows where window.isVisible && menu == nil {
            if let content = window.contentView, let now = label(model.editing?.trigger.event) { menu = find(content, now) }
        }
        guard let menu, let title = label(event) else { return done("「何が起きたら」のメニューが見つかりません") }
        let i = menu.indexOfItem(withTitle: title)
        guard i >= 0 else { return done("「何が起きたら」に「\(title)」がありません: \(menu.itemTitles)") }
        menu.menu?.performActionForItem(at: i)
        after(1) { done(model.editing?.trigger.event == event ? nil : "きっかけが切り替わりません") }
    }

    /// 「この言葉を含むときだけ」に入れて、保存する前に別の画面へ移って戻り、戻ったときの入力と、保存された言葉を標準エラーに書く。
    private func wordsReturnTest(_ report: @escaping @MainActor (String?) -> Void) {
        let model = Model.shared
        guard let field = wordsField() else { return report("「この言葉を含むときだけ」の欄が見つかりません") }
        enter("障害、本番", into: field) { problem in
            if let problem { return report(problem) }
            model.page = .notices  // 左の一覧で選んだときと同じ
            self.after(1.5) {
                guard self.wordsField() == nil else { return report("別の画面へ移っていません") }
                model.page = .flows
                self.after(1.5) {
                    guard model.demo else { return report(Self.demoOnly) }
                    guard let open = model.editing, let back = self.wordsField() else { return report("編集画面に戻っていません") }
                    _ = fputs("words-back: \(back.stringValue)\n", stderr)
                    model.saveFlow(open, thenTest: false)
                    self.after(3) {
                        guard model.editing == nil else { return report("編集画面が閉じていません") }
                        guard let saved = model.state.workflows.first(where: { $0.name == open.name }) else {
                            return report("保存されたワークフローが見つかりません")
                        }
                        _ = fputs("saved-words: \(saved.trigger.contains.joined(separator: "|"))\n", stderr)
                        report(nil)
                    }
                }
            }
        }
    }

    /// 区切り文字と空白を含む言葉を1文字ずつ入れ、先頭にも書き足して、欄の文字とカーソルの位置を標準エラーに書く。
    private func wordsTypingTest(_ report: @escaping @MainActor (String?) -> Void) {
        guard let field = wordsField() else { return report("「この言葉を含むときだけ」の欄が見つかりません") }
        enter("障害、 本番 ,至急", into: field) { problem in
            if let problem { return report(problem) }
            field.currentEditor()?.selectedRange = NSRange(location: 0, length: 0)
            self.enter("緊急、", into: field) { problem in
                if let problem { return report(problem) }
                guard let editor = field.currentEditor() else { return report("欄が入力中ではありません") }
                _ = fputs("words-typed: \(editor.selectedRange.location)|\(editor.string)\n", stderr)
                report(nil)
            }
        }
    }

    /// キーボードで打つのと同じ道（欄の入力中のエディタ）で、1文字ずつ入れる。1文字ごとに、画面の描き直しを待つ。
    private func enter(_ text: String, into field: NSTextField, done: @escaping @MainActor (String?) -> Void) {
        if field.currentEditor() == nil { field.window?.makeFirstResponder(field) }
        guard let editor = field.currentEditor() as? NSTextView else { return done("欄に入力できません") }
        guard let c = text.first else { return done(nil) }
        editor.insertText(String(c), replacementRange: editor.selectedRange())
        after(0.2) { self.enter(String(text.dropFirst()), into: field, done: done) }
    }

    /// 編集画面に出ている「この言葉を含むときだけ」の欄。
    private func wordsField() -> NSTextField? {
        func find(_ view: NSView) -> NSTextField? {
            if let f = view as? NSTextField,
               (f.placeholderString ?? f.placeholderAttributedString?.string) == FlowEditor.wordsLabel { return f }
            for sub in view.subviews { if let f = find(sub) { return f } }
            return nil
        }
        for window in NSApplication.shared.windows where window.isVisible {
            if let content = window.contentView, let f = find(content) { return f }
        }
        return nil
    }

    /// 設定画面の目のボタンの自己テスト。見本データ（作りものの値）でだけ動かす。本物のキーチェーンの値を画面に出さないため。
    /// ここでは項目の名前だけを扱う。値は見ないし、どこにも書かない。
    ///   secret-toggle: 押して表示し、もう一度押して隠す ／ secret-timeout: 表示したまま待ち、時間で隠れる ／ secret-leave: 表示したまま別の画面へ移る
    private func secretTest(_ name: String, tries: Int = 150, report: @escaping @MainActor (String?) -> Void) {
        let model = Model.shared
        guard model.demo else { return report("見本データのときだけ使えます") }
        guard model.catalog != nil, mainWindows > 0 else {
            if tries == 0 { return report("見本データかウィンドウの用意ができませんでした") }
            return after(0.2) { self.secretTest(name, tries: tries - 1, report: report) }
        }
        model.page = .settings
        after(2) {
            model.pressEye("atlassian")  // 見本では未登録の項目。押せないボタンと同じく、何も出ない
            self.after(1.5) {
                guard model.secretShown == nil else { return report("未登録の項目が表示されました") }
                model.pressEye("slack")
                self.waitSecret("slack", tries: 50) { shown in
                    guard shown else { return report("表示されませんでした") }
                    let start = Date()
                    _ = fputs("secret-shown: slack\n", stderr)
                    switch name {
                    case "secret-toggle":
                        model.pressEye("slack")
                        self.after(1) { report(model.secretShown == nil ? nil : "もう一度押しても隠れません") }
                    case "secret-leave":
                        model.page = .notices
                        self.after(1) { report(model.secretShown == nil ? nil : "設定画面を離れても隠れません") }
                    default:
                        self.waitSecret(nil, tries: 300) { hidden in  // 最長 60 秒
                            _ = fputs("secret-hidden-after: \(Int(Date().timeIntervalSince(start).rounded()))\n", stderr)
                            report(hidden ? nil : "時間がたっても隠れません")
                        }
                    }
                }
            }
        }
    }

    /// 設定の読み込みに失敗したときの設定画面の自己テスト。設定が出てから裏側を止め、同じ画面のまま読み直させる。
    ///   settings-load-failure: 失敗の画面のまま終える（この画面を CI が撮る） ／ settings-load-retry: 続けて「もう一度読み込む」を押す
    private func settingsTest(_ name: String, report: @escaping @MainActor (String?) -> Void) {
        let model = Model.shared
        func wait(_ what: String, tries: Int = 150, _ met: @escaping @MainActor () -> Bool, _ next: @escaping @MainActor () -> Void) {
            // 裏側を止める・動かし直す操作の前に、毎回見本かを確かめる
            guard model.demo else { return report(Self.demoOnly) }
            if met() { return next() }
            if tries == 0 { return report("\(what)が、時間内に確かめられませんでした") }
            after(0.2) { wait(what, tries: tries - 1, met, next) }
        }
        func shows(_ want: SettingsShown, savable: Bool) -> Bool {
            model.page == .settings && model.settingsShown == want && model.settingsSavable == savable && mainWindows > 0
        }
        func note() {
            _ = fputs("settings: \(model.settingsShown?.rawValue ?? "none") savable=\(model.settingsSavable)\n", stderr)
        }
        model.page = .settings
        wait("設定が出ること", { shows(.ready, savable: true) }) {
            note()
            model.stop(quietly: false)
            wait("裏側が止まること", { model.dead != nil }) {
                model.reread += 1
                wait("読み込めなかったと出ること", { shows(.failed, savable: false) }) {
                    note()
                    guard name == "settings-load-retry" else { return report(nil) }
                    model.retrySettings()
                    wait("もう一度読み込んだ設定が出ること", { shows(.ready, savable: true) }) {
                        note()
                        report(nil)
                    }
                }
            }
        }
    }

    private func waitSecret(_ want: String?, tries: Int, done: @escaping @MainActor (Bool) -> Void) {
        if Model.shared.secretShown == want { return done(true) }
        if tries == 0 { return done(false) }
        after(0.2) { self.waitSecret(want, tries: tries - 1, done: done) }
    }

    /// 改行のある文面を入れた「元の場所に返信する」と「Slack のチャンネルに投稿する」を並べた、新しいワークフロー。
    private func multiline(_ catalog: Catalog) -> Workflow {
        var w = catalog.blank
        w.name = "改行のある文面"
        w.steps = ["reply", "slack_post"].compactMap { key in
            guard var st = catalog.steps.first(where: { $0.key == key })?.blank else { return nil }
            st.text = "1行目\n\n3行目 {{from}}"
            st.channel = key == "slack_post" ? catalog.channels.first?.key ?? "" : ""
            return st
        }
        return w
    }

    /// 自動チェック用（--demo --edit ID）。保存してあるワークフローの編集画面を開いたままにし、出たことを標準エラーに1行書く。
    /// 画面を撮るための起動なので、開くだけにする。裏側には何も送らない（保存も削除もしない）。
    private func openEditor(_ edit: LaunchEdit, tries: Int = 150) {
        let model = Model.shared
        func report(_ ok: Bool, _ note: String) {
            _ = fputs("editor: \(ok ? "ok" : "ng") \(edit.id) \(note)\n", stderr)
        }
        // LaunchEdit が --demo を見ているが、呼び出し方が変わっても本物のデータでは動かないよう、ここでも確かめる
        guard model.demo else { return report(false, "見本データのときだけ使えます") }
        guard var catalog = model.catalog, !model.state.workflows.isEmpty, mainWindows > 0 else {
            if tries == 0 { return report(false, "見本データかウィンドウの用意ができませんでした") }
            return after(0.2) { self.openEditor(edit, tries: tries - 1) }
        }
        let before = model.state.workflows
        guard var w = before.first(where: { $0.id == edit.id }) else { return report(false, "その ID のワークフローはありません") }
        if edit.noPlaces {
            // 設定に受け取る場所を1つも入れていないときの見た目を撮るため。画面が持つ選択肢の写しを変えるだけで、設定は変えない
            for i in catalog.events.indices { catalog.events[i].places = [] }
            model.catalog = catalog
        }
        let places = catalog.events.first { $0.key == w.trigger.event }?.places ?? []
        if let place = edit.place {
            guard places.contains(where: { $0.key == place }) else { return report(false, "その場所は選択肢にありません") }
            // 選んだボタンと選んでいないボタンの違いを撮るため。編集中の写しを変えるだけで、保存はしない
            w.trigger.places = [place]
        }
        model.page = .flows
        model.editing = w
        waitEditor(edit.id, tries: 50) { shown in
            guard shown else { return report(false, "編集画面が出ていません") }
            if let event = edit.event {
                // 開いてから、画面のメニューで選ぶ。編集中の写しが変わるだけで、保存はしない
                self.pickEvent(event) { problem in
                    if let problem { report(false, problem) } else { settled() }
                }
            } else {
                settled()
            }
        }
        func settled() {
            // もし保存や削除が起きていれば、裏側から新しい状態が届く。それを待ってから見比べる
            self.after(3) {
                guard let open = model.editing else { return report(false, "編集画面が閉じました") }
                // 選択肢は、いま画面が持っているものを数える（途中で読み直されていれば、ここで分かる）
                let shown = model.catalog?.events.first { $0.key == open.trigger.event }?.places.count ?? -1
                report(true, "places=\(shown) chosen=\(open.trigger.places.count) hint=\(model.placeHintShown) widened=\(model.widenedShown) steps=\(open.steps.count) "
                    + "workflows=\(model.state.workflows.count) unchanged=\(model.state.workflows == before)")
            }
        }
    }

    private func waitEditor(_ id: String, tries: Int, done: @escaping @MainActor (Bool) -> Void) {
        if Model.shared.editorShown == id && mainWindows > 0 { return done(true) }
        if tries == 0 { return done(false) }
        after(0.2) { self.waitEditor(id, tries: tries - 1, done: done) }
    }

    private var mainWindows: Int {
        NSApplication.shared.windows.filter { $0.isVisible && $0.canBecomeMain }.count
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag { Model.shared.openMain?() }
        return true
    }

    func applicationWillTerminate(_ notification: Notification) { Model.shared.stop() }

    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter, willPresent notification: UNNotification,
        withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler([.banner, .sound])
    }

    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
        withCompletionHandler completionHandler: @escaping () -> Void) {
        let name = response.notification.request.content.userInfo["page"] as? String ?? ""
        DispatchQueue.main.async {
            MainActor.assumeIsolated { Model.shared.show(Page(rawValue: name) ?? .notices) }
            completionHandler()
        }
    }
}

@main
@MainActor
struct AndoonApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @StateObject private var model = Model.shared

    var body: some Scene {
        Window("Andoon", id: "main") {
            MainView().environmentObject(model)
        }
        .defaultSize(width: 1040, height: 760)
        .commands {
            CommandGroup(replacing: .appSettings) {
                Button("設定…") { model.show(.settings) }.keyboardShortcut(",")
            }
            CommandGroup(after: .toolbar) {
                Button("今すぐ読み直す") { model.send("now", NoArgs()) }.keyboardShortcut("r")
            }
        }
        MenuBarExtra {
            MenuContent().environmentObject(model)
        } label: {
            MenuLabel().environmentObject(model)
        }
    }
}

@MainActor
struct MenuLabel: View {
    @EnvironmentObject var model: Model
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        let count = model.review.count
        HStack {
            Image(systemName: model.state.paused ? "moon.zzz" : count > 0 ? "bell.badge" : "bell")
            if count > 0 { Text("\(count)") }
        }
        .accessibilityLabel("Andoon 確認待ち \(count)件")
        .onAppear { model.openMain = { openWindow(id: "main") } }
    }
}

@MainActor
struct MenuContent: View {
    @EnvironmentObject var model: Model

    var body: some View {
        Text(statusText(model))
        Divider()
        if !model.review.isEmpty {
            Button("確認待ち \(model.review.count)件") { model.show(.review) }
        }
        ForEach(model.state.notices.prefix(5)) { n in
            Button(n.title) { model.show(.notices) }
        }
        Button("開く") { model.show(.notices) }
        Divider()
        Button("今すぐ読み直す") { model.send("now", NoArgs()) }
        Button(model.state.paused ? "再開する" : "休止する") {
            model.send("pause", PauseArgs(on: !model.state.paused))
        }
        Divider()
        Button("Andoonを終了") { NSApplication.shared.terminate(nil) }
    }
}

@MainActor
func statusText(_ model: Model) -> String {
    let s = model.state
    if model.dead != nil { return "止まっています" }
    if s.paused { return "休止中" }
    if let run = model.active.first { return "実行中: \(run.wfName)" }
    if let busy = s.busy { return busy }
    if s.needsSetup { return "受け取る場所が未設定です" }
    if !s.scope.contains(where: { $0.name == "Slack" }) { return "出来事を待っています" }
    switch s.live {
    case "connected": return "出来事を待っています"
    case "connecting": return "Slack につないでいます"
    case "error": return "Slack につながりません"
    default: return "Slack は1時間ごとに確認しています"
    }
}

func hm(_ t: Double) -> String {
    Date(timeIntervalSince1970: t).formatted(date: .omitted, time: .shortened)
}

// MARK: - メイン画面

@MainActor
struct MainView: View {
    @EnvironmentObject var model: Model
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        NavigationSplitView {
            List(selection: $model.page) {
                ForEach(Page.allCases) { p in
                    Label(p.label, systemImage: p.symbol).badge(count(p)).tag(p)
                }
            }
            .navigationSplitViewColumnWidth(min: 200, ideal: 220, max: 280)
            .safeAreaInset(edge: .bottom) { StatusPanel() }
        } detail: {
            VStack(spacing: 0) {
                Banner()
                switch model.page ?? .notices {
                case .notices: NoticesPage()
                case .review: ReviewPage()
                case .flows: FlowsPage()
                case .runs: RunsPage()
                case .settings: SettingsPage()
                }
            }
            .navigationTitle((model.page ?? .notices).label)
        }
        .frame(minWidth: 800, minHeight: 500)
        .onAppear { model.openMain = { openWindow(id: "main") } }
    }

    private func count(_ p: Page) -> Int {
        switch p {
        case .review: return model.review.count
        case .notices: return model.state.notices.count
        default: return 0
        }
    }
}

@MainActor
struct Banner: View {
    @EnvironmentObject var model: Model

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let dead = model.dead {
                HStack {
                    Label(dead, systemImage: "exclamationmark.triangle").foregroundStyle(.red)
                    Spacer()
                    Button("動かし直す") { model.start(demo: model.demo) }
                }
            }
            if model.demo {
                HStack {
                    Text("見本データで動いています。15秒ほどで「障害」の投稿が届き、定型文の返信まで自動で進みます。")
                    Spacer()
                    Button("見本を終わる") { model.start() }
                }
            }
            if let m = model.message {
                HStack {
                    Text(m).foregroundStyle(.red).textSelection(.enabled)
                    Spacer()
                    Button("閉じる") { model.message = nil }
                }
            }
        }
        .padding(.horizontal, 24)
        .padding(.vertical, model.dead != nil || model.demo || model.message != nil ? 10 : 0)
        .background(Color.accentColor.opacity(0.10))
    }
}

@MainActor
struct StatusPanel: View {
    @EnvironmentObject var model: Model

    var body: some View {
        let s = model.state
        VStack(alignment: .leading, spacing: 8) {
            Divider()
            Text(statusText(model)).fixedSize(horizontal: false, vertical: true)
            if s.live == "error", let e = s.liveError { Text(e).foregroundStyle(.red) }
            ForEach(s.errors, id: \.self) { Text($0).foregroundStyle(.red) }
            ProgressView(value: min(s.spent.day, s.spent.dayCap), total: max(s.spent.dayCap, 0.01)) {
                Text("今日の費用 \(usd(s.spent.day)) / \(usd(s.spent.dayCap))")
            }
            Text("今月 \(usd(s.spent.month)) / \(usd(s.spent.monthCap))").foregroundStyle(.secondary)
            Button(s.paused ? "再開する" : "休止する") { model.send("pause", PauseArgs(on: !s.paused)) }
        }
        .font(.callout)
        .padding(14)
    }

    private func usd(_ v: Double) -> String { String(format: "$%.2f", v) }
}

@MainActor
struct Scroller<Content: View>: View {
    @ViewBuilder var content: Content

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) { content }
                .frame(maxWidth: 780, alignment: .leading)
                .padding(24)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

@MainActor
struct Card<Content: View>: View {
    var tinted = false
    @ViewBuilder var content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 8) { content }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(16)
            .background(tinted ? Color.accentColor.opacity(0.14) : Color(nsColor: .controlBackgroundColor))
            .clipShape(RoundedRectangle(cornerRadius: 10))
    }
}

@MainActor
struct OriginalLink: View {
    var url: String?

    var body: some View {
        if let url, url.hasPrefix("https://"), let u = URL(string: url) {
            Link("元の画面", destination: u)
        }
    }
}

@MainActor
struct NoticesPage: View {
    @EnvironmentObject var model: Model

    var body: some View {
        Scroller {
            if model.state.needsSetup && !model.demo {
                Card {
                    Text("受け取る場所を決めると動き始めます").font(.title3).bold()
                    Text("Slack のチャンネル、GitHub のリポジトリ、Jira のプロジェクトなどを設定してください。書いた場所以外の出来事は使いません。")
                    HStack {
                        Button("設定を開く") { model.page = .settings }.buttonStyle(.borderedProminent)
                        Button("見本で試す") { model.start(demo: true) }
                    }
                }
            }
            if model.state.notices.isEmpty {
                Text("今のところ、知らせることはありません。").foregroundStyle(.secondary)
            }
            ForEach(model.state.notices) { n in
                Card {
                    Text(verbatim: "\(n.wfName)　\(n.place)　\(hm(n.created))").font(.callout).foregroundStyle(.secondary)
                    Text(n.title).font(.headline).textSelection(.enabled)
                    if !n.text.isEmpty { Text(n.text).textSelection(.enabled) }
                    HStack {
                        Button("対応した") { model.send("notice", NoticeArgs(id: n.id)) }
                        OriginalLink(url: n.url)
                    }
                }
            }
        }
    }
}

@MainActor
struct ReviewPage: View {
    @EnvironmentObject var model: Model

    var body: some View {
        Scroller {
            if model.review.isEmpty {
                Text("確認するものはありません。").foregroundStyle(.secondary)
            }
            ForEach(model.review) { ReviewCard(run: $0) }
        }
    }
}

/// 外へ送る文面や Claude への依頼を書く、複数行の欄。最初から数行分の高さがあり、長くなったら欄の中でスクロールする。
/// 確認待ちと編集画面で同じ見た目にするため、1か所にまとめる。
@MainActor
struct MessageArea: View {
    var label: String
    @Binding var text: String

    var body: some View {
        TextEditor(text: $text)
            .font(.body)
            .frame(minHeight: 90, maxHeight: 300)
            .fixedSize(horizontal: false, vertical: true)
            // 右は詰める。スクロールバーが枠の内側に沿って出るようにするため
            .padding(.vertical, 6).padding(.leading, 6).padding(.trailing, 1)
            .background(Color(nsColor: .textBackgroundColor))
            .clipShape(RoundedRectangle(cornerRadius: 6))
            // カードも欄も白いので、枠がないとどこまでが欄か分からない。1行の欄（roundedBorder）に近い濃さの線で囲む。
            // システムの色なので、ダークでも見える
            .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(Color(nsColor: .tertiaryLabelColor), lineWidth: 1))
            .accessibilityLabel(label)
    }
}

/// 外への書き込みを実行する前の確認。内容は直してから実行できる。
@MainActor
struct ReviewCard: View {
    @EnvironmentObject var model: Model
    var run: Run

    private var text: Binding<String> {
        Binding(get: { model.drafts[run.id] ?? run.pending ?? "" }, set: { model.drafts[run.id] = $0 })
    }

    var body: some View {
        Card {
            Text(run.pendingLabel ?? "").font(.headline)
            Text(verbatim: "\(run.wfName)\(run.test ? "（試し実行）" : "")　\(run.title ?? "")")
                .font(.callout).foregroundStyle(.secondary)
            MessageArea(label: "内容: \(run.pendingLabel ?? "")", text: text)
            if let note = run.note { Text(note).font(.callout).foregroundStyle(.secondary) }
            if let error = run.error { Text(error).foregroundStyle(.red).textSelection(.enabled) }
            HStack {
                Button("実行する") { act("approve") }.buttonStyle(.borderedProminent)
                OriginalLink(url: run.url)
                Spacer()
                Button("取りやめる") { act("reject") }.buttonStyle(.borderless)
            }
        }
    }

    private func act(_ a: String) {
        let id = run.id
        model.send("run", RunArgs(id: id, act: a, text: a == "approve" ? text.wrappedValue : nil)) { r in
            if r.ok { model.drafts[id] = nil }
        }
    }
}

@MainActor
struct RunsPage: View {
    @EnvironmentObject var model: Model

    var body: some View {
        Scroller {
            if model.state.runs.isEmpty {
                Text("まだ実行はありません。").foregroundStyle(.secondary)
            }
            ForEach(model.state.runs) { run in
                Card {
                    HStack {
                        Text(verbatim: "\(hm(run.created))　\(run.wfName)\(run.test ? "（試し実行）" : "")").font(.headline)
                        Spacer()
                        Text(stateLabel(run.state)).foregroundStyle(run.state == "failed" ? Color.red : Color.primary)
                    }
                    if let title = run.title { Text(title).foregroundStyle(.secondary) }
                    ForEach(Array(run.trail.enumerated()), id: \.offset) { n, t in
                        Text(verbatim: "\(n + 1). \(t.label): \(t.note)").font(.callout).textSelection(.enabled)
                    }
                    if let note = run.note { Text(note).font(.callout).foregroundStyle(.secondary) }
                    if let error = run.error { Text(error).foregroundStyle(.red).textSelection(.enabled) }
                    if run.state == "failed" {
                        Button("もう一度") { model.send("run", RunArgs(id: run.id, act: "retry", text: nil)) }
                    }
                    if run.state == "waiting" { Button("確認待ちを開く") { model.page = .review } }
                    if run.state == "queued" {
                        Button("取りやめる") { model.send("run", RunArgs(id: run.id, act: "reject", text: nil)) }
                    }
                }
            }
            Text("受け取った出来事と動き").font(.headline).padding(.top, 10)
            ForEach(model.state.log) { l in
                HStack(alignment: .firstTextBaseline, spacing: 12) {
                    Text(hm(l.created)).monospacedDigit().foregroundStyle(.secondary)
                    Text(l.text).foregroundStyle(l.kind == "error" ? Color.red : Color.primary).textSelection(.enabled)
                }
            }
        }
    }

    private func stateLabel(_ s: String) -> String {
        switch s {
        case "queued": return "順番待ち"
        case "running", "sending": return "実行中"
        case "waiting": return "確認待ち"
        case "done": return "完了"
        case "stopped": return "途中で終了"
        case "cancelled": return "取りやめ"
        default: return "失敗"
        }
    }
}

// MARK: - ワークフロー

func isWrite(_ s: Step) -> Bool { ["reply", "slack_post", "jira_transition"].contains(s.type) }

func eventSymbol(_ key: String) -> String {
    switch key {
    case "slack.message": return "bubble.left"
    case "github.notification": return "arrow.triangle.pull"
    case "jira.updated": return "checklist"
    case "jira.due": return "calendar.badge.clock"
    case "confluence.mention": return "doc.text"
    case "manual": return "hand.tap"
    default: return "clock"
    }
}

func stepSymbol(_ key: String) -> String {
    switch key {
    case "claude": return "sparkles"
    case "notify": return "bell"
    case "reply": return "arrowshape.turn.up.left"
    case "slack_post": return "paperplane"
    default: return "arrow.left.arrow.right"
    }
}

/// きっかけと各ステップの中身を、短い言葉にする。
@MainActor
struct FlowWords {
    var catalog: Catalog?

    func event(_ key: String) -> String { catalog?.events.first { $0.key == key }?.label ?? key }
    func step(_ key: String) -> String { catalog?.steps.first { $0.key == key }?.label ?? key }

    func condition(_ t: Trigger) -> String {
        if t.event == "schedule" { return "勤務日の \(t.time)" }
        if t.event == "manual" { return "「実行」を押して、文章を入れたとき" }
        let kind = catalog?.events.first { $0.key == t.event }
        let name: ([Pair]?, String) -> String = { list, key in list?.first { $0.key == key }?.value ?? key }
        var parts: [String] = []
        if !t.when.isEmpty { parts.append(t.when.map { name(kind?.when, $0) }.joined(separator: "・")) }
        parts.append(t.places.isEmpty ? "設定したすべての場所" : t.places.map { name(kind?.places, $0) }.joined(separator: "・"))
        if !t.contains.isEmpty { parts.append("「\(t.contains.joined(separator: "」「"))」を含む") }
        return parts.joined(separator: "　／　")
    }

    func detail(_ s: Step) -> String {
        let how = s.confirm ? "確認してから実行" : "自動で実行"
        switch s.type {
        case "claude":
            let access = catalog?.access.first { $0.key == s.access }?.value ?? s.access
            return "\(s.model)　／　\(access)" + (s.connectors.isEmpty ? "" : "　／　コネクタ: \(s.connectors)")
        case "notify": return s.title.isEmpty ? String(s.text.prefix(40)) : s.title
        case "jira_transition": return "「\(s.status)」へ　／　\(how)"
        default: return "\(s.text.prefix(30))　／　\(how)"
        }
    }
}

/// ワークフローの流れを、上から下へ読める図にする。
@MainActor
struct FlowDiagram: View {
    var w: Workflow
    var words: FlowWords

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            row(symbol: eventSymbol(w.trigger.event), badge: "開始", title: words.event(w.trigger.event),
                detail: words.condition(w.trigger), auto: false)
            ForEach(Array(w.steps.enumerated()), id: \.offset) { n, s in
                Image(systemName: "arrow.down").foregroundStyle(.secondary).padding(.leading, 22)
                    .accessibilityLabel("次に")
                row(symbol: stepSymbol(s.type), badge: "\(n + 1)", title: words.step(s.type),
                    detail: words.detail(s), auto: isWrite(s) && !s.confirm)
            }
        }
    }

    private func row(symbol: String, badge: String, title: String, detail: String, auto: Bool) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Text(badge).font(.callout).bold().monospacedDigit().frame(width: 34, alignment: .leading)
            Image(systemName: symbol).frame(width: 22)
            Text(title).bold()
            Text(detail).foregroundStyle(auto ? Color.orange : Color.secondary)
        }
        .padding(.vertical, 6)
        .padding(.horizontal, 10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color(nsColor: .textBackgroundColor))
        .clipShape(RoundedRectangle(cornerRadius: 8))
    }
}

/// 中身があるときだけ出す画面に、Optional の状態を渡すための Binding。
/// Binding($optional) の強制アンラップは使わない。nil にした直後、画面が消える前の再描画で nil を読んで落ちるため。
@MainActor
func present<T>(_ source: Binding<T?>, or fallback: T) -> Binding<T> {
    Binding(get: { source.wrappedValue ?? fallback },
            // 閉じたあとに遅れて届いた書き込みで、画面を開き直さない
            set: { if source.wrappedValue != nil { source.wrappedValue = $0 } })
}

@MainActor
struct FlowsPage: View {
    @EnvironmentObject var model: Model

    var body: some View {
        if let editing = model.editing, let catalog = model.catalog {
            FlowEditor(w: present($model.editing, or: editing), catalog: catalog)
                .onAppear { model.editorShown = editing.id }
        } else {
            list
        }
    }

    /// 開いたあとにワークフローが消えた・きっかけが変わったときは、入力欄が出ないので、開いていないものとして扱う
    private var startOpen: Bool {
        model.state.workflows.contains { $0.id == model.starting?.id && $0.trigger.event == "manual" }
    }

    private var startPanel: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("始めるときの文章（文面の {{body}} に入ります）")
            MessageArea(label: "始めるときの文章", text: Binding(
                get: { model.starting?.text ?? "" }, set: { model.starting?.text = $0 }))
            HStack {
                Button("始める") { model.pressStart() }.buttonStyle(.borderedProminent)
                    .disabled(model.starting?.ready != true)
                Button("やめる") { model.starting = nil }.disabled(model.starting?.sending == true)
                if let start = model.starting {
                    Text(start.countNote).monospacedDigit().foregroundStyle(start.over > 0 ? Color.red : Color.secondary)
                }
            }
        }
    }

    private var list: some View {
        let words = FlowWords(catalog: model.catalog)
        return Scroller {
            HStack {
                Text("出来事が起きたときに何をするかを、上から順に決めます。").foregroundStyle(.secondary)
                Spacer()
                Button("新しく作る") { model.editing = model.catalog?.blank }.buttonStyle(.borderedProminent)
            }
            ForEach(model.state.workflows) { w in
                Card {
                    HStack {
                        Toggle(w.name, isOn: Binding(get: { w.enabled },
                                                     set: { model.send("wf_toggle", FlowIdArgs(id: w.id, on: $0)) }))
                            .font(.headline)
                        if !w.enabled { Text("停止中").foregroundStyle(.secondary) }
                        Spacer()
                        if w.trigger.event == "manual" {
                            Button("実行") { model.openStart(w.id) }
                                .disabled(!w.enabled || startOpen || model.catalog == nil)  // 書きかけの文章を、別の「実行」で消さない
                        }
                        Button("試す") {
                            model.send("wf_test", FlowIdArgs(id: w.id, on: nil))
                            model.page = .runs
                        }
                        Button("編集") { model.editing = w }
                    }
                    if startOpen, model.starting?.id == w.id { startPanel }
                    FlowDiagram(w: w, words: words)
                }
            }
            Text("ひな形から作る").font(.headline).padding(.top, 10)
            ForEach(model.templates) { t in
                Card {
                    HStack {
                        Text(t.name).font(.headline)
                        Spacer()
                        Button("これを元に作る") {
                            var copy = t
                            copy.id = ""
                            copy.enabled = true
                            model.editing = copy
                        }
                    }
                    FlowDiagram(w: t, words: words)
                }
            }
        }
        .onAppear { model.loadMeta() }
    }
}

/// 開始のきっかけ → ステップ1 → ステップ2 … を、上から順に組む画面。
@MainActor
struct FlowEditor: View {
    @EnvironmentObject var model: Model
    @Binding var w: Workflow
    var catalog: Catalog
    @State private var words = ""
    @State private var widened = Narrow.Widened()
    /// 自動チェックが、画面からこの欄を探すのにも使う
    static let wordsLabel = "この言葉を含むときだけ（、区切り。空ならすべて）"

    private var event: Catalog.EventKind? { catalog.events.first { $0.key == w.trigger.event } }

    var body: some View {
        VStack(spacing: 0) {
            Scroller {
                TextField("ワークフローの名前", text: $w.name).font(.title3).textFieldStyle(.roundedBorder)
                Toggle("有効にする", isOn: $w.enabled)
                triggerCard
                ForEach(w.steps.indices, id: \.self) { i in
                    arrow
                    stepCard(i)
                }
                arrow
                addCard
                Card {
                    Text("動き方").font(.headline)
                    // 自分で始めるものは、いつでもすぐ動くので、選ぶことがない
                    if w.trigger.event != "manual" { Toggle("勤務時間外も動かす", isOn: $w.always) }
                    Stepper("1時間に\(w.maxPerHour)回まで（暴走を防ぐ上限）", value: $w.maxPerHour, in: 1...120)
                }
                Text(verbatim: "文面に差し込める言葉:　" + catalog.vars.filter { event?.vars.contains($0.key) ?? true }.map { "{{\($0.key)}} \($0.value)" }.joined(separator: "　"))
                    .font(.callout).foregroundStyle(.secondary).textSelection(.enabled)
            }
            Divider()
            HStack {
                if !w.id.isEmpty {
                    Button("削除") {
                        model.send("wf_delete", FlowIdArgs(id: w.id, on: nil))
                        model.editing = nil
                    }
                }
                Spacer()
                Button("やめる") { model.editing = nil }
                Button("保存して試す") { save(test: true) }
                Button("保存") { save(test: false) }.buttonStyle(.borderedProminent).keyboardShortcut("s")
            }
            .padding(14)
        }
        .onAppear { words = Narrow.text(of: w.trigger.contains) }
    }

    private var arrow: some View {
        Image(systemName: "arrow.down").font(.title3).foregroundStyle(.secondary)
            .frame(maxWidth: .infinity, alignment: .center).accessibilityLabel("次に")
    }

    /// 「この言葉を含むときだけ」の欄。別の画面へ移ると編集画面は作り直され、words は捨てられるので、入れるたびに下書きへ写す。
    /// 欄に見せるのは、入れたままの文字（words）。区切り直した下書きから作り直すと、入力の途中の区切りや空白が消えるため
    private var typedWords: Binding<String> {
        Binding(get: { words }, set: {
            words = $0
            w.trigger.contains = Narrow.words(in: $0)
        })
    }

    private func save(test: Bool) {
        var out = w
        out.trigger.contains = Narrow.words(in: words)
        model.saveFlow(out, thenTest: test)
    }

    private var triggerCard: some View {
        Card(tinted: true) {
            HStack {
                Image(systemName: eventSymbol(w.trigger.event))
                Text("開始のきっかけ").font(.headline)
            }
            Picker("何が起きたら", selection: eventChoice) {
                ForEach(catalog.events, id: \.key) { Text($0.label).tag($0.key) }
            }
            if w.trigger.event == "schedule" {
                TextField("時刻（勤務日のみ）", text: $w.trigger.time, prompt: Text("09:00")).textFieldStyle(.roundedBorder)
            } else if w.trigger.event == "manual" {
                Text("保存すると、一覧に「実行」が出ます。押して文章を入れると、すぐ始まります。"
                     + "文章は資料として渡すので、Claude に何をさせるかは「Claude への依頼」に書いてください。")
                    .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            } else {
                if let places = event?.places, !places.isEmpty {
                    choices("場所", all: Narrow.allPlaces(w.trigger.event), places, \.places, \.places)
                } else if let hint = Narrow.placeHint(w.trigger.event) {
                    placeHint(hint)
                }
                if let kinds = event?.when, !kinds.isEmpty {
                    choices("種類", all: Narrow.allKinds(w.trigger.event), kinds, \.when, \.when)
                }
                TextField(Self.wordsLabel, text: typedWords).textFieldStyle(.roundedBorder)
            }
        }
    }

    /// 先頭の「すべて」と、個別の選択肢を並べる。「すべて」は、何も選んでいないときに選ばれて見える（定義には値を足さない）。
    private func choices(_ title: String, all: String, _ items: [Pair], _ path: WritableKeyPath<Trigger, [String]>,
                         _ mark: WritableKeyPath<Narrow.Widened, Bool>) -> some View {
        VStack(alignment: .leading) {
            Text(title)
            // 選択肢が多くて1行に収まらないときは、「すべて」だけを上の行に分ける
            ViewThatFits(in: .horizontal) {
                HStack {
                    allChoice(all, path, mark)
                    itemChoices(items, path, mark)
                }
                VStack(alignment: .leading) {
                    allChoice(all, path, mark)
                    HStack { itemChoices(items, path, mark) }
                }
            }
            if widened[keyPath: mark] { widenedNote(all) }
        }
    }

    /// 対象が黙って広がらないよう、切り替えで「すべて」になったことを、その欄のすぐ下に出す
    private func widenedNote(_ all: String) -> some View {
        Label(Narrow.widenedNote(all), systemImage: "exclamationmark.triangle")
            .font(.callout).fixedSize(horizontal: false, vertical: true)
            .onAppear { model.widenedShown = true }
    }

    private var eventChoice: Binding<String> {
        Binding(get: { w.trigger.event }, set: { key in
            guard key != w.trigger.event, let kind = catalog.events.first(where: { $0.key == key }) else { return }
            let next = Narrow.switched(w.trigger, to: kind, widened: widened)
            w.trigger = next.trigger
            widened = next.widened
        })
    }

    private func allChoice(_ label: String, _ path: WritableKeyPath<Trigger, [String]>,
                           _ mark: WritableKeyPath<Narrow.Widened, Bool>) -> some View {
        Toggle(label, isOn: Binding(
            get: { Narrow.isAll(w.trigger[keyPath: path]) },
            // 選ばれているときに押しても、外れない（外すには、個別の選択肢を選ぶ）
            set: { _ in
                var t = w.trigger
                t[keyPath: path] = Narrow.pickAll(t[keyPath: path])
                w.trigger = t
                widened[keyPath: mark] = false  // 自分で選び直したので、知らせは要らない
            })).toggleStyle(.button)
    }

    private func itemChoices(_ items: [Pair], _ path: WritableKeyPath<Trigger, [String]>,
                             _ mark: WritableKeyPath<Narrow.Widened, Bool>) -> some View {
        ForEach(items, id: \.key) { item in
            Toggle(item.value, isOn: Binding(
                get: { w.trigger[keyPath: path].contains(item.key) },
                set: { on in
                    var t = w.trigger
                    t[keyPath: path] = Narrow.pick(t[keyPath: path], item.key, on: on)
                    w.trigger = t
                    widened[keyPath: mark] = false
                })).toggleStyle(.button)
        }
    }

    /// 設定に受け取る場所が1つもないとき。ボタンが1つも出ないと、場所で絞り込めること自体に気づけないため
    private func placeHint(_ hint: String) -> some View {
        VStack(alignment: .leading) {
            Text("場所")
            HStack {
                Text(hint).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                Button("設定を開く") { model.page = .settings }  // 編集中の内容は残したまま移る
            }
            if widened.places { widenedNote(Narrow.allPlaces(w.trigger.event)) }
        }
        .onAppear { model.placeHintShown = true }
    }

    // 行を外した直後に古い行番号で読まれても落ちないようにする
    private func f<T>(_ i: Int, _ path: WritableKeyPath<Step, T>, _ fallback: T) -> Binding<T> {
        Binding(get: { w.steps.indices.contains(i) ? w.steps[i][keyPath: path] : fallback },
                set: { if w.steps.indices.contains(i) { w.steps[i][keyPath: path] = $0 } })
    }

    private func stepCard(_ i: Int) -> some View {
        let type = w.steps.indices.contains(i) ? w.steps[i].type : ""
        let label = catalog.steps.first { $0.key == type }?.label ?? type
        return Card {
            HStack {
                Text("\(i + 1)").font(.headline).monospacedDigit()
                Image(systemName: stepSymbol(type))
                Text(label).font(.headline)
                Spacer()
                Button("上へ") { move(i, -1) }.disabled(i == 0)
                Button("下へ") { move(i, 1) }.disabled(i >= w.steps.count - 1)
                Button("外す") { if w.steps.indices.contains(i) { w.steps.remove(at: i) } }
            }
            if type == "claude" { claudeFields(i) }
            if type == "notify" {
                TextField("題名", text: f(i, \.title, "")).textFieldStyle(.roundedBorder)
                TextField("本文", text: f(i, \.text, ""), axis: .vertical).textFieldStyle(.roundedBorder)
                Toggle("Mac の通知も出す", isOn: f(i, \.alert, true))
            }
            if type == "reply" { messageField(i) }
            if type == "slack_post" {
                Picker("投稿先", selection: f(i, \.channel, "")) {
                    Text("選んでください").tag("")
                    ForEach(catalog.channels, id: \.key) { Text($0.value).tag($0.key) }
                }
                messageField(i)
            }
            if type == "jira_transition" {
                TextField("変更後の状態名", text: f(i, \.status, ""), prompt: Text("例: 進行中")).textFieldStyle(.roundedBorder)
            }
            if ["reply", "slack_post", "jira_transition"].contains(type) {
                Toggle("実行前に確認する（オフにすると自動で実行）", isOn: f(i, \.confirm, true))
            }
        }
    }

    // 複数行の欄には入力例を出せないので、何を書く欄かを上に書く
    private func messageField(_ i: Int) -> some View {
        areaField("送る文面", f(i, \.text, ""))
    }

    private func areaField(_ title: String, _ text: Binding<String>) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("\(title)（改行できます）")
            MessageArea(label: title, text: text)
        }
    }

    private func claudeFields(_ i: Int) -> some View {
        let access = f(i, \.access, "text")
        let chosen = f(i, \.model, "haiku")
        let models = ["haiku", "sonnet", "opus"] + (["haiku", "sonnet", "opus"].contains(chosen.wrappedValue) ? [] : [chosen.wrappedValue])
        return Group {
            // 1行の欄では長い依頼文が右端で切れて読めないので、文面と同じ複数行の欄にする
            areaField("Claude への依頼", f(i, \.prompt, ""))
            Picker("モデル", selection: chosen) {
                ForEach(models, id: \.self) { Text($0).tag($0) }
            }
            Picker("権限", selection: access) {
                ForEach(catalog.access, id: \.key) { Text($0.value).tag($0.key) }
            }
            if access.wrappedValue != "text" {
                Picker("フォルダ", selection: f(i, \.folder, "")) {
                    Text("選んでください").tag("")
                    ForEach(catalog.folders, id: \.self) { Text($0).tag($0) }
                }
            }
            TextField("使わせるコネクタ（空なら使わせない）", text: f(i, \.connectors, ""),
                      prompt: Text("Claude Code の /mcp に出る名前を、区切りで")).textFieldStyle(.roundedBorder)
            if access.wrappedValue == "edit" || !f(i, \.connectors, "").wrappedValue.isEmpty {
                Text("届いた文章に細工があると、Claude がこの権限で意図しない操作をするおそれがあります。信頼できる場所の出来事にだけ使ってください。")
                    .font(.callout).foregroundStyle(.red)
            }
            Toggle("Claude が「対応は不要」と判断したら、ここで止める", isOn: f(i, \.stopIfUnneeded, false))
        }
    }

    private func move(_ i: Int, _ by: Int) {
        guard w.steps.indices.contains(i), w.steps.indices.contains(i + by) else { return }
        w.steps.swapAt(i, i + by)
    }

    private var addCard: some View {
        Card {
            Text("ステップを追加").font(.headline)
            HStack {
                ForEach(catalog.steps.filter { event?.steps.contains($0.key) ?? true }, id: \.key) { kind in
                    Button("＋ " + kind.label) { w.steps.append(kind.blank) }
                }
            }
        }
    }
}

// MARK: - 設定

/// 設定画面で一時的に表示しているトークン。
private struct Peek: Equatable {
    var name: String
    var value: String
}

struct EyePress: Equatable {
    var name: String
    var n: Int
}

enum SettingsShown: String { case loading, failed, ready }

@MainActor
struct SettingsPage: View {
    @EnvironmentObject var model: Model
    @State private var loaded = LoadedSettings()
    @State private var saved: [String: Bool] = [:]
    @State private var secrets: [String: String] = [:]
    /// 目のボタンで表示している値。この画面の中だけで持ち、隠すときに捨てる。Model にも、裏側の状態にも置かない
    @State private var peek: Peek?
    /// 表示と隠すたびに進める番号。遅れて届いた返事や、前の表示のための時間切れを見分ける
    @State private var turn = 0
    @State private var onScreen = false
    @State private var projects = ""
    @State private var spaces = ""
    @State private var repos = ""
    @State private var checks: [Check] = []
    @State private var working = false
    @State private var login = SMAppService.mainApp.status == .enabled

    var body: some View {
        VStack(spacing: 0) {
            if let config = loaded.config {
                form(present($loaded.config, or: config)).onAppear { model.settingsShown = .ready }
            } else if let why = loaded.error {
                failure(why).onAppear { model.settingsShown = .failed }
                Spacer()
            } else {
                Text("読み込んでいます").padding(24).onAppear { model.settingsShown = .loading }
                Spacer()
            }
            Divider()
            HStack {
                if working { ProgressView().controlSize(.small) }
                Spacer()
                Button("Claude を試しに呼ぶ") { check("claude_test") }
                Button("接続を確認") { check() }
                Button("保存") { save() }.buttonStyle(.borderedProminent).keyboardShortcut("s")
            }
            .disabled(!usable)
            .padding(14)
        }
        .onChange(of: usable) { on in model.settingsSavable = on }
        .onAppear {
            onScreen = true
            load()
        }
        .onDisappear {
            onScreen = false
            hide()
            model.settingsShown = nil
            model.settingsSavable = false
        }
        .onChange(of: model.launch) { _ in
            working = false  // 前の裏側に頼んだ操作の返事は、もう来ない
            if loaded.needsReload(demo: model.demo) { load() }
        }
        .onChange(of: model.reread) { _ in load() }
        .onChange(of: model.cover) { _ in hide() }
        // 自動チェック用。見本データ（作りものの値）のときだけ受け付ける
        .onChange(of: model.eye) { press in if let press, model.demo { toggle(press.name) } }
    }

    /// 下のボタン（保存、接続の確認）を押せるか。設定を読めていない間は押せない
    private var usable: Bool { !working && loaded.config != nil }

    private func failure(_ why: String) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Label("設定を読み込めませんでした", systemImage: "exclamationmark.triangle").font(.headline)
            Text(why).foregroundStyle(.red).textSelection(.enabled)
            Text("読み込めるまで、ここからは保存できません。保存してある設定は、そのまま残っています。").foregroundStyle(.secondary)
            Button("もう一度読み込む") { model.retrySettings() }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(24)
    }

    private func form(_ c: Binding<Config>) -> some View {
        Form {
            if !checks.isEmpty {
                Section("接続の確認") {
                    ForEach(checks, id: \.text) { x in
                        Label(x.text, systemImage: x.ok ? "checkmark.circle" : "xmark.circle")
                            .foregroundStyle(x.ok ? Color.primary : Color.red)
                    }
                }
            }
            slackSection(c)
            githubSection(c)
            atlassianSection(c)
            timeSection(c)
            claudeSection(c)
            folderSection(c)
        }
        .formStyle(.grouped)
    }

    private func slackSection(_ c: Binding<Config>) -> some View {
        Section("Slack") {
            secret("User OAuth Token（xoxp-）", "slack")
            secret("App-Level Token（xapp-）", "slack_app")
            Text("受け取るチャンネル")
            pairs(c.slack.channels, key: "C0123ABCD", value: "表示名")
        }
    }

    private func githubSection(_ c: Binding<Config>) -> some View {
        Section("GitHub") {
            secret("Personal access token（classic、ghp_）", "github")
            TextField("受け取るリポジトリ（、区切り）", text: $repos, prompt: Text("会社名/リポジトリ名"))
        }
    }

    private func atlassianSection(_ c: Binding<Config>) -> some View {
        Section("Jira・Confluence") {
            TextField("サイト", text: c.atlassian.site, prompt: Text("https://会社名.atlassian.net"))
            TextField("ログイン用メール", text: c.atlassian.email)
            secret("API トークン", "atlassian")
            TextField("Jira のプロジェクトキー（、区切り）", text: $projects)
            TextField("Confluence のスペースキー（、区切り）", text: $spaces)
            Stepper("期限の\(c.wrappedValue.atlassian.dueWithinDays)日前から出来事にする", value: c.atlassian.dueWithinDays, in: 0...14)
        }
    }

    private func timeSection(_ c: Binding<Config>) -> some View {
        Section("動く時間") {
            TextField("開始", text: c.workHours[0])
            TextField("終了", text: c.workHours[1])
            HStack {
                Text("曜日")
                Spacer()
                ForEach(Array(["月", "火", "水", "木", "金", "土", "日"].enumerated()), id: \.offset) { i, name in
                    Toggle(name, isOn: Binding(
                        get: { c.wrappedValue.workdays.contains(i) },
                        set: { on in
                            c.wrappedValue.workdays.removeAll { $0 == i }
                            if on { c.wrappedValue.workdays.append(i) }
                        })).toggleStyle(.button)
                }
            }
            Toggle("電源につないでいる間は、Mac をスリープさせない", isOn: c.keepAwake)
            Text("画面は消えますが、裏で動き続けます。バッテリー駆動中と、電源を切ったときは動きません。")
                .font(.callout).foregroundStyle(.secondary)
            Toggle("Mac の通知を出す", isOn: c.notify)
            Toggle("ログイン時に起動する", isOn: Binding(get: { login }, set: { setLogin($0) }))
            Stepper("本文を\(c.wrappedValue.retentionDays)日で消す", value: c.retentionDays, in: 1...90)
        }
    }

    private func claudeSection(_ c: Binding<Config>) -> some View {
        Section("Claude と費用（ドル、目安額）") {
            TextField("あなたの役割", text: c.aboutMe, prompt: Text("例: 決済チームの開発リーダー"), axis: .vertical)
            TextField("1日の上限", value: c.budget.dailyUsd, format: .number)
            TextField("1か月の上限", value: c.budget.monthlyUsd, format: .number)
            TextField("1回の上限（文字を読むだけ）", value: c.budget.callUsd, format: .number)
            TextField("1回の上限（フォルダやコネクタを使う）", value: c.budget.toolCallUsd, format: .number)
            TextField("claude の場所", text: c.claudePath)
        }
    }

    private func folderSection(_ c: Binding<Config>) -> some View {
        Section("Claude に使わせてよいフォルダ") {
            pairs(c.workFolders, key: "名前", value: "場所")
            Button("フォルダを選んで追加…") { chooseFolder(c.workFolders) }
        }
    }

    /// 入力欄は、従来どおり「変えるときだけ入力」。表示した値は入力欄には入れない（表示しただけで保存し直されないように）。
    @ViewBuilder
    private func secret(_ label: String, _ name: String) -> some View {
        let open = peek?.name == name
        let known = saved[name] == true
        let tip: String = open ? "隠す" : known ? "登録済みの値を、\(Self.peekSeconds)秒だけ表示する" : "未登録なので、表示するものがありません"
        let spoken: String = open ? "\(label)を隠す" : "\(label)を表示する"
        HStack {
            SecureField(label, text: Binding(get: { secrets[name] ?? "" }, set: { secrets[name] = $0 }),
                        prompt: Text(known ? "登録済み（変えるときだけ入力）" : "未登録"))
            Button { toggle(name) } label: { Image(systemName: open ? "eye.slash" : "eye") }
                .buttonStyle(.borderless)
                .disabled(!known)
                .help(tip)
                .accessibilityLabel(spoken)
        }
        if open, let shown = peek?.value {
            VStack(alignment: .leading, spacing: 4) {
                Text(verbatim: shown).font(.system(.body, design: .monospaced))
                    .fixedSize(horizontal: false, vertical: true)
                Text("\(Self.peekSeconds)秒たつか、この画面を離れると隠れます。画面を共有・収録している間は、相手にも写ります。")
                    .font(.callout).foregroundStyle(.secondary)
            }
        }
    }

    private static let peekSeconds = 30

    /// 目のボタン。表示中の項目なら隠し、そうでなければ、その項目だけを表示する（同時に見せるのは1つ）。
    private func toggle(_ name: String) {
        let wasOpen = peek?.name == name
        hide()
        guard !wasOpen, saved[name] == true else { return }
        let mine = turn
        model.send("secret_show", SecretArgs(name: name)) { r in
            // 待っている間に隠す操作があった（番号が進んだ）か、画面を離れていたら、届いた値は使わずに捨てる
            guard r.ok, let value = r.value, !value.isEmpty, mine == turn, onScreen else { return }
            peek = Peek(name: name, value: value)
            model.secretShown = name
            DispatchQueue.main.asyncAfter(deadline: .now() + Double(Self.peekSeconds)) {
                MainActor.assumeIsolated { if mine == turn { hide() } }
            }
        }
    }

    private func hide() {
        turn += 1
        peek = nil
        model.secretShown = nil
    }

    private func pairs(_ rows: Binding<[Pair]>, key: String, value: String) -> some View {
        VStack(alignment: .leading) {
            ForEach(rows.wrappedValue.indices, id: \.self) { i in
                HStack {
                    TextField(key, text: cell(rows, i, \.key), prompt: Text(key)).labelsHidden()
                    TextField(value, text: cell(rows, i, \.value), prompt: Text(value)).labelsHidden()
                    Button("外す") { if rows.wrappedValue.indices.contains(i) { rows.wrappedValue.remove(at: i) } }
                }
            }
            Button("行を追加") { rows.wrappedValue.append(Pair()) }
        }
    }

    private func cell(_ rows: Binding<[Pair]>, _ i: Int, _ path: WritableKeyPath<Pair, String>) -> Binding<String> {
        Binding(
            get: { rows.wrappedValue.indices.contains(i) ? rows.wrappedValue[i][keyPath: path] : "" },
            set: { if rows.wrappedValue.indices.contains(i) { rows.wrappedValue[i][keyPath: path] = $0 } })
    }

    private func split(_ s: String) -> [String] {
        s.components(separatedBy: CharacterSet(charactersIn: ",、\n"))
            .map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
    }

    private func load() {
        checks = []
        saved = [:]
        secrets = [:]
        hide()
        let mine = loaded.begin()
        model.send("config_get", NoArgs()) { r in
            guard loaded.finish(mine, r), let c = loaded.config else {
                if loaded.error != nil { model.message = nil }  // 同じ理由を、画面の中に出している
                return
            }
            saved = r.saved ?? [:]
            projects = c.atlassian.jiraProjects.joined(separator: "、")
            spaces = c.atlassian.confluenceSpaces.joined(separator: "、")
            repos = c.github.repos.joined(separator: "、")
        }
    }

    private func save() {
        guard var c = loaded.config else { return }
        c.atlassian.jiraProjects = split(projects)
        c.atlassian.confluenceSpaces = split(spaces)
        c.github.repos = split(repos)
        working = true
        model.send("config_save", SaveArgs(config: c, secrets: secrets, demo: loaded.demo)) { r in
            working = false
            if r.ok {
                load()
                check()
                model.loadMeta()
            }
        }
    }

    private func check(_ op: String = "check") {
        working = true
        model.send(op, NoArgs()) { r in
            working = false
            checks = r.checks ?? []
        }
    }

    private func setLogin(_ on: Bool) {
        do {
            if on { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() }
        } catch {
            model.message = "ログイン時の起動を変更できません: \(error.localizedDescription)"
        }
        login = SMAppService.mainApp.status == .enabled
    }

    private func chooseFolder(_ rows: Binding<[Pair]>) {
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        if panel.runModal() == .OK, let url = panel.url {
            rows.wrappedValue.append(Pair(key: url.lastPathComponent, value: url.path))
        }
    }
}
