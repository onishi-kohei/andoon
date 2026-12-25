import Foundation
setvbuf(stdout, nil, _IONBF, 0)
// 編集画面を開く起動引数は、見本データ（--demo）のときだけ効く。本物のデータでは読まない
guard LaunchEdit(["Andoon", "--edit", "t-slack-mention", "--edit-place", "C1"]) == nil,
      LaunchEdit(["Andoon", "--demo", "--edit"]) == nil, LaunchEdit(["Andoon", "--demo"]) == nil,
      let e1 = LaunchEdit(["Andoon", "--demo", "--edit", "t-slack-mention", "--edit-place", "C1"]), e1.id == "t-slack-mention", e1.place == "C1",
      let e2 = LaunchEdit(["Andoon", "--demo", "--edit", "t-slack-canned"]), e2.id == "t-slack-canned", e2.place == nil
else { print("NG: 起動引数 --edit の読み方が違います"); exit(3) }
guard !e1.noPlaces, LaunchEdit(["Andoon", "--edit", "t-slack-mention", "--edit-no-places"]) == nil,
      let e3 = LaunchEdit(["Andoon", "--demo", "--edit", "t-slack-mention", "--edit-no-places"]), e3.noPlaces, e3.place == nil
else { print("NG: 起動引数 --edit-no-places の読み方が違います"); exit(3) }
guard e1.event == nil, LaunchEdit(["Andoon", "--edit", "t-slack-mention", "--edit-switch", "jira.due"]) == nil,
      LaunchEdit(["Andoon", "--demo", "--edit", "t-slack-mention", "--edit-switch", "jira.due"])?.event == "jira.due"
else { print("NG: 起動引数 --edit-switch の読み方が違います"); exit(3) }
// 編集画面の「すべて」は、定義では「何も選んでいない」こと。ほかの選択と同時には選ばれない
guard Narrow.isAll([]), !Narrow.isAll(["mention"]), Narrow.pickAll(["mention", "thread"]) == [], Narrow.pickAll([]) == [],
      Narrow.pick([], "thread", on: true) == ["thread"], !Narrow.isAll(Narrow.pick([], "thread", on: true)),
      Narrow.pick(["mention", "thread"], "mention", on: false) == ["thread"],
      Narrow.pick(["mention"], "mention", on: true) == ["mention"],
      Narrow.isAll(Narrow.pick(["mention"], "mention", on: false))
else { print("NG: 「すべて」と個別の選択の切り替えが違います"); exit(3) }
// きっかけを切り替えると、新しい選択肢にない場所と種類だけが外れる。含む言葉と時刻は変わらない
func kind(_ key: String, when: [String], places: [String]) -> Catalog.EventKind {
  .init(key: key, label: key, when: when.map { Pair(key: $0, value: $0) }, places: places.map { Pair(key: $0, value: $0) }, steps: []) }
let slack = Trigger(event: "slack.message", places: ["C1"], when: ["mention", "thread"], contains: ["障害"], time: "08:30")
let github = kind("github.notification", when: ["review_requested", "mention"], places: ["acme/api"])
let due = kind("jira.due", when: ["soon", "due"], places: ["PAY", "OPS"]), clock = kind("schedule", when: [], places: [])
let toGitHub = Narrow.switched(slack, to: github, widened: .init())
guard toGitHub.trigger == Trigger(event: "github.notification", places: [], when: ["mention"], contains: ["障害"], time: "08:30"),
      toGitHub.widened == .init(places: true, when: false)
else { print("NG: きっかけを切り替えたときの、場所と種類の外し方が違います"); exit(3) }
// 同じサービスの中では、続けて選べる場所を残す。設定から外れた場所だけが外れ、1つでも残れば「すべて」にはならない
let jira = Trigger(event: "jira.updated", places: ["PAY", "OLD"], when: [], contains: [], time: "09:00")
let toDue = Narrow.switched(jira, to: due, widened: .init())
guard toDue.trigger.places == ["PAY"], toDue.widened == .init(),
      // もともと「すべて」なら、切り替えても広がっていない
      Narrow.switched(Trigger(event: "slack.message", places: [], when: [], contains: [], time: "09:00"), to: github, widened: .init()).widened == .init()
