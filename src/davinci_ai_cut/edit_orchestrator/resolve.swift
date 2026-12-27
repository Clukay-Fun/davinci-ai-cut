// Only the active Free application and the named task window can receive events.
import AppKit
import ApplicationServices

func stop(_ reason: String) -> Never {
  FileHandle.standardError.write(Data((reason + "\n").utf8))
  exit(2)
}
func value(_ element: AXUIElement, _ key: String) -> CFTypeRef? {
  var result: CFTypeRef?
  guard AXUIElementCopyAttributeValue(element, key as CFString, &result) == .success else {
    return nil
  }
  return result
}
func children(_ e: AXUIElement) -> [AXUIElement] { value(e, "AXChildren") as? [AXUIElement] ?? [] }
func title(_ e: AXUIElement) -> String { value(e, "AXTitle") as? String ?? "" }
func role(_ e: AXUIElement) -> String { value(e, "AXRole") as? String ?? "" }
func content(_ e: AXUIElement) -> String { value(e, "AXValue") as? String ?? "" }
func unique(_ items: [AXUIElement], _ problem: String) -> AXUIElement {
  guard items.count == 1 else { stop(problem) }
  return items[0]
}
func checkedSession() {
  guard AXIsProcessTrusted(),
    let session = CGSessionCopyCurrentDictionary() as? [String: Any],
    session["CGSSessionScreenIsLocked"] as? Bool != true,
    session["kCGSSessionOnConsoleKey"] as? Bool != false,
    app.isActive, !app.isHidden, !app.isTerminated
  else { stop("Resolve not active or locked") }
}
let args = CommandLine.arguments
guard args.count == 3,
  args[2].range(of: "^DAC_[0-9a-f]{32}(_restore)?$", options: .regularExpression) != nil
else { stop("invalid task") }
let project = args[2]
let apps = NSRunningApplication.runningApplications(
  withBundleIdentifier: "com.blackmagic-design.DaVinciResolve")
