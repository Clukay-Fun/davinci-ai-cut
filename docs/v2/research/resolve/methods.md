# 连接、输入及前台辅助验证脚本

仅供审查。保留当时实验代码，路径、字幕和图卡正文已脱敏。路径代号见[归档说明](../../README.md)。这些片段会生成本地文件或控制前台界面，不能当作仓库命令执行。Lua 归档副本见 [onepass.lua](onepass.lua) 及[接口记录](calls.md)。

## 外部 Python 与菜单 Python 尝试

### external-py

原文件 `resolve/external.py`

```python
"""With Resolve running, query the officially supplied module. Read-only."""

import sys

sys.path.insert(0, "<RESOLVE_DEVELOPER>/Scripting/Modules")
import DaVinciResolveScript as d

print("client", sys.version, d.__file__)
r = d.scriptapp("Resolve")
print("scriptapp(Resolve)", r)
if r:
    print("app", r.GetProductName(), r.GetVersionString(), r.GetCurrentPage())
```

### menu-python-py

原文件 `resolve/menu-python.py`

```python
# A one-shot marker probe on the lab only, invoked from Workspace > Scripts.
import sys

print("V2 PYTHON", sys.version)
p = resolve.GetProjectManager().GetCurrentProject()
if p and p.GetName() == "V2_Lab_1226":
    t = p.GetCurrentTimeline()
    if t and t.GetName() == "V2_324":
        print("V2 PYTHON marker", t.AddMarker(102, "Blue", "Py lab", sys.version, 1, "V2_PY_1226"))
```

## 短时间线、试音与图卡输入

### make-inputs-py

原文件 `resolve/make-inputs.py`

```python
"""Create a disposable window into the existing cut. No video encode or source changes."""

from pathlib import Path
import wave, math, struct, hashlib, xml.etree.ElementTree as ET
from fractions import Fraction
from urllib.parse import urlsplit, unquote

out = Path(__file__).resolve().parent
source = Path("<REPO>/workspace/goal-20261226/20261216")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


rough = source / "rough.fcpxml"
assert sha(rough) == "a5e5b0aae73b3b9779b4c3124c58760db587b39990a49319119a81884a9a2872"
xml = ET.parse(rough)
media = Path(unquote(urlsplit(xml.find(".//media-rep").get("src")).path))
assert sha(media) == "c3e1b27718e74019a556f29d7039b81111c25b88ea9b251af4874bedc4491237"
srt = source / "pr6-fix/20261216_portrait_v2.srt"
assert sha(srt) == "ab9ccc161d21ce2d3875e81e3a9f74460362f88da4372bdad606ebfd7cf94cd4"
for p in (rough, srt):
    print(p.name, sha(p))
print(media.name, sha(media))
xml.find(".//project").set("name", "V2_324")
seq = xml.find(".//sequence")
seq.set("duration", "54/5s")
sp = seq.find("spine")
for clip in list(sp)[3:]:
    sp.remove(clip)
sp[2].set("duration", "311/30s")
assert sum(Fraction(el.get("duration")[:-1]) for el in sp) * 30 == 324
(out / "V2_324.fcpxml").write_text(
    '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n'
    + ET.tostring(xml.getroot(), encoding="unicode")
)
(out / "reference.srt").write_text("\n\n".join(srt.read_text().split("\n\n")[:5]) + "\n")
# A constant calibration sine. Discrete amplitude steps are left to Resolve.
with wave.open(str(out / "calibration.wav"), "w") as w:
    w.setparams((2, 2, 48000, 0, "NONE", ""))
    n = 324 * 1600
    for i in range(n):
        v = round(
            3276.7 * math.sin(2 * math.pi * 997 * i / 48000) * min(1, i / 960, (n - 1 - i) / 960)
        )
        w.writeframesraw(struct.pack("<hh", v, v))
with (out / "LabWarm.cube").open("w") as f:
    f.write('TITLE "LabWarm"\nLUT_3D_SIZE 17\n')
    for b in range(17):
        for g in range(17):
            for r in range(17):
                f.write(f"{min(1, r / 16 * 1.025):.7f} {g / 16:.7f} {b / 16 * 0.94:.7f}\n")
```

### card-swift

原文件 `resolve/card.swift`