else { print("NG: 切り替えても有効な場所まで外れたか、広がっていないのに広がった扱いです"); exit(3) }
// 場所のないきっかけを通っても、選び直すまでは「すべて」になったことを覚えている
let viaClock = Narrow.switched(slack, to: clock, widened: .init())
guard viaClock.trigger.places == [], viaClock.trigger.when == [],
      Narrow.switched(viaClock.trigger, to: github, widened: viaClock.widened).widened == .init(places: true, when: true),
      Narrow.widenedNote(Narrow.allPlaces("github.notification")).contains("「設定したすべてのリポジトリ」が対象")
else { print("NG: 続けて切り替えたときに、「すべて」になったことを忘れています"); exit(3) }
// 「この言葉を含むときだけ」の区切り方。、と , と改行で区切り、言葉の前後の空白と空の言葉は捨て、言葉の中の空白は残す
guard Narrow.words(in: "障害、 本番 ,至急\n復旧 済み") == ["障害", "本番", "至急", "復旧 済み"],
      Narrow.words(in: "") == [], Narrow.words(in: " 、,\n　") == [], Narrow.words(in: "障害、") == ["障害"],
      Narrow.words(in: Narrow.text(of: ["障害", "復旧 済み"])) == ["障害", "復旧 済み"], Narrow.text(of: []) == ""
else { print("NG: 「この言葉を含むときだけ」の区切り方が違います"); exit(3) }
// 欄に入れて下書きへ写した言葉は、そのあときっかけを切り替えて場所と種類が外れても、欄に見せる文字に戻しても、残る
var typing = slack; typing.contains = Narrow.words(in: "障害、 本番 ,")
let afterTyping = Narrow.switched(typing, to: github, widened: .init())
guard afterTyping.trigger.contains == ["障害", "本番"], Narrow.text(of: afterTyping.trigger.contains) == "障害、本番",
      afterTyping.trigger.places == [], afterTyping.widened.places
else { print("NG: きっかけを切り替えると、入れた「含む言葉」が変わります"); exit(3) }
// 種類を持つきっかけと、場所を持つきっかけには、それぞれの言葉がある。時刻のきっかけには、場所の案内を出さない
guard Narrow.allKinds("slack.message") == "すべての投稿", Narrow.allPlaces("slack.message") == "設定したすべてのチャンネル",
      Narrow.placeHint("slack.message")?.contains("「受け取るチャンネル」") == true,
      Narrow.placeHint("github.notification")?.contains("「受け取るリポジトリ」") == true,
      Narrow.placeHint("schedule") == nil
else { print("NG: 「すべて」の言葉か、場所の案内が違います"); exit(3) }
print("launch-edit ok")
// 自己テストの起動引数も、見本データのときだけ効く。本物のデータで動くと、保存してあるワークフローを消す・足す。
// 断るときは、理由を1行書くだけにする。--edit と並べたときは、同じ編集画面を取り合うので、どちらも動かさない
func refusal(_ args: [String]) -> [String]? { if case .refused(let lines)? = LaunchCheck.read(args) { return lines }; return nil }
// 最後の1つは、まだない名前。断るかどうかは名前によらないので、あとから足した自己テストも同じ入口で止まる
let tests = ["editor-cancel", "editor-save", "editor-delete", "editor-multiline",
             "editor-kinds-all", "editor-kinds-one", "editor-kinds-keep", "editor-words-return", "editor-words-typing",
             "editor-switch-service", "editor-switch-jira",
             "secret-toggle", "secret-timeout", "secret-leave",
             "settings-load-failure", "settings-load-retry", "not-yet-added"]
guard tests.allSatisfy({ LaunchCheck.read(["Andoon", "--demo", "--selftest", $0]) == .selfTest($0) }),
      tests.allSatisfy({ refusal(["Andoon", "--selftest", $0]) == ["selftest: ng \($0) 見本データ（--demo）のときだけ使えます"] }),
      refusal(["Andoon", "--selftest", "editor-delete", "--edit", "t-slack-mention"]) == ["selftest: ng editor-delete 見本データ（--demo）のときだけ使えます"],
      refusal(["Andoon", "--demo", "--selftest", "editor-delete", "--edit", "t-slack-mention"])
        == ["selftest: ng editor-delete --edit と一緒には使えません", "editor: ng t-slack-mention --selftest と一緒には使えません"],
      refusal(["Andoon", "--demo", "--edit", "t-slack-mention", "--selftest", "editor-save"])?.first == "selftest: ng editor-save --edit と一緒には使えません",
      refusal(["Andoon", "--demo", "--selftest", "editor-save", "--edit"]) == ["selftest: ng editor-save --edit と一緒には使えません"],
      LaunchCheck.read(["Andoon"]) == nil, LaunchCheck.read(["Andoon", "--demo"]) == nil, LaunchCheck.read(["Andoon", "--demo", "--page", "flows"]) == nil,
      LaunchCheck.read(["Andoon", "--selftest"]) == nil, LaunchCheck.read(["Andoon", "--demo", "--selftest"]) == nil,
      LaunchCheck.read(["Andoon", "--edit", "t-slack-mention"]) == nil,
      LaunchCheck.read(["Andoon", "--demo", "--edit", "t-slack-mention", "--edit-place", "C1"]) == .edit(e1)
