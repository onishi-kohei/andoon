import Foundation
setvbuf(stdout, nil, _IONBF, 0)
let b = Backend(); var n = 0; var approved = false; var saved = false; var canned = false
b.onState = { s in n += 1
  if !saved, s.workflows.count == 6 { saved = true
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
    b.stop(); DispatchQueue.main.asyncAfter(deadline: .now() + 1) { print("states", n); exit(0) } } }
b.onNotify = { print("NOTIFY", $0, "|", $1.prefix(30), "|", $2) }
b.onEnd = { print("END", $0 ?? ""); exit(1) }
try! b.start(python: CommandLine.arguments[1], code: CommandLine.arguments[2], demo: true, log: NSTemporaryDirectory() + "andoon-bridge.log")
DispatchQueue.main.asyncAfter(deadline: .now() + 60) { print("timeout"); exit(2) }
dispatchMain()