```swift
import AppKit
// Standalone local compositing fixture. Transparent pixels test the inserted PNG, not the subtitles.
let box=NSRect(x:0,y:0,width:1080,height:1920)
let img=NSBitmapImageRep(bitmapDataPlanes:nil,pixelsWide:1080,pixelsHigh:1920,bitsPerSample:8,samplesPerPixel:4,hasAlpha:true,isPlanar:false,colorSpaceName:.deviceRGB,bytesPerRow:0,bitsPerPixel:0)!
let ctx=NSGraphicsContext(bitmapImageRep:img)!
NSGraphicsContext.current=ctx
NSColor.clear.setFill();box.fill()
let ink=NSColor(deviceRed:0.09,green:0.15,blue:0.23,alpha:0.95)
let gold=NSColor(deviceRed:1,green:0.78,blue:0.35,alpha:1)
ink.setFill();NSBezierPath(roundedRect:NSRect(x:161,y:1580,width:758,height:166),xRadius:25,yRadius:25).fill()
gold.setFill();NSBezierPath(roundedRect:NSRect(x:201,y:1622,width:8,height:82),xRadius:4,yRadius:4).fill()
let cap=NSFont(name:"PingFangSC-Semibold",size:52) ?? NSFont.systemFont(ofSize:52)
("字字字字" as NSString).draw(at:NSPoint(x:246,y:1629),withAttributes:[.font:cap,.foregroundColor:NSColor.white])
let line=NSBezierPath();line.lineWidth=6; gold.setStroke();line.move(to:.init(x:504,y:1663));line.line(to:.init(x:580,y:1663));line.line(to:.init(x:560,y:1683));line.move(to:.init(x:580,y:1663));line.line(to:.init(x:560,y:1643));line.stroke()
("字字字字" as NSString).draw(at:NSPoint(x:631,y:1629),withAttributes:[.font:cap,.foregroundColor:gold])
ctx.flushGraphics()
try img.representation(using:.png,properties:[:])!.write(to:URL(fileURLWithPath:"card.png"))
```

## macOS 辅助功能和前台保护

### probe-ui-swift

原文件 `resolve/probe-ui.swift`