else { print("NG: 起動引数 --selftest の読み方が違います"); exit(3) }
print("launch-selftest ok")
// 起動できなかった裏側に頼んでも、返事を待ち続けず、すぐに失敗が返る（設定画面が「読み込んでいます」のまま止まらない）
func failsNow(_ b: Backend) -> Bool { var got: Reply?; b.send("config_get", NoArgs()) { got = $0 }; return got?.ok == false && got?.error?.isEmpty == false }
let never = Backend()
guard (try? never.start(python: "/nonexistent/python3", code: CommandLine.arguments[2], demo: true, log: nil)) == nil, failsNow(never)
else { print("NG: 起動できなかった裏側への命令に、失敗が返りません"); exit(6) }
// 設定画面が持つ設定。見本の設定を読んだあと、読み直しに失敗したら、前の設定は残らず、遅れて届いた返事も使わない
func checkSettings(_ r: Reply) {
  var s = LoadedSettings(); let empty = s.config == nil && s.needsReload(demo: true)
  let first = s.begin(); let took = s.finish(first, r) && s.config == r.config && s.demo && s.error == nil
  let sides = !s.needsReload(demo: true) && s.needsReload(demo: false)
  let second = s.begin(); let cleared = s.config == nil && s.error == nil
  let late = !s.finish(first, r) && s.config == nil && s.error == nil
  let failed = !s.finish(second, Reply(ok: false, error: "理由")) && s.config == nil && s.error == "理由" && s.needsReload(demo: true)
  let third = s.begin(); let hollow = !s.finish(third, Reply(ok: true)) && s.config == nil && s.error?.isEmpty == false
  var unmarked = r; unmarked.demo = nil
  let fourth = s.begin(); let unknown = !s.finish(fourth, unmarked) && s.config == nil && s.error != nil
  let again = s.finish(s.begin(), r) && s.config == r.config && s.error == nil
  let all = [empty, took, sides, cleared, late, failed, hollow, unknown, again]
  guard r.config != nil, r.demo == true, all.allSatisfy({ $0 }) else { print("NG: 設定の読み込みの扱いが違います \(all)"); exit(6) }
  print("settings-load ok")
}
func check(_ ok: Bool, _ what: String) { guard ok else { print("NG: \(what)"); exit(7) } }
let b = Backend(); var n = 0; var approved = false; var saved = false; var canned = false; var secrets = 0; var loads = 0; var picked: [String] = []
// まだ来ていない返事と通知。1つでも残っているうちは成功にせず、時間切れで何が来なかったかを出す
var left: Set = ["config_get", "secret_show slack", "secret_show atlassian", "secret_show mimawari", "secret_show ", "wf_save", "wf_save（不正な定義）", "wf_toggle", "wf_test", "approve 1", "approve 2", "確認待ちの通知", "知らせの通知"]
var latest = AppState(); var mine: Workflow?; var asked = 0; var sent: [String] = []; var pausing = false; var finished = false
func arrived(_ what: String) { left.remove(what); finish() }
// 承認の返事。2つは裏側で同時に処理され、どちらが先に通るかは決まっていない。通るのは1つだけで、もう1つは断られる
func approval(_ what: String, _ text: String, _ r: Reply) {
  print(what, r.ok, r.error ?? "")
  if r.ok { sent.append(text) } else { check(r.error == "すでに処理済みです", "\(what) が、二重実行とは別の理由で断られました: \(r.error ?? "理由なし")") }
  left.remove(what)
  if !left.contains("approve 1"), !left.contains("approve 2") { check(sent.count == 1, "同じ確認待ちへの2回の承認のうち、\(sent.count) 回が通りました（1回だけのはず）") }
  finish() }