if args[1] == "assess" && apps.isEmpty {
  print("absent")
  exit(0)
}
if args[1] == "launch" {
  guard apps.isEmpty, AXIsProcessTrusted(),
    let session = CGSessionCopyCurrentDictionary() as? [String: Any],
    session["CGSSessionScreenIsLocked"] as? Bool != true,
    session["kCGSSessionOnConsoleKey"] as? Bool != false,
    let path = NSWorkspace.shared.urlForApplication(
      withBundleIdentifier: "com.blackmagic-design.DaVinciResolve"),
    path.path == "/Applications/DaVinci Resolve/DaVinci Resolve.app"
  else { stop("cannot safely launch Resolve") }
  let config = NSWorkspace.OpenConfiguration()
  config.createsNewApplicationInstance = false
  NSWorkspace.shared.openApplication(at: path, configuration: config) { started, err in
    guard err == nil, started?.bundleURL == path else { stop("launch not confirmed") }
    print("launched")
    exit(0)
  }
  RunLoop.main.run(until: Date().addingTimeInterval(50))
  stop("launch timeout")
}
guard apps.count == 1, apps[0].isFinishedLaunching else { stop("waiting for Resolve") }
let app = apps[0]
let ax = AXUIElementCreateApplication(app.processIdentifier)
func windows() -> [AXUIElement] {
  var result = value(ax, "AXWindows") as? [AXUIElement] ?? []
  if let main = value(ax, "AXMainWindow"), !result.contains(where: { CFEqual($0, main) }),
    title(main as! AXUIElement).hasPrefix("DaVinci Resolve by Blackmagic Design")
  {
    result.append(main as! AXUIElement)
  }
  return result
}
func press(_ item: AXUIElement) {
  checkedSession()
  guard value(item, "AXEnabled") as? Bool != false,
    AXUIElementPerformAction(item, kAXPressAction as CFString) == .success
  else { stop("action unavailable") }
}
func menu(_ path: [String]) {
  guard let bar = value(ax, "AXMenuBar") else { stop("menu unavailable") }
  var item = bar as! AXUIElement
  for part in path {
    item = unique(
      children(item).flatMap { role($0) == "AXMenu" ? children($0) : [$0] }.filter {
        title($0) == part
      }, "missing \(part)")
  }
  press(item)
}
func target(_ expected: String = project) -> AXUIElement {
  checkedSession()
  let main = unique(
    windows().filter { title($0).hasPrefix("DaVinci Resolve by Blackmagic Design") },
    "no editor window")
  let controls = children(main)
  guard controls.contains(where: { role($0) == "AXButton" && title($0) == expected }),
    value(main, "AXMinimized") as? Bool == false
  else { stop("other project or minimized") }
  return main
}
func newProject() {
  let manager = unique(value(ax, "AXWindows") as? [AXUIElement] ?? [], "not in project manager")
  // After File > Close Project Qt can retain an invisible blank editor as AXMainWindow.
  if let cached = value(ax, "AXMainWindow"), !CFEqual(cached, manager) {
    let items = children(cached as! AXUIElement)
    let visible =
      CGWindowListCopyWindowInfo(.optionOnScreenOnly, kCGNullWindowID) as? [[String: Any]]
    guard items.contains(where: { value($0, "AXDescription") as? String == "项目：新建项目" }),
      !items.contains(where: { ["经过编辑", "Edited"].contains(content($0)) }),
      visible?.filter({ $0["kCGWindowOwnerPID"] as? Int32 == app.processIdentifier }).map({
        $0["kCGWindowName"] as? String ?? ""
      }) == ["项目管理器"]
    else { stop("editor state uncertain") }
  }
  guard title(manager) == "项目管理器",
    children(manager).contains(where: { title($0) == "本地" && value($0, "AXValue") as? Int == 1 })
  else { stop("local manager required") }
  let buttons = children(manager).flatMap { children($0) }.filter {
    role($0) == "AXButton" && title($0) == "新建项目"
  }
  press(unique(buttons, "new button missing"))
  nameNewProject()
}
func nameNewProject() {
  usleep(500000)
  let dialog = unique(windows().filter { title($0) == "新建项目" }, "new dialog missing")
  let field = unique(
    children(dialog).filter { role($0) == "AXTextField" && content($0).hasPrefix("新建项目") },
    "name missing")
  checkedSession()
  guard
    AXUIElementSetAttributeValue(field, kAXValueAttribute as CFString, project as CFString)
      == .success,
    content(field) == project
  else { stop("name mismatch") }
  let create = unique(
    children(dialog).filter { title($0) == "创建" && role($0) == "AXButton" }, "create missing")
  press(create)
  for _ in 0..<80 {
    usleep(250000)
    if windows().contains(where: { children($0).contains(where: { title($0) == project }) }) {
      _ = target()
      print("created")
      return
    }
  }
  stop("creation not confirmed")
}