```swift
import AppKit
import ApplicationServices
let args=CommandLine.arguments
guard let app=NSWorkspace.shared.runningApplications.first(where: {$0.localizedName=="DaVinci Resolve" || $0.bundleIdentifier=="com.blackmagic-design.DaVinciResolve"}) else {print("not running");exit(1)}
let pid=app.processIdentifier
let ax=AXUIElementCreateApplication(pid)
func attr(_ el:AXUIElement,_ name:String)->CFTypeRef?{
 var v:CFTypeRef?
 guard AXUIElementCopyAttributeValue(el,name as CFString,&v) == .success else{return nil}
 return v
}
func kids(_ el:AXUIElement)->[AXUIElement]{attr(el,"AXChildren") as? [AXUIElement] ?? []}
func title(_ el:AXUIElement)->String{attr(el,"AXTitle") as? String ?? ""}
func role(_ el:AXUIElement)->String{attr(el,"AXRole") as? String ?? ""}
guard let menu=attr(ax,"AXMenuBar") else { print("AXMenuBar unavailable");exit(2) }
let windows=attr(ax,"AXWindows") as? [AXUIElement] ?? []
let names=kids(menu as! AXUIElement).map(title)
if args.count==1{
 print("Bundle",app.bundleIdentifier!,pid, "AX",AXIsProcessTrusted(),"capture",CGPreflightScreenCaptureAccess(),"active",app.isActive)
 print(names)
 for w in windows {print("window:",role(w),title(w),kids(w).count)}
 for w in CGWindowListCopyWindowInfo(.optionOnScreenOnly,kCGNullWindowID) as! [[String:Any]] where w["kCGWindowOwnerPID"] as? Int32 == pid {print(w["kCGWindowNumber"]!,w["kCGWindowName"] ?? "",w["kCGWindowBounds"]!)}
} else if args[1]=="show" {
 app.activate(options: [])
} else if args[1]=="inspect"{
 func walk(_ el:AXUIElement,_ dep:Int){
   if dep<5 {print(String(repeating:" ",count:dep), role(el),title(el),attr(el,"AXDescription") as? String ?? ""); for c in kids(el).prefix(16){walk(c,dep+1)}}
 }
 for w in windows.prefix(2){walk(w,0)}
} else if args[1]=="menu" || args[1]=="press" {
 var elems=kids(menu as! AXUIElement)
 var current: AXUIElement?
 for key in args.dropFirst(2){
   guard let next=elems.first(where:{title($0)==key}) else{ print("No such menu",key,elems.map(title));exit(2)}
   current=next
   elems=kids(next).flatMap{role($0)=="AXMenu" ? kids($0) : [$0]}
 }
 if args[1]=="press", let el=current {print("press",title(el),AXUIElementPerformAction(el,kAXPressAction as CFString).rawValue)}
 else {for el in elems {print(title(el),attr(el,"AXEnabled") ?? "?",kids(el).count)}}
}
if args.count>2 && args[1]=="button" {
 func find(_ el:AXUIElement,_ depth:Int)->AXUIElement?{
   if role(el)=="AXButton" && title(el)==args[2] {return el}
   if depth<6 {for c in kids(el) {if let item=find(c,depth+1) {return item}}}
   return nil
 }
 if let w=windows.first, let el=find(w,0){print("button",title(el),AXUIElementPerformAction(el,kAXPressAction as CFString).rawValue)}
}
if args.count>2 && args[1]=="name", let win=windows.first, title(win)=="新建项目", let field=kids(win).first(where:{role($0)=="AXTextField"}) {
 print("before:",attr(field,"AXValue") ?? "")
 print("set:",AXUIElementSetAttributeValue(field,kAXValueAttribute as CFString,args[2] as CFString).rawValue)
 print("after:",attr(field,"AXValue") ?? "")
}
if args.count>=2 && args[1]=="console", let w=windows.first, title(w).isEmpty {
 let fields=kids(w).filter{role($0)=="AXTextArea"}
 if fields.count==2 {
   for el in fields { print("content",attr(el,"AXFocused") ?? "-", String((attr(el,"AXValue") as? String ?? "").suffix(120000))) }
   if args.count>2, let field=fields.first {
     AXUIElementPerformAction(w,kAXRaiseAction as CFString)
     usleep(130000)
     _ = AXUIElementSetAttributeValue(field,kAXFocusedAttribute as CFString,kCFBooleanTrue)
     guard attr(field,"AXFocused") as? Bool == true else {print("focus failed");exit(4)}
     print("set",AXUIElementSetAttributeValue(field,kAXValueAttribute as CFString,args[2] as CFString).rawValue)
     print("new value",attr(field,"AXValue") ?? "-")
   }
 }
}
if args.count>1 && args[1]=="side", let w=windows.first, title(w).isEmpty, kids(w).filter({role($0)=="AXTextArea"}).count==2 {
 var p=CGPoint(x:783,y:38)
 let pos=AXValueCreate(.cgPoint,&p)!
 print("move",AXUIElementSetAttributeValue(w,kAXPositionAttribute as CFString,pos).rawValue)
}
```

### keys-swift

原文件 `resolve/keys.swift`

```swift
import AppKit
import CoreGraphics
guard let a=NSWorkspace.shared.frontmostApplication, a.bundleIdentifier=="com.blackmagic-design.DaVinciResolve" else { print("Resolve not frontmost");exit(2)}
for op in CommandLine.arguments.dropFirst(){
 let code=CGKeyCode(op) ?? 0
 for dn in [true,false]{
   let e=CGEvent(keyboardEventSource:nil,virtualKey:code,keyDown:dn)!
   if op.hasPrefix("text=") {
    let chars=Array(op.dropFirst(5).utf16)
    e.keyboardSetUnicodeString(stringLength: chars.count, unicodeString: chars)
   }
   if op=="cmdA" {e.flags = .maskCommand}
   e.post(tap:.cghidEventTap)
   usleep(40000)
 }
 usleep(140000)
}
```

### call-sh

原文件 `resolve/call.sh`

```bash
#!/bin/bash
set -eu
cd "$(dirname "$0")"
pgrep -ix Resolve >/dev/null || exit 1
open -a "DaVinci Resolve"
sleep .48
line=$(sed -e '/^[[:space:]]*--/d' "$1" | tr '\n' ' ')
result=$(./gui console "$line" | tail -2)
[[ "$result" = "set 0"$'\n'"new value $line" ]] || { echo 'No exact read-back of the Resolve Console field. Stopped.'; exit 1; }
./keys 36
sleep "${2:-0.6}"
./gui console | sed -n '/^content 0 /,$p' | sed '1s/^content 0 //' > console-snapshot.txt
awk '/^Lua> /{s="";next} {s=s $0 "\n"} END{printf "%s",s}' console-snapshot.txt | tee "${1%.lua}.log" | tail -c "${3:-1600}"
```