// 返事と通知がそろい、承認した実行も終わったら、裏側に残った結果を確かめて終える。
// 手元の一覧は、最後の返事より前に作られたものかもしれない。一覧は変わったときにしか届かないので、待つだけでは新しいものが来ないこともある。
// そこで最後に休止を頼み、休止中になった一覧（どの命令よりもあとに作られたもの）で確かめる
func finish() {
  let s = latest
  guard canned, !finished, left.isEmpty, let run = s.runs.first(where: { $0.id == asked }),
        !["waiting", "sending", "queued", "running"].contains(run.state) else { return }
  if !pausing { pausing = true; left.insert("pause")
    b.send("pause", PauseArgs(on: true)) { r in check(r.ok, "pause が失敗しました: \(r.error ?? "")"); arrived("pause") } }
  guard s.paused, left.isEmpty else { return }
  finished = true
  print("flows", s.workflows.count, "notices", s.notices.count, "disabled", s.workflows.filter { !$0.enabled }.map { $0.name })
  guard secrets == 4 else { print("NG: secret_show の返事が違います（合っていたのは \(secrets)/4）"); exit(4) }
  print("secret-show ok")
  guard loads == 1 else { print("NG: config_get の返事が \(loads) 回でした"); exit(6) }
  let kept = s.workflows.first { $0.name == "自作" }?.trigger.places
  guard !picked.isEmpty, kept == picked else { print("NG: 選んだ場所 \(picked) が、保存後の一覧では \(kept ?? []) です"); exit(5) }
  print("places ok", picked)
  let replies = run.trail.filter { $0.note.contains("のスレッドに返信: ") }
  check(run.state == "done" && replies.count == 1 && replies[0].note.hasSuffix("のスレッドに返信: " + sent[0]), "承認した文面「\(sent[0])」で1回だけ送った記録になっていません: \(run.state) \(run.trail)")
  let sends = s.log.filter { $0.kind == "send" && $0.text.contains(run.wfName) }.count
  check(sends == 1, "承認した返信の送信の記録が \(sends) 件です（1件のはず）")
  print("approve ok", sent[0])
  // 止めたあとの一覧でも、オン・オフのほかは保存した内容のまま。断られた定義は増えていない
  var off = mine!; off.enabled = false
  check(s.workflows.filter { $0.name == off.name } == [off], "保存して止めたワークフローが、一覧では違います: \(s.workflows.filter { $0.name == off.name })")
  check(s.workflows.count == 7 && s.workflows.filter { !$0.enabled }.map { $0.id } == ["t-jira-update", off.id], "一覧の数か、止めたワークフローが違います")
  check(s.runs.contains { $0.test && $0.wfName == s.workflows.first { $0.id == "t-morning" }?.name }, "試し実行が、実行の一覧にありません")
  print("workflows ok")
  b.stop(); DispatchQueue.main.asyncAfter(deadline: .now() + 1) { print("states", n)
    guard failsNow(b) else { print("NG: 止まった裏側への命令に、失敗が返りません"); exit(6) }
    print("stopped ok"); exit(0) } }