if args[1] == "assess" {
  guard AXIsProcessTrusted(), !app.isHidden, !app.isTerminated,
    let session = CGSessionCopyCurrentDictionary() as? [String: Any],
    session["CGSSessionScreenIsLocked"] as? Bool != true,
    session["kCGSSessionOnConsoleKey"] as? Bool != false,
    app.bundleURL?.path == "/Applications/DaVinci Resolve/DaVinci Resolve.app"
  else { stop("unavailable or locked") }
  let editors = windows().filter { title($0).hasPrefix("DaVinci Resolve by Blackmagic Design") }
  let visible = (value(ax, "AXWindows") as? [AXUIElement]) ?? []
  if visible.count == 1 && title(visible[0]) == "DaVinci Resolve问题报告" {
    print("report")
  } else if visible.count == 1 && title(visible[0]) == "项目管理器" && editors.isEmpty {
    print("manager")
  } else if visible.count == 1 && title(visible[0]).isEmpty && editors.isEmpty
    && children(visible[0]).filter({ role($0) == "AXTextArea" }).count == 2
  {
    print("console")
  } else if editors.count == 1 {
    let controls = children(editors[0])
    if controls.contains(where: { role($0) == "AXButton" && title($0) == project }) {
      print("target")
    } else {
      print("other")
    }
  } else {
    stop("waiting for known editor or local manager")
  }
  exit(0)
}
func foreground() {
  guard !app.isActive else { return }
  guard let session = CGSessionCopyCurrentDictionary() as? [String: Any],
    session["CGSSessionScreenIsLocked"] as? Bool != true,
    session["kCGSSessionOnConsoleKey"] as? Bool != false,
    !app.isHidden && AXIsProcessTrusted()
  else { stop("locked or unavailable") }
  let focus = Process()
  focus.executableURL = URL(fileURLWithPath: "/usr/bin/open")
  focus.arguments = ["-b", "com.blackmagic-design.DaVinciResolve"]
  do { try focus.run() } catch { stop("cannot activate Resolve") }
  focus.waitUntilExit()
  usleep(600000)
}
if args[1] == "reveal" {
  // The main Qt editor can be minimized while its console stays on screen.
  // Only dismiss an empty console with this task's last confirmed import receipt.
  let data = FileHandle.standardInput.readDataToEndOfFile()
  guard app.bundleURL?.path == "/Applications/DaVinci Resolve/DaVinci Resolve.app",
    let verified = try JSONSerialization.jsonObject(with: data) as? [String: String],
    verified["project"] == project, let nonce = verified["request"],
    nonce.range(of: "^[a-f0-9]{32}$", options: .regularExpression) != nil,
    let uid = verified["uid"], UUID(uuidString: uid) != nil,
    value(ax, "AXMainWindow") == nil
  else { stop("unverified minimized editor") }
  let console = unique(windows(), "unexpected windows")
  let fields = children(console).filter { role($0) == "AXTextArea" }
  guard title(console).isEmpty, fields.count == 2, content(fields[0]).isEmpty,
    let focused = value(ax, "AXFocusedWindow"), CFEqual(focused, console),
    let last = content(fields[1]).split(separator: "\n").last,
    last.hasPrefix("DAC2/" + nonce + "/"), last.hasSuffix("/END"),
    let close = value(console, "AXCloseButton")
  else { stop("unconfirmed task console") }
  let fieldsRead = last.dropLast(4).split(separator: "/").last?.split(separator: ";") ?? []
  for (key, expected) in [
    "project": uid, "run": String(project.dropFirst(4)), "status": "ok", "step": "prepare",
  ] {
    let hex = expected.utf8.map { String(format: "%02x", $0) }.joined()
    guard fieldsRead.contains(where: { $0.lowercased() == key + "=" + hex }) else {
      stop("console receipt mismatch")
    }
  }
  foreground()
  checkedSession()
  let visible = windows()
  guard visible.count == 1, CFEqual(visible[0], console),
    let stillFocused = value(ax, "AXFocusedWindow"), CFEqual(stillFocused, console),
    content(fields[0]).isEmpty, content(fields[1]).split(separator: "\n").last == last
  else { stop("task console changed") }
  press(close as! AXUIElement)
  usleep(450000)
  checkedSession()
  if windows().isEmpty {
    let focus = Process()
    focus.executableURL = URL(fileURLWithPath: "/usr/bin/open")
    focus.arguments = ["-b", "com.blackmagic-design.DaVinciResolve"]
    try focus.run()
    focus.waitUntilExit()
    usleep(800000)
  }
  _ = target()
  print("revealed")
  exit(0)
}
foreground()
checkedSession()
if args[1] == "recover" {
  let report = unique(windows(), "ambiguous crash state")
  let controls = children(report)
  guard app.bundleURL?.path == "/Applications/DaVinci Resolve/DaVinci Resolve.app",
    title(report) == "DaVinci Resolve问题报告",
    controls.contains(where: { content($0) == "DaVinci Resolve意外退出" }),
    controls.contains(where: { role($0) == "AXButton" && title($0) == "发送" })
  else { stop("crash report not confirmed") }
  let dismiss = unique(
    controls.filter { role($0) == "AXButton" && title($0) == "忽略" }, "missing ignore button")
  press(dismiss)
  for _ in 0..<45 {
    usleep(200000)
    if app.isTerminated
      || NSRunningApplication.runningApplications(
        withBundleIdentifier: "com.blackmagic-design.DaVinciResolve"
      ).isEmpty
    {
      print("dismissed")
      exit(0)
    }
  }
  stop("waiting for crash dialog to close")
}
if ["next", "manager", "dismiss"].contains(args[1]) {
  let data = FileHandle.standardInput.readDataToEndOfFile()
  guard let verified = try JSONSerialization.jsonObject(with: data) as? [String: String],
    let previous = verified["project"], let nonce = verified["request"],
    nonce.range(of: "^[a-f0-9]{32}$", options: .regularExpression) != nil,
    previous.range(of: "^DAC_[a-f0-9]{32}(_restore)?$", options: .regularExpression) != nil,
    args[1] == "dismiss" ? previous == project : previous != project, windows().count == 2
  else { stop("unverified prior task") }
  let prior = target(previous)
  let console = unique(windows().filter { title($0).isEmpty }, "activity unknown")
  let fields = children(console).filter { role($0) == "AXTextArea" }
  guard fields.count == 2, content(fields[0]).isEmpty,
    let receipt = content(fields[1]).split(separator: "\n").last,
    receipt.hasPrefix("DAC2/" + nonce + "/"), receipt.hasSuffix("/END"),
    !children(prior).contains(where: { ["经过编辑", "Edited"].contains(content($0)) }),
    let close = value(console, "AXCloseButton")
  else { stop("prior editor busy or unsaved") }
  press(close as! AXUIElement)
  usleep(450000)
  let active = target(previous)
  guard windows().count == 1,
    !children(active).contains(where: { ["经过编辑", "Edited"].contains(content($0)) })
  else { stop("prior editor changed") }
  if args[1] == "dismiss" {
    print("dismissed")
    exit(0)
  }
  if args[1] == "manager" {
    menu(["文件", "项目管理器…"])
    usleep(700000)
    let manager = unique(windows().filter { title($0) == "项目管理器" }, "manager not confirmed")
    guard
      children(manager).contains(where: { title($0) == "本地" && value($0, "AXValue") as? Int == 1 })
    else { stop("local manager required") }
    print("manager")
    exit(0)
  }
  menu(["文件", "新建项目…"])
  nameNewProject()
  exit(0)
}
if args[1] == "create" {
  newProject()
  exit(0)
}
let main = target()
if args[1] == "probe" {
  print("confirmed")
  exit(0)
}
func luaString(_ raw: String) -> String {
  // A Lua 5.1 decimal escape always consumes three digits. No unquoted data.
  return "\""
    + raw.utf8.map { byte in
      if (32...126).contains(byte) && byte != 34 && byte != 92 {
        return String(UnicodeScalar(byte))
      }
      return String(format: "\\%03d", Int(byte))
    }.joined() + "\""
}
func literal(_ object: Any) -> String {
  if let s = object as? String { return luaString(s) }
  if let n = object as? NSNumber {
    if CFGetTypeID(n) == CFBooleanGetTypeID() { return n.boolValue ? "true" : "false" }
    return n.stringValue
  }
  if let list = object as? [Any] { return "{" + list.map(literal).joined(separator: ",") + "}" }
  if let dict = object as? [String: Any] {
    return "{"
      + dict.keys.sorted().map { "[" + luaString($0) + "]=" + literal(dict[$0]!) }.joined(
        separator: ",") + "}"
  }
  stop("invalid input")
}
func send(_ script: String, _ token: String) -> String {
  _ = target()
  guard windows().count == 2 else { stop("unexpected dialog") }
  let console = unique(
    windows().filter {
      title($0).isEmpty && children($0).filter { role($0) == "AXTextArea" }.count == 2
    }, "console required")
  let fields = children(console).filter { role($0) == "AXTextArea" }
  guard content(fields[0]).isEmpty else { stop("console occupied") }
  let old = content(fields[1])
  guard !old.contains(token) else { stop("stale nonce") }
  _ = AXUIElementPerformAction(console, kAXRaiseAction as CFString)
  usleep(120000)
  _ = AXUIElementSetAttributeValue(fields[0], kAXFocusedAttribute as CFString, kCFBooleanTrue)
  guard value(fields[0], "AXFocused") as? Bool == true,
    AXUIElementSetAttributeValue(fields[0], kAXValueAttribute as CFString, script as CFString)
      == .success,
    content(fields[0]) == script
  else { stop("command mismatch") }
  _ = target()
  guard windows().count == 2, value(fields[0], "AXFocused") as? Bool == true,
    content(fields[0]) == script
  else { stop("lost focus") }
  for down in [true, false] {
    guard let key = CGEvent(keyboardEventSource: nil, virtualKey: 36, keyDown: down) else {
      stop("return unavailable")
    }
    key.postToPid(app.processIdentifier)
    usleep(40000)
  }
  for _ in 0..<240 {
    usleep(100000)
    checkedSession()
    let output = content(fields[1])
    if let range = output.range(of: token), let end = output[range.upperBound...].range(of: "/END")
    {
      return String(output[range.lowerBound..<end.upperBound])
    }
  }
  stop("receipt timeout")
}
if args[1] == "call" {
  let bytes = FileHandle.standardInput.readDataToEndOfFile()
  guard let q = try JSONSerialization.jsonObject(with: bytes) as? [String: Any],
    let request = q["request"] as? String,
    request.range(of: "^[a-f0-9]{32}$", options: .regularExpression) != nil,
    q["project"] as? String == project
  else { stop("invalid request") }
  let bootstrap = ["bind", "prepare", "confirmImport"].contains(q["step"] as? String ?? "")
  guard bootstrap || !children(main).contains(where: { ["经过编辑", "Edited"].contains(content($0)) })
  else {
    stop("unsaved changes in task project")
  }
  if windows().count == 1 {
    menu(["工作区", "控制台"])
    usleep(650000)
  }
  let nonce = UUID().uuidString
  let challenge = "local id=\"" + nonce + "\" print(\"DAC\"..id..\"/END\")"
  _ = send(challenge, "DAC" + nonce)
  let src = URL(fileURLWithPath: #filePath).deletingLastPathComponent().appendingPathComponent(
    "control.lua")
  var program = try String(contentsOf: src, encoding: .utf8)
  if q["headline"] != nil {
    let file = src.deletingLastPathComponent().appendingPathComponent("headline.lua")
    program = program.replacingOccurrences(
      of: "--@headline", with: try String(contentsOf: file, encoding: .utf8))
  }
  if q["captions"] != nil {
    let file = src.deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent(
      "subtitle_style/captions.lua")
    program = program.replacingOccurrences(
      of: "--@captions", with: try String(contentsOf: file, encoding: .utf8))
  }
  if q["moves"] != nil {
    let file = src.deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent(
      "smart_reframe/native.lua")
    program = program.replacingOccurrences(
      of: "--@moves", with: try String(contentsOf: file, encoding: .utf8))
  }
  if q["portraits"] != nil {
    let file = src.deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent(
      "portrait_enhance/native.lua")
    program = program.replacingOccurrences(
      of: "--@portraits", with: try String(contentsOf: file, encoding: .utf8))
  }
  if q["cards"] != nil {
    let file = src.deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent(
      "visual_insert/native.lua")
    program = program.replacingOccurrences(
      of: "--@cards", with: try String(contentsOf: file, encoding: .utf8))
  }
  if q["step"] as? String == "layoutTrial" {
    let file = src.deletingLastPathComponent().appendingPathComponent("layout_trial.lua")
    program = program.replacingOccurrences(
      of: "--@layoutTrial", with: try String(contentsOf: file, encoding: .utf8))
  }
  if q["motion"] != nil {
    let file = src.deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent(
      "motion_effects/native.lua")
    program = program.replacingOccurrences(
      of: "--@motion", with: try String(contentsOf: file, encoding: .utf8))
  }
  if q["sound"] != nil {
    let file = src.deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent(
      "audio_mix/native.lua")
    program = program.replacingOccurrences(
      of: "--@sound", with: try String(contentsOf: file, encoding: .utf8))
  }
  if q["colors"] != nil {
    let file = src.deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent(
      "color_grade/native.lua")
    program = program.replacingOccurrences(
      of: "--@colors", with: try String(contentsOf: file, encoding: .utf8))
  }
  let body = program.split(separator: "\n").filter {
    !$0.trimmingCharacters(in: .whitespaces).hasPrefix("--")
  }.joined(separator: " ")
  let line = "do local q=" + literal(q) + " " + body + " end"
  print(send(line, "DAC2/" + request + "/"))
  exit(0)
}
stop("unknown action")
