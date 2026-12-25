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
             "settings-load-failure", "settings-load-retry",
             "settings-retention-ask", "settings-retention-save", "not-yet-added"]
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
  // 保存日数を読めていないときだけ、いま画面に出ている日数を確かめるまで保存しない
  let days = r.config?.retentionDays ?? 0; let calm = r.retentionUnread == false && !s.mustAsk(told: nil)
  var unread = r; unread.retentionUnread = true
  let asks = s.finish(s.begin(), unread) && s.mustAsk(told: nil) && s.mustAsk(told: days + 1) && !s.mustAsk(told: days)
  s.config?.retentionDays = days + 1; let moved = s.mustAsk(told: days) && !s.mustAsk(told: days + 1)
  let calmAgain = s.finish(s.begin(), r) && !s.mustAsk(told: nil)
  let sent = (try? JSONEncoder().encode(SaveArgs(config: r.config!, secrets: [:], demo: true, retentionOk: days))).map { String(decoding: $0, as: UTF8.self) }
  let all = [empty, took, sides, cleared, late, failed, hollow, unknown, again, calm, asks, moved, calmAgain, sent?.contains("\"retentionOk\":\(days)") == true]
  guard r.config != nil, r.demo == true, all.allSatisfy({ $0 }) else { print("NG: 設定の読み込みの扱いが違います \(all)"); exit(6) }
  print("settings-load ok")
}
let b = Backend(); var n = 0; var approved = false; var saved = false; var canned = false; var secrets = 0; var loads = 0; var picked: [String] = []
b.onState = { s in n += 1
  if !saved, s.workflows.count == 6 { saved = true
    // 設定画面の目のボタン（secret_show）。見本では作りものの値が返る。未登録の項目と、設定画面にない名前は、値なしで断られる
    b.send("config_get", NoArgs()) { r in print("saved-keys", (r.saved ?? [:]).filter { $0.value }.keys.sorted(), (r.saved ?? [:]).filter { !$0.value }.keys.sorted()); checkSettings(r); loads += 1 }
    b.send("secret_show", SecretArgs(name: "slack")) { r in if r.ok, r.value?.hasPrefix("見本の値-") == true { secrets += 1 } }
    for name in ["atlassian", "mimawari", ""] {
      b.send("secret_show", SecretArgs(name: name)) { r in if !r.ok, r.value == nil, r.error?.isEmpty == false { secrets += 1 } } }
    b.send("wf_meta", NoArgs()) { r in
      let c = r.catalog!; print("catalog", c.events.map { $0.key }.count, c.steps.count, r.templates!.count, c.events[0].places)
      var w = c.blank; w.name = "自作"; w.steps[0].connectors = "slack"
      // 編集画面で場所を選んだときと同じく、選択肢の key を定義に入れる。保存の返事も、あとから届く一覧も、同じ場所のままであること
      picked = c.events.first { $0.key == w.trigger.event }!.places.prefix(1).map { $0.key }; w.trigger.places = picked
      b.send("wf_save", FlowArgs(workflow: w)) { r in print("save", r.ok, r.workflow?.id.isEmpty == false, r.workflow?.steps[0].stopIfUnneeded as Any)
        guard !picked.isEmpty, r.workflow?.trigger.places == picked
        else { print("NG: 選んだ場所 \(picked) が、保存の返事では \(r.workflow?.trigger.places ?? []) です"); exit(5) }
        var bad = w; bad.steps = []
        b.send("wf_save", FlowArgs(workflow: bad)) { r in print("bad", r.ok, r.error ?? "") }
        b.send("wf_toggle", FlowIdArgs(id: r.workflow!.id, on: false))
        b.send("wf_test", FlowIdArgs(id: "t-morning", on: nil)) { r in print("test", r.ok) } } } }
  if let w = s.runs.first(where: { $0.state == "waiting" && !$0.test && $0.pendingLabel?.contains("返信") == true }), !approved { approved = true
    print("waiting:", w.wfName, "|", w.pendingLabel!, "|", w.note ?? "")
    b.send("run", RunArgs(id: w.id, act: "approve", text: "編集後")) { r in print("approve", r.ok, r.error ?? "") }
    b.send("run", RunArgs(id: w.id, act: "approve", text: "二重")) { r in print("approve2", r.ok, r.error ?? "") } }
  if !canned, let r = s.runs.first(where: { $0.wfName.contains("定型文") && $0.state == "done" }) { canned = true
    print("auto:", r.trail.map { $0.label + "=" + $0.note }.joined(separator: " / "))
    print("flows", s.workflows.count, "notices", s.notices.count, "disabled", s.workflows.filter { !$0.enabled }.map { $0.name })
    guard secrets == 4 else { print("NG: secret_show の返事が違います（合っていたのは \(secrets)/4）"); exit(4) }
    print("secret-show ok")
    guard loads == 1 else { print("NG: config_get の返事が \(loads) 回でした"); exit(6) }
    let kept = s.workflows.first { $0.name == "自作" }?.trigger.places
    guard !picked.isEmpty, kept == picked else { print("NG: 選んだ場所 \(picked) が、保存後の一覧では \(kept ?? []) です"); exit(5) }
    print("places ok", picked)
    b.stop(); DispatchQueue.main.asyncAfter(deadline: .now() + 1) { print("states", n)
      guard failsNow(b) else { print("NG: 止まった裏側への命令に、失敗が返りません"); exit(6) }
      print("stopped ok"); exit(0) } } }
b.onNotify = { print("NOTIFY", $0, "|", $1.prefix(30), "|", $2) }
b.onEnd = { print("END", $0 ?? ""); exit(1) }
try! b.start(python: CommandLine.arguments[1], code: CommandLine.arguments[2], demo: true, log: NSTemporaryDirectory() + "andoon-bridge.log")
DispatchQueue.main.asyncAfter(deadline: .now() + 60) { print("timeout"); exit(2) }
dispatchMain()
