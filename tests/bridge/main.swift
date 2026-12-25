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
// 編集画面の「すべて」は、定義では「何も選んでいない」こと。ほかの選択と同時には選ばれない
guard Narrow.isAll([]), !Narrow.isAll(["mention"]), Narrow.pickAll(["mention", "thread"]) == [], Narrow.pickAll([]) == [],
      Narrow.pick([], "thread", on: true) == ["thread"], !Narrow.isAll(Narrow.pick([], "thread", on: true)),
      Narrow.pick(["mention", "thread"], "mention", on: false) == ["thread"],
      Narrow.pick(["mention"], "mention", on: true) == ["mention"],
      Narrow.isAll(Narrow.pick(["mention"], "mention", on: false))
else { print("NG: 「すべて」と個別の選択の切り替えが違います"); exit(3) }
// 種類を持つきっかけと、場所を持つきっかけには、それぞれの言葉がある。時刻のきっかけには、場所の案内を出さない
guard Narrow.allKinds("slack.message") == "すべての投稿", Narrow.allPlaces("slack.message") == "設定したすべてのチャンネル",
      Narrow.placeHint("slack.message")?.contains("「受け取るチャンネル」") == true,
      Narrow.placeHint("github.notification")?.contains("「受け取るリポジトリ」") == true,
      Narrow.placeHint("schedule") == nil
else { print("NG: 「すべて」の言葉か、場所の案内が違います"); exit(3) }
print("launch-edit ok")
let b = Backend(); var n = 0; var approved = false; var saved = false; var canned = false; var secrets = 0
b.onState = { s in n += 1
  if !saved, s.workflows.count == 6 { saved = true
    // 設定画面の目のボタン（secret_show）。見本では作りものの値が返る。未登録の項目と、設定画面にない名前は、値なしで断られる
    b.send("config_get", NoArgs()) { r in print("saved-keys", (r.saved ?? [:]).filter { $0.value }.keys.sorted(), (r.saved ?? [:]).filter { !$0.value }.keys.sorted()) }
    b.send("secret_show", SecretArgs(name: "slack")) { r in if r.ok, r.value?.hasPrefix("見本の値-") == true { secrets += 1 } }
    for name in ["atlassian", "mimawari", ""] {
      b.send("secret_show", SecretArgs(name: name)) { r in if !r.ok, r.value == nil, r.error?.isEmpty == false { secrets += 1 } } }
    b.send("wf_meta", NoArgs()) { r in
      let c = r.catalog!; print("catalog", c.events.map { $0.key }.count, c.steps.count, r.templates!.count, c.events[0].places)
      var w = c.blank; w.name = "自作"; w.steps[0].connectors = "slack"
      b.send("wf_save", FlowArgs(workflow: w)) { r in print("save", r.ok, r.workflow?.id.isEmpty == false, r.workflow?.steps[0].stopIfUnneeded as Any)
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
    b.stop(); DispatchQueue.main.asyncAfter(deadline: .now() + 1) { print("states", n); exit(0) } } }
b.onNotify = { print("NOTIFY", $0, "|", $1.prefix(30), "|", $2) }
b.onEnd = { print("END", $0 ?? ""); exit(1) }
try! b.start(python: CommandLine.arguments[1], code: CommandLine.arguments[2], demo: true, log: NSTemporaryDirectory() + "andoon-bridge.log")
DispatchQueue.main.asyncAfter(deadline: .now() + 60) { print("timeout"); exit(2) }
dispatchMain()