b.onState = { s in n += 1; latest = s
  if !saved, s.workflows.count == 6 { saved = true
    // 設定画面の目のボタン（secret_show）。見本では作りものの値が返る。未登録の項目と、設定画面にない名前は、値なしで断られる
    b.send("config_get", NoArgs()) { r in print("saved-keys", (r.saved ?? [:]).filter { $0.value }.keys.sorted(), (r.saved ?? [:]).filter { !$0.value }.keys.sorted())
      check(r.saved?["slack"] == true && r.saved?["github"] == true && r.saved?["atlassian"] == false, "登録済みのトークンの印が違います: \(r.saved ?? [:])"); checkSettings(r); loads += 1; arrived("config_get") }
    b.send("secret_show", SecretArgs(name: "slack")) { r in if r.ok, r.value?.hasPrefix("見本の値-") == true { secrets += 1 }; arrived("secret_show slack") }
    for name in ["atlassian", "mimawari", ""] {
      b.send("secret_show", SecretArgs(name: name)) { r in if !r.ok, r.value == nil, r.error?.isEmpty == false { secrets += 1 }; arrived("secret_show " + name) } }
    b.send("wf_meta", NoArgs()) { r in
      let c = r.catalog!; print("catalog", c.events.map { $0.key }.count, c.steps.count, r.templates!.count, c.events[0].places)
      check(r.templates!.map { $0.id } == s.workflows.map { $0.id }, "ひな形が、見本のワークフローと合いません")
      // 初期値と違う値を入れる。途中で欄が落ちると初期値に戻るので、保存の返事と比べて分かる。含む言葉は、見本の投稿で動き出さないもの
      var w = c.blank; w.name = "自作"; w.always.toggle(); w.maxPerHour = 7; w.trigger.contains = ["見本にない言葉"]
      var ask = c.steps.first { $0.key == "claude" }!.blank; ask.prompt = "{{body}} を要約"; ask.connectors = "slack"; ask.stopIfUnneeded.toggle(); ask.model = "sonnet"
      w.steps[0].alert.toggle(); w.steps.insert(ask, at: 0)
      // 編集画面で場所を選んだときと同じく、選択肢の key を定義に入れる。保存の返事も、あとから届く一覧も、同じ場所のままであること
      picked = c.events.first { $0.key == w.trigger.event }!.places.prefix(1).map { $0.key }; w.trigger.places = picked
      b.send("wf_save", FlowArgs(workflow: w)) { r in print("save", r.ok, r.workflow?.id.isEmpty == false, r.workflow?.steps[0].stopIfUnneeded as Any)
        guard !picked.isEmpty, r.workflow?.trigger.places == picked
        else { print("NG: 選んだ場所 \(picked) が、保存の返事では \(r.workflow?.trigger.places ?? []) です"); exit(5) }
        var want = w; want.id = r.workflow!.id
        check(r.ok && !want.id.isEmpty && r.workflow == want, "保存の返事が、送った定義と違います\n  送った: \(want)\n  返事: \(r.workflow!)")
        mine = want; arrived("wf_save")
        var bad = w; bad.steps = []
        b.send("wf_save", FlowArgs(workflow: bad)) { r in print("bad", r.ok, r.error ?? "")
          check(!r.ok && r.workflow == nil && r.error?.contains("やること") == true, "やることのない定義が、理由を付けて断られません"); arrived("wf_save（不正な定義）") }
        b.send("wf_toggle", FlowIdArgs(id: want.id, on: false)) { r in check(r.ok, "wf_toggle が失敗しました: \(r.error ?? "")"); arrived("wf_toggle") }
        b.send("wf_test", FlowIdArgs(id: "t-morning", on: nil)) { r in print("test", r.ok); check(r.ok, "wf_test が失敗しました: \(r.error ?? "")"); arrived("wf_test") } } } }
  if let w = s.runs.first(where: { $0.state == "waiting" && !$0.test && $0.pendingLabel?.contains("返信") == true }), !approved { approved = true; asked = w.id
    print("waiting:", w.wfName, "|", w.pendingLabel!, "|", w.note ?? "")
    check(w.pending?.isEmpty == false && w.note?.isEmpty == false, "確認待ちに、送る文面か、止めた理由がありません")
    b.send("run", RunArgs(id: w.id, act: "approve", text: "編集後")) { approval("approve 1", "編集後", $0) }
    b.send("run", RunArgs(id: w.id, act: "approve", text: "二重")) { approval("approve 2", "二重", $0) } }
  if !canned, let r = s.runs.first(where: { $0.wfName.contains("定型文") && $0.state == "done" }) { canned = true
    print("auto:", r.trail.map { $0.label + "=" + $0.note }.joined(separator: " / "))
    let text = s.workflows.first { $0.name == r.wfName }!.steps.first { $0.type == "reply" }!.text
    check(r.trail.count == 2 && r.trail[0].note.hasSuffix(": " + text), "定型文の返信が、定義の文面「\(text)」で送られていません")
  }
  finish() }
b.onNotify = { print("NOTIFY", $0, "|", $1.prefix(30), "|", $2)
  if $0.hasPrefix("確認待ち: "), $2 == "review" { arrived("確認待ちの通知") }
  if $0.hasPrefix("定型文で返信しました"), $2 == "notices" { arrived("知らせの通知") } }
b.onEnd = { print("END", $0 ?? ""); exit(1) }
try! b.start(python: CommandLine.arguments[1], code: CommandLine.arguments[2], demo: true, log: NSTemporaryDirectory() + "andoon-bridge.log")
DispatchQueue.main.asyncAfter(deadline: .now() + 60) {
  print("NG: 時間切れです。来なかったもの: \(left.sorted())、確認待ち: \(approved)、承認した実行: \(latest.runs.first { $0.id == asked }?.state ?? "なし")、定型文の返信: \(canned)、休止: \(latest.paused)"); exit(2) }
dispatchMain()
