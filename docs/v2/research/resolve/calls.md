# Resolve 接口调用和失败记录

以下为实际运行输出。按测试目的合并原文件，保留返回值、时基、节点与关键帧，去掉行尾空白并隐去本机路径、UUID、地址和字幕正文。原控制台有些字段名和首个值紧邻。A/B 及单次执行使用相同的回读逻辑，副本的工程名、目标时间线不同。`Complete` 只表示作业结束。见[矩阵](../resolve-capability-matrix.csv)及[实测报告](../resolve-technical-report.md)。

## 内外部连接与菜单

### local-api-txt

原文件 `evidence/local-api.txt`

```text
ProductName:		macOS
ProductVersion:		27.2.1
BuildVersion:		26B131
arm64
Apple M2
4712c4ba66e41d3ddcf63170cd2069a5cc59bcb0205cc15c4fc76cf77409f154  Scripting/README.md
cf6fff2086d84cc5415407858cdc1a2e1c4b3990a0f3a5732d55354d20d3cb9f  Scripting/DaVinciResolveScript.pyi
86c2c17e4e963dba972b2482201519d9443d217eed79173e38f7bace2fef7c40  Fusion/FusionToolReference.md
f6aff778105af964e46d556f2855715d56a19075f6e1d1d0a5e7ef80ba9c7009  Fusion/FusionTools.md
2350:	def AddRenderJob(self) -> str:
2503:	def ImportTimelineFromFile(self, filePath: str, importOptions: ImportOptions | None = None) -> Timeline:
2914:	def GetNodeGraph(self) -> Graph:
2932:	def GetVoiceIsolationState(self, trackIndex: int) -> VoiceIsolationState:
2950:	def AddTransition(self, transitionOptions: TransitionOptions) -> TimelineItem | None:
3058:	def SetProperties(self, properties: TimelineItemProperties) -> bool:
3097:	def ImportFusionComp(self, path: str) -> FusionComp:
3127:	def SetCDL(self, CDL: CDL) -> bool:
3130:	def GetCDL(self, nodeIndex: int) -> CDL:
3208:	def GetNodeGraph(self, layerIdx: int | None = None) -> Graph:
3253:	def GetVoiceIsolationState(self) -> VoiceIsolationState:
3559:	def ExportStills(self, galleryStill: list[GalleryStill], folderPath: str, filePrefix: str, format: str) -> bool:
3571:	def SetLUT(self, nodeIndex: int, lutPath: str) -> bool:
3574:	def GetLUT(self, nodeIndex: int) -> str:
3586:	def SetNodeLabel(self, nodeIndex: int, label: str) -> bool:
3598:	def SetNodeEnabled(self, nodeIndex: int, isEnabled: bool) -> bool:
3601:	def GetNodeEnabled(self, nodeIndex: int) -> bool:
3607:	def ApplyGradeFromDRX(self, path: str, gradeMode: int, applyToAllLayers = False, keyframeMode = Resolve.KEYFRAME_MODE_ALL) -> bool:
3673:	def GetNodeGraph(self) -> Graph:
3721:	def ImportFusionComp(self, path: str) -> FusionComp:
3781:	def SetCDL(self, CDL: CDL) -> bool:
3784:	def GetCDL(self, nodeIndex: int) -> CDL:
3787:	def GetNodeGraph(self, layerIdx: int | None = None) -> Graph:
3829:	def SetProperties(self, properties: PhotoAlbumItemProperties) -> bool:
```

### external-log

原文件 `evidence/external.log`

```text
client 3.12.13 (main, Mar 25 2026, 03:16:06) [Clang 22.1.1 ] <FUSION_LIB>/fusionscript.so
scriptapp(Resolve) None
client 3.12.13 (main, Mar 25 2026, 03:16:06) [Clang 22.1.1 ] <FUSION_LIB>/fusionscript.so
scriptapp(Resolve) None
```

### python314-log

原文件 `evidence/python314.log`

```text
3.14.4 (main, Apr 14 2026, 14:46:33) [Clang 22.1.3 ] None
```

### external-lua-log

原文件 `evidence/external-lua.log`

```text
DaVinci Resolve Script Interpreter
Copyright (C) 2005 - 2026 Blackmagic Design Pty. Ltd.

shellLua 5.1	table	nil
official scriptappnil
```

### applescript-version-log

原文件 `evidence/applescript-version.log`

```text
21.2.2
```

### scripts-menu-log

原文件 `evidence/scripts-menu.log`

```text
V2_Probe_1226 1 0
Comp 1 1
Edit 1 1
Deliver 1 1
```

### connect-log

原文件 `resolve/connect.log` · [对应逻辑](connect.lua)

```text
START V2Lua 5.1	userdata	userdata	table	nil	nil	nil
versionDaVinci Resolve	21.2.2.9	cut
projectV2_Lab_1226	0
END V2
```

### markers-log

原文件 `resolve/markers.log` · [对应逻辑](markers.lua)

```text
交叉叠化transition	122	129	0
card.pngvideo	122	272	1
markertrue
```

### oncolor-log

原文件 `resolve/oncolor.log` · [对应逻辑](oncolor.lua)

```text
menuWasRuntrue
marker removedtrue
colortrue
seektrue	13	1
```

## 导入、时基与字幕

### import-log

原文件 `resolve/import.log` · [对应逻辑](import.lua)

```text
formattrue	true	true
originalnil	nil
labnil	nil
SAVEtrue
```

### conform-log

原文件 `resolve/conform.log` · [对应逻辑](conform.lua)

```text
ImportMedia1
source1080x1920	30	H.265 Main 10 L4.0
importBaseline	Baseline	1263
currenttrue	0	30	1080	1920
importV2_324	V2_324	324
currenttrue	0	30	1080	1920
SAVEtrue
```

### check-log

原文件 `resolve/check.log` · [对应逻辑](check.lua)

```text
timelineBaseline	1263
video0	1	0	1	20261216.mov
video1	13	88	12	20261216.mov
video13	653	284	640	20261216.mov
video653	1262	928	609	20261216.mov
video1262	1263	1584	1	20261216.mov
audio0	1	0	1	20261216.mov
audio1	13	88	12	20261216.mov
audio13	653	284	640	20261216.mov
audio653	1262	928	609	20261216.mov
audio1262	1263	1584	1	20261216.mov
timelineV2_324	324
video0	1	0	1	20261216.mov
video1	13	88	12	20261216.mov
video13	324	284	311	20261216.mov
audio0	1	0	1	20261216.mov
audio1	13	88	12	20261216.mov
audio13	324	284	311	20261216.mov
activetrue	0
compComposition (<ADDRESS>) [App: 'Resolve' on <LOCAL>, UUID: <UUID>]
COMPN_GlobalEnd1301
COMPN_RenderStartTime0
COMPN_RenderEndTime310
COMPN_RenderStart0
COMPN_RenderEnd310
COMPN_GlobalStart-284
toolMediaIn1
toolMediaOut1
savetrue
```

### textbuild-log

原文件 `resolve/textbuild.log` · [对应逻辑](textdemo.lua)

```text
TXT GlobalStart=-284 RenderStart=0 RenderEnd=310 effectiveStart=0 first=5
TXT output=VCCue5Mix
TXT amount=30万元 font=Source Han Serif SC style=Bold size=0.084 rgb=1,0.69,0.145
TXT keys VCLead.End 4=0,5=0.125,11=0.125,12=0.25,16=0.25,17=0.375,24=0.375,25=0.5,33=0.5,34=0.625,45=0.625,46=0.75,51=0.75,52=0.875,56=0.875,57=1
TXT keys VCAmount.End 65=0,66=0.25,69=0.25,70=0.5,74=0.5,75=0.75,79=0.75,80=1
TXT keys VCAmount.Size 66=0.071,71=0.093,78=0.084
TXT keys VCPlateMask.Width 5=0.22,12=0.76,20=0.72,102=0.72,107=0.57,135=0.57,145=0.53,195=0.53,202=0.64,230=0.64,237=0.58,310=0.58
TXT keys VCLeadMix.Blend 4=0,5=1,101=1,102=0
TXT keys VCCue5Mix.Blend 236=0,237=1,310=1,311=0
TXT gate VCLeadMix timeline=[18,115) edge samples=0,1,1,0
TXT gate VCCue2Mix timeline=[120,148) edge samples=0,1,1,0
TXT gate VCCue3Mix timeline=[158,209) edge samples=0,1,1,0
TXT gate VCCue4Mix timeline=[209,243) edge samples=0,1,1,0
TXT gate VCCue5Mix timeline=[250,324) edge samples=0,1,1,0
DEMOtrue	true
SAVEtrue
```

### diagnose-log

原文件 `resolve/diagnose.log` · [对应逻辑](diagnose.lua)

```text
pagedeliver
loadtrue
time95	0	VCCue5Mix
Scaling2
ResizeFilter0
TransformEnabledtrue
CroppingEnabledtrue
DynamicZoomEnabledfalse
CompositeEnabledtrue
LensCorrectionEnabledtrue
RetimeAndScalingEnabledtrue
CropSoftness0
FlipXfalse
Opacity100
Pan6
Tilt12
ZoomX1.045
ZoomY1.045
ZoomGangtrue
RotationAngle0
AnchorPointX0
AnchorPointY0
Pitch0
Yaw0
CropLeft4
CropRight4
CropTop0
CropBottom0
FlipYfalse
CropRetainfalse
DynamicZoomEase0
CompositeMode0
Distortion0
RetimeProcess0
MotionEstimation0
COMPB_HiQtrue
COMPB_MotionBlurtrue
COMPB_Proxyfalse
COMPB_Renderingfalse
COMPB_Modifiedfalse
COMPB_Lockedfalse
COMPB_LoopPlaytrue
setting1920	30
fusiontrue
```

### test2-log

原文件 `resolve/test2.log`

```text
currentComposition (<ADDRESS>) [App: 'Resolve' on <LOCAL>, UUID: <UUID>]	Composition (<ADDRESS>) [App: 'Resolve' on <LOCAL>, UUID: <UUID>]	false
updatedtrue	true
pagetrue
```

### comp-empty-log

原文件 `resolve/comp-empty.log` · [对应逻辑](comp-empty.lua)

```text
before20261216.mov	0
aftertrue	1	Composition 1
amount30万元	0.16
powergrade albums1
automationnil	nil	nil
fairlighttrue
```

### formattest-log

原文件 `resolve/formattest.log` · [对应逻辑](formattest.lua)

```text
sourceFormatTests	1
comptrue	1	Composition 1
comp-content30万元	0.16	0.101
settingtrue	true	样式回读	0.062	0.75
CLStrue	StyledTextCLS	高亮30万元	nil	nil
CLS inputSelectTextLabel	Number
CLS inputSelect	Number
CLS inputSelectElement	Number
CLS inputCharacterLevelStyling	StyledText
CLS inputClearSelectedStyling	Number
format checktrue	nil
```

## 画面变换与叠层

### layers-log

原文件 `resolve/layers.log` · [对应逻辑](layers.lua)

```text
trackaudio	true
placedcalibration.wav	0	324	324
gaintrue	-14
trackvideo	true
placedcard.png	122	272	150
card1	0	149
nodesMediaIn1
nodesMediaOut1
savetrue	324
```

### picture-log

原文件 `resolve/picture.log` · [对应逻辑](picture.lua)

```text
picture122	0.65	0
picture126	1.1483427995698	0.5
picture132	1.04	1
picture139	1	1
picture203	1	1
picture210	1.0809716192334	0.41666666666667
picture215	0.79	0
picture271	0.79	0
buildtrue	nil
loadtrue
exporttrue
transitiontransition	交叉叠化	7
savetrue
```

### refine-log

原文件 `resolve/refine.log` · [对应逻辑](refine.lua)

```text
picture122	0.65	0
picture126	0.78986626566443	0.5
picture132	1.04	1
picture139	1	1
picture203	1	1
picture210	0.85797087650867	0.41666666666667
picture215	0.79	0
picture271	0.79	0
exporttrue
edit-cdltrue	1.024000 1.012000 0.996000
savetrue
```

### motion-log

原文件 `resolve/motion.log` · [对应逻辑](motion.lua)

```text
LUT-temp-endtrue
01
521
651.0241812789352
761.043
1041.043
1211
3101
edgeEmphasis
transformtrue	nil
exporttrue
Savetrue	true
edittrue
```

## 调色、窗口与跟踪

### probe-log

原文件 `resolve/probe.log` · [对应逻辑](probe.lua)

```text
Graph1		true	nil	nil	nil
CDLSaturation	1
CDLOffset	0.000000 0.000000 0.000000
CDLSlope	1.000000 1.000000 1.000000
CDLNodeIndex	1
CDLPower	1.000000 1.000000 1.000000
audio3	1
vol0	nil	nil
CODECH.265	H265
CODECYUV 422 10-bit	APVYUV422_10
CODECH.264	H264
powergrades0
current00:00:03:18	13
toolsfunction	function	function	nil	nil
```

### grade-log

原文件 `resolve/grade.log` · [对应逻辑](grade.lua)

```text
png pretrue
zoomtrue
sizeCroppingEnabled	true
sizeCropTop	0
sizeCropBottom	0
sizeCropSoftness	0
sizeCropRetain	false
sizeZoomX	1.045
sizePan	6
sizeTilt	12
sizeCropLeft	4
sizeCropRight	4
labeltrue	Lab Balance 01
cdltrue
readbackSaturation	1.0449999570847
readbackOffset	0.004000 0.004000 0.004000
readbackSlope	1.034000 1.012000 0.996000
readbackNodeIndex	1
readbackPower	1.020000 1.020000 1.020000
graphLab Balance 01	true	一级平衡,饱和度，色相与亮度 混合
savetrue
export-comptrue
colortrue
```

### nodes-menu-txt

原文件 `evidence/nodes-menu.txt`

```text
Switch to Node Layer 1 1
上一个节点 1 0
下一个节点 1 0
 0 0
添加串行节点 1 0
在当前节点前添加串行节点 1 0
添加并行节点 1 0
添加图层节点 1 0
附加节点 1 0
添加外部节点 1 0
添加分离器/结合器节点 1 0
 0 0
添加带有圆形窗口的串行节点 1 0
添加带有四边形窗口的串行节点 1 0
添加带有多边形窗口的串行节点 1 0
添加带有曲线窗口的串行节点 1 0
 0 0
启用/禁用所选节点 1 0
启用/禁用所有节点 1 0
 0 0
提取当前节点 1 0
删除当前节点 1 0
 0 0
为所选节点添加标签 1 0
```

### node-before-log

原文件 `resolve/node-before.log`

```text
colorclipcolor	00:00:03:16	13	1
1Lab Balance 01	true		一级平衡,饱和度，色相与亮度 混合
```

### node-action-log

原文件 `resolve/node-action.log`

```text
press 添加带有圆形窗口的串行节点 0
```

### node-after-log

原文件 `resolve/node-after.log`

```text
colorclipcolor	00:00:03:16	13	2
1Lab Balance 01	true		一级平衡,饱和度，色相与亮度 混合
2	true		窗口
```

### window-log

原文件 `resolve/window.log` · [对应逻辑](window.lua)

```text
newnametrue	Window Soft Lift
adjusttrue
windowWindow Soft Lift	1.009000 1.009000 1.009000	true	一级平衡,饱和度，色相与亮度 混合,窗口
savetrue
```

### still-log

原文件 `resolve/still.log` · [对应逻辑](still.lua)

```text
current00:00:03:18	13
grabtrue
drxtrue
OUTPUTtrue
LUT absolutefalse
FX56
categoryaudio
nameChain FX
idAudio FX/Fairlight FX/Chain FX
categoryaudio
nameChorus
idAudio FX/Fairlight FX/Chorus
categoryaudio
nameDe-Esser
idAudio FX/Fairlight FX/De-Esser
```

### gradeexport-log

原文件 `resolve/gradeexport.log` · [对应逻辑](gradeexport.lua)

```text
DRX-Windowtrue
window resulttrue
nodes after V11
snapshottrue
```

### lut-log

原文件 `resolve/lut.log` · [对应逻辑](lut.lua)

```text
refreshtrue
relativetrue	V2_Lab_1226/LabWarm.cube
gain functionnil	nil	nil
enable toggletrue	false	true	true
replacetrue
after2		Window Soft Lift	一级平衡,饱和度，色相与亮度 混合,窗口
savetrue
```

### wheelread-log

原文件 `resolve/wheelread.log`

```text
tc00:00:03:22	2	一级平衡,饱和度，色相与亮度 混合,窗口,跟踪
DRXtrue
```

### track-forward-log

原文件 `resolve/track-forward.log`

```text
press 向前跟踪 0
```

### trackread-log

原文件 `resolve/trackread.log` · [对应逻辑](trackread.lua)

```text
tc00:00:03:22	2	一级平衡,饱和度，色相与亮度 混合,窗口,跟踪
DRXtrue
```

### track-stop-txt

原文件 `evidence/track-stop.txt`

```text
<ADDRESS>    | SyManager.ObjectTracking | INFO  | 2026-12-26 23:47:45,325 | Starting object tracking
<ADDRESS>    | SyManager.ObjectTracking | INFO  | 2026-12-26 23:47:45,325 | Start Object Tracker: tracking frames from 106 to 323, tracking mode 0
<ADDRESS>    | SyManager.ObjectTracking | INFO  | 2026-12-26 23:47:45,367 | Tracking stopped due to insufficient number of tracking features.
```

## 音轨与效果器

### extras-log

原文件 `resolve/extras.log` · [对应逻辑](extras.lua)

```text
eqAudio FX/Fairlight FX/Fairlight EQ	true
dialogueAudio FX/Fairlight FX/Dialogue Processor	true
disable demotrue	false
voicefalse
isolationnil	nil
CDL	1.000000 1.000000 1.000000	1		1
DRXtrue
CDLLab Balance 01	1.034000 1.012000 0.996000	1.0449999570847		1
renametrue
edit-cdlfalse
CDLDRX restored 02	1.034000 1.012000 0.996000	1.0449999570847		1
savetrue
```

### audio-automation-log

原文件 `resolve/audio-automation.log` · [对应逻辑](audio-automation.lua)

```text
testcalibration.wav	-20
audio fade交叉淡变 0dB	312	12
shared album0
colortrue
true
```

### fairlight-menu-txt

原文件 `evidence/fairlight-menu.txt`

```text
全部设为读取 1 0
 0 0
跟随编辑 1 0
 0 0
穿插入点 1 0
穿插出点 1 0
自动穿插 1 1
有效范围 1 1
 0 0
写入 1 1
 0 0
填充范围 1 0
滑奏范围 1 0
加入混音 1 0
 0 0
复制 1 0
粘贴 1 0
擦除 1 0
 0 0
混音列表… 1 0
```

## 项目重开、修改及重渲染

### beforeclose-log

原文件 `resolve/beforeclose.log` · [对应逻辑](read.lua)

```text
projectV2_Lab_1226	V2_324	0	324
counts2	2	2
clip1	0	1	2
node1	Lab Balance 01	true	1.034000 1.012000 0.996000	0.004000 0.004000 0.004000	1.020000 1.020000 1.020000	1.0449999570847	lut		tools	一级平衡,饱和度，色相与亮度 混合
node2	Window Soft Lift	true	1.009000 1.009000 1.009000	0.002000 0.002000 0.002000	1.000000 1.000000 1.000000	0.99000000953674	lut		tools	一级平衡,饱和度，色相与亮度 混合,窗口
clip2	1	13	1
node1	DRX restored 02	true	1.024000 1.012000 0.996000	0.004000 0.004000 0.004000	1.020000 1.020000 1.020000	1.0349999666214	lut		tools	一级平衡,饱和度，色相与亮度 混合
clip3	13	324	2
node1	Lab Balance 01	true	1.034000 1.012000 0.996000	0.004000 0.004000 0.004000	1.020000 1.020000 1.020000	1.0449999570847	lut		tools	一级平衡,饱和度，色相与亮度 混合
node2	Window Soft Lift	true	1.009000 1.009000 1.009000	0.002000 0.002000 0.002000	1.000000 1.000000 1.000000	0.99000000953674	lut		tools	一级平衡,饱和度，色相与亮度 混合,窗口
crop6	12	1.045	1.045	4	4
TXTVCLead	字字字字字字字字	Source Han Serif SC	0.071	1	1	0.992	1	1
TXTVCAmount	30万元	Source Han Serif SC	0.084	1	0.69	0.145	1	1
TXTVCTail	字字字	Source Han Serif SC	0.071	1	1	1	1	1
TXTVCCue2	字字字字字字	Source Han Serif SC	0.071	1	1	1	1	1
TXTVCCue3	字字字字字
字字字字字	Source Han Serif SC	0.071	1	1	1	1	1
TXTVCCue4	字字字字字字字	Source Han Serif SC	0.071	1	1	1	1	1
TXTVCCue5	字字字字字字
字字字字字字	Source Han Serif SC	0.071	1	1	1	1	1
keyVCLeadMix	Blend	101=1,102=0,4=0,5=1
keyVCAmountMix	Blend	101=1,102=0,65=0,66=1
keyVCCue2Mix	Blend	106=0,107=1,134=1,135=0
keyVCCue3Mix	Blend	144=0,145=1,195=1,196=0
keyVCCue4Mix	Blend	195=0,196=1,229=1,230=0
keyVCCue5Mix	Blend	236=0,237=1,310=1,311=0
keyVCAmount	End	65=0,66=0.25,69=0.25,70=0.5,74=0.5,75=0.75,79=0.75,80=1
keyVCLead	End	11=0.125,12=0.25,16=0.25,17=0.375,24=0.375,25=0.5,33=0.5,34=0.625,45=0.625,46=0.75,4=0,51=0.75,52=0.875,56=0.875,57=1,5=0.125
keyVCAmount	Size	66=0.071,71=0.093,78=0.084
keyEmphasis	Size	0=1,104=1.043,121=1,310=1,52=1,76=1.043
V2transition	交叉叠化	122	129
V2video	card.png	122	272
keyInfoMotion	Size	0=0.65,10=1.04,17=1,81=1,93=0.79
keyInfoFade	Blend	0=0,149=0,81=1,8=1,93=0
FXAudio FX/Fairlight FX/Fairlight EQ	true
FXAudio FX/Fairlight FX/Dialogue Processor	false
tonecalibration.wav	0	324	-14
END-VERIFY
```

### reopen-failure-txt

原文件 `evidence/reopen-failure.txt`

```text
<ADDRESS>    | SyManager.ProjectManager | INFO  | 2026-12-26 23:40:13,777 | Start saving project V2_Lab_1226
<ADDRESS>    | SyManager.ProjectManager | INFO  | 2026-12-26 23:40:13,881 | Saving project took 104 ms
<ADDRESS>    | SyManager.ProjectManager | INFO  | 2026-12-26 23:40:24,387 | Start saving project V2_Lab_1226
<ADDRESS>    | SyManager.ProjectManager | INFO  | 2026-12-26 23:40:24,397 | Saving project took 10 ms
<ADDRESS>    | SyManager.ProjectManager | INFO  | 2026-12-26 23:40:24,505 | Start saving project V2_Lab_1226
<ADDRESS>    | SyManager.ProjectManager | INFO  | 2026-12-26 23:40:24,513 | Saving project took 8 ms
<ADDRESS>    | SyManager.ProjectManager | INFO  | 2026-12-26 23:40:38,973 | Start saving project V2_Lab_1226
<ADDRESS>    | SyManager.ProjectManager | INFO  | 2026-12-26 23:40:38,991 | Saving project took 18 ms
<ADDRESS>    | SyManager.ProjectManager | INFO  | 2026-12-26 23:40:39,026 | Start saving project V2_Lab_1226
<ADDRESS>    | SyManager.ProjectManager | INFO  | 2026-12-26 23:40:39,037 | Saving project took 11 ms
<ADDRESS>    | SyManager.ProjectManager | INFO  | 2026-12-26 23:40:56,566 | Start saving project V2_Lab_1226
<ADDRESS>    | SyManager.ProjectManager | INFO  | 2026-12-26 23:40:56,688 | Saving project took 122 ms
<ADDRESS>    | SyManager.ProjectManager | INFO  | 2026-12-26 23:41:32,512 | Start saving project V2_Lab_1226
<ADDRESS>    | SyManager.ProjectManager | INFO  | 2026-12-26 23:41:32,620 | Saving project took 108 ms
<ADDRESS>    | SyManager.Project    | INFO  | 2026-12-26 23:41:32,802 | Unlock project V2_Lab_1226
<ADDRESS>    | SyManager.ProjectManager | INFO  | 2026-12-26 23:41:33,544 | Loading project (V2_Lab_1226) (UniqueId:<UUID>) from project library (Local Database) took 4
<ADDRESS>    | SyManager.Signals    | INFO  | 2026-12-26 23:41:33,794 | Current project pointer changed to (V2_Lab_1226) from project library (Local Database : Local)
==========[CRASH DUMP]==========
#TIME Sat Dec 26 23:41:34 2026 - Uptime 00:11:53 (hh:mm:ss)
2   libsystem_platform.dylib            <ADDRESS> _sigtramp + 56
13  fusionscript.so                     <ADDRESS> _ZN6Fusion12FusionScript6Thread5StartEv + 92
14  fusionscript.so                     <ADDRESS> _ZN6Fusion8Platform9NewThreadEPFyPvES1_jPy + 408
15  libsystem_pthread.dylib             <ADDRESS> _pthread_start + 136
16  libsystem_pthread.dylib             <ADDRESS> thread_start + 8
Signal Number = 11
```

### after-reopen-log

原文件 `resolve/after-reopen.log` · [对应逻辑](read.lua)

```text
projectV2_Lab_1226	V2_324	0	324
counts2	2	2
clip1	0	1	2
node1	Lab Balance 01	true	1.034000 1.012000 0.996000	0.004000 0.004000 0.004000	1.020000 1.020000 1.020000	1.0449999570847	lut		tools	一级平衡,饱和度，色相与亮度 混合
node2	Window Soft Lift	true	1.009000 1.009000 1.009000	0.002000 0.002000 0.002000	1.000000 1.000000 1.000000	0.99000000953674	lut		tools	一级平衡,饱和度，色相与亮度 混合,窗口
clip2	1	13	1
node1	DRX restored 02	true	1.024000 1.012000 0.996000	0.004000 0.004000 0.004000	1.020000 1.020000 1.020000	1.0349999666214	lut		tools	一级平衡,饱和度，色相与亮度 混合
clip3	13	324	2
node1	Lab Balance 01	true	1.034000 1.012000 0.996000	0.004000 0.004000 0.004000	1.020000 1.020000 1.020000	1.0449999570847	lut		tools	一级平衡,饱和度，色相与亮度 混合
node2	Window Soft Lift	true	1.009000 1.009000 1.009000	0.002000 0.002000 0.002000	1.000000 1.000000 1.000000	0.99000000953674	lut		tools	一级平衡,饱和度，色相与亮度 混合,窗口
crop6	12	1.045	1.045	4	4
TXTVCLead	字字字字字字字字	Source Han Serif SC	0.071	1	1	0.992	1	1
TXTVCAmount	30万元	Source Han Serif SC	0.084	1	0.69	0.145	1	1
TXTVCTail	字字字	Source Han Serif SC	0.071	1	1	1	1	1
TXTVCCue2	字字字字字字	Source Han Serif SC	0.071	1	1	1	1	1
TXTVCCue3	字字字字字
字字字字字	Source Han Serif SC	0.071	1	1	1	1	1
TXTVCCue4	字字字字字字字	Source Han Serif SC	0.071	1	1	1	1	1
TXTVCCue5	字字字字字字
字字字字字字	Source Han Serif SC	0.071	1	1	1	1	1
keyVCLeadMix	Blend	101=1,102=0,4=0,5=1
keyVCAmountMix	Blend	101=1,102=0,65=0,66=1
keyVCCue2Mix	Blend	106=0,107=1,134=1,135=0
keyVCCue3Mix	Blend	144=0,145=1,195=1,196=0
keyVCCue4Mix	Blend	195=0,196=1,229=1,230=0
keyVCCue5Mix	Blend	236=0,237=1,310=1,311=0
keyVCAmount	End	65=0,66=0.25,69=0.25,70=0.5,74=0.5,75=0.75,79=0.75,80=1
keyVCLead	End	11=0.125,12=0.25,16=0.25,17=0.375,24=0.375,25=0.5,33=0.5,34=0.625,45=0.625,46=0.75,4=0,51=0.75,52=0.875,56=0.875,57=1,5=0.125
keyVCAmount	Size	66=0.071,71=0.093,78=0.084
keyEmphasis	Size	0=1,104=1.043,121=1,310=1,52=1,76=1.043
V2transition	交叉叠化	122	129
V2video	card.png	122	272
keyInfoMotion	Size	0=0.65,10=1.04,17=1,81=1,93=0.79
keyInfoFade	Blend	0=0,149=0,81=1,8=1,93=0
FXAudio FX/Fairlight FX/Fairlight EQ	true
FXAudio FX/Fairlight FX/Dialogue Processor	false
tonecalibration.wav	0	324	-14
END-VERIFY
```

### revise-log

原文件 `resolve/revise.log` · [对应逻辑](revise.lua)

```text
before1	0.69	0.145	0.084
after0.16	0.95	0.84	0.101
cdl-old1.034000 1.012000 0.996000	1.0449999570847
changedtrue	true
cdl-newLab Tone B	1.010000 1.008000 1.014000	0.95999997854233
gain edittrue	-20
card adjusttrue	-20
savetrue	true
```

### snapshot-log

原文件 `resolve/snapshot.log` · [对应逻辑](snapshot.lua)

```text
version21.2.2.9	V2_Lab_1226
save Btrue	true
opentrue
seektrue
```

### b-state-log

原文件 `resolve/B-state.log` · [对应逻辑](read.lua)

```text
projectV2_Lab_1226	V2_324	0	324
counts2	2	2
clip1	0	1	2
node1	Lab Balance 01	true	1.034000 1.012000 0.996000	0.004000 0.004000 0.004000	1.020000 1.020000 1.020000	1.0449999570847	lut		tools	一级平衡,饱和度，色相与亮度 混合
node2	Window Soft Lift	true	1.009000 1.009000 1.009000	0.002000 0.002000 0.002000	1.000000 1.000000 1.000000	0.99000000953674	lut		tools	一级平衡,饱和度，色相与亮度 混合,窗口
clip2	1	13	1
node1	DRX restored 02	true	1.024000 1.012000 0.996000	0.004000 0.004000 0.004000	1.020000 1.020000 1.020000	1.0349999666214	lut		tools	一级平衡,饱和度，色相与亮度 混合
clip3	13	324	2
node1	Lab Tone B	true	1.010000 1.008000 1.014000	0.003000 0.003000 0.003000	1.035000 1.035000 1.035000	0.95999997854233	lut		tools	一级平衡,饱和度，色相与亮度 混合
node2	Window Soft Lift	true	1.009000 1.009000 1.009000	0.002000 0.002000 0.002000	1.000000 1.000000 1.000000	0.99000000953674	lut		tools	一级平衡,饱和度，色相与亮度 混合,窗口
crop6	12	1.045	1.045	4	4
TXTVCLead	字字字字字字字字	Source Han Serif SC	0.071	1	1	0.992	1	1
TXTVCAmount	30万元	Source Han Serif SC	0.084	0.16	0.95	0.84	1	1
TXTVCTail	字字字	Source Han Serif SC	0.071	1	1	1	1	1
TXTVCCue2	字字字字字字	Source Han Serif SC	0.071	1	1	1	1	1
TXTVCCue3	字字字字字
字字字字字	Source Han Serif SC	0.071	1	1	1	1	1
TXTVCCue4	字字字字字字字	Source Han Serif SC	0.071	1	1	1	1	1
TXTVCCue5	字字字字字字
字字字字字字	Source Han Serif SC	0.071	1	1	1	1	1
keyVCLeadMix	Blend	101=1,102=0,4=0,5=1
keyVCAmountMix	Blend	101=1,102=0,65=0,66=1
keyVCCue2Mix	Blend	106=0,107=1,134=1,135=0
keyVCCue3Mix	Blend	144=0,145=1,195=1,196=0
keyVCCue4Mix	Blend	195=0,196=1,229=1,230=0
keyVCCue5Mix	Blend	236=0,237=1,310=1,311=0
keyVCAmount	End	65=0,66=0.25,69=0.25,70=0.5,74=0.5,75=0.75,79=0.75,80=1
keyVCLead	End	11=0.125,12=0.25,16=0.25,17=0.375,24=0.375,25=0.5,33=0.5,34=0.625,45=0.625,46=0.75,4=0,51=0.75,52=0.875,56=0.875,57=1,5=0.125
keyVCAmount	Size	66=0.071,71=0.101,78=0.084
keyEmphasis	Size	0=1,104=1.043,121=1,310=1,52=1,76=1.043
V2transition	交叉叠化	122	129
V2video	card.png	122	272
keyInfoMotion	Size	0=0.65,10=1.04,17=1,81=1,93=0.79
keyInfoFade	Blend	0=0,149=0,81=1,8=1,93=0
FXAudio FX/Fairlight FX/Fairlight EQ	true
FXAudio FX/Fairlight FX/Dialogue Processor	false
tonecalibration.wav	0	324	-20
END-VERIFY
```

### renders-log

原文件 `resolve/renders.log`

```text
runningfalse
1testnative.mp4	Complete	100	nil

runningfalse
1testnative.mp4	Complete	100	nil
2proof.mp4	Complete	100	nil

runningfalse
1testnative.mp4	Complete	100	nil
2proof.mp4	Complete	100	nil
3V2_A.mp4	Complete	100	nil

runningfalse
1testnative.mp4	Complete	100	nil
2proof.mp4	Complete	100	nil
3V2_A.mp4	Complete	100	nil
4V2_B.mp4	Complete	100	nil
```

### handoff-log

原文件 `resolve/handoff.log` · [对应逻辑](handoff.lua)

```text
pagetrue
savetrue
importDRPtrue
project-listV2_Lab_1226
project-listV2_PackageCheck_1226
project-list4194304
activeV2_Lab_1226
```

### package-read-log

原文件 `resolve/package-read.log` · [对应逻辑](read.lua)

```text
projectV2_PackageCheck_1226	V2_324	0	324
counts4	2	2
clip1	0	1	2
node1	Lab Balance 01	true	1.034000 1.012000 0.996000	0.004000 0.004000 0.004000	1.020000 1.020000 1.020000	1.0449999570847	lut		tools	一级平衡,饱和度，色相与亮度 混合
node2	Window Soft Lift	true	1.009000 1.009000 1.009000	0.002000 0.002000 0.002000	1.000000 1.000000 1.000000	0.99000000953674	lut		tools	一级平衡,饱和度，色相与亮度 混合,窗口
clip2	1	13	1
node1	DRX restored 02	true	1.024000 1.012000 0.996000	0.004000 0.004000 0.004000	1.020000 1.020000 1.020000	1.0349999666214	lut		tools	一级平衡,饱和度，色相与亮度 混合
clip3	13	324	2
node1	Lab Tone B	true	1.010000 1.008000 1.014000	0.003000 0.003000 0.003000	1.035000 1.035000 1.035000	0.95999997854233	lut		tools	一级平衡,饱和度，色相与亮度 混合
node2	Window Soft Lift	true	1.009000 1.009000 1.009000	0.002000 0.002000 0.002000	1.000000 1.000000 1.000000	0.99000000953674	lut		tools	一级平衡,饱和度，色相与亮度 混合,窗口
crop6	12	1.045	1.045	4	4
TXTVCLead	字字字字字字字字	Source Han Serif SC	0.071	1	1	0.992	1	1
TXTVCAmount	30万元	Source Han Serif SC	0.084	0.16	0.95	0.84	1	1
TXTVCTail	字字字	Source Han Serif SC	0.071	1	1	1	1	1
TXTVCCue2	字字字字字字	Source Han Serif SC	0.071	1	1	1	1	1
TXTVCCue3	字字字字字
字字字字字	Source Han Serif SC	0.071	1	1	1	1	1
TXTVCCue4	字字字字字字字	Source Han Serif SC	0.071	1	1	1	1	1
TXTVCCue5	字字字字字字
字字字字字字	Source Han Serif SC	0.071	1	1	1	1	1
keyVCLeadMix	Blend	101=1,102=0,4=0,5=1
keyVCAmountMix	Blend	101=1,102=0,65=0,66=1
keyVCCue2Mix	Blend	106=0,107=1,134=1,135=0
keyVCCue3Mix	Blend	144=0,145=1,195=1,196=0
keyVCCue4Mix	Blend	195=0,196=1,229=1,230=0
keyVCCue5Mix	Blend	236=0,237=1,310=1,311=0
keyVCAmount	End	65=0,66=0.25,69=0.25,70=0.5,74=0.5,75=0.75,79=0.75,80=1
keyVCLead	End	11=0.125,12=0.25,16=0.25,17=0.375,24=0.375,25=0.5,33=0.5,34=0.625,45=0.625,46=0.75,4=0,51=0.75,52=0.875,56=0.875,57=1,5=0.125
keyVCAmount	Size	66=0.071,71=0.101,78=0.084
keyEmphasis	Size	0=1,104=1.043,121=1,310=1,52=1,76=1.043
V2transition	交叉叠化	122	129
V2video	card.png	122	272
keyInfoMotion	Size	0=0.65,10=1.04,17=1,81=1,93=0.79
keyInfoFade	Blend	0=0,149=0,81=1,8=1,93=0
FXAudio FX/Fairlight FX/Fairlight EQ	true
FXAudio FX/Fairlight FX/Dialogue Processor	false
tonecalibration.wav	0	324	-20
END-VERIFY
```

### package-status-log

原文件 `resolve/package-status.log`

```text
runningfalse
1PackageProof.mp4	Complete	100	nil
```

## 一次菜单触发及退出前检查

### onepass-log

原文件 `resolve/onepass.log` · [对应逻辑](onepass.lua)

```text
<ADDRESS>    | GsManager            | INFO  | 2026-12-26 23:43:26,396 | Finished recording 324 frames.
<ADDRESS>    | GsManager            | INFO  | 2026-12-26 23:46:03,026 | Finished recording 324 frames.
<ADDRESS>    | GsManager            | INFO  | 2026-12-26 23:51:08,677 | Finished recording 324 frames.
```

### single-read-log

原文件 `resolve/single-read.log` · [对应逻辑](read.lua)

```text
projectV2_PackageCheck_1226	SinglePass_324	0	324
counts4	2	2
clip1	0	1	1
node1		true	1.000000 1.000000 1.000000	0.000000 0.000000 0.000000	1.000000 1.000000 1.000000	1	lut		tools
clip2	1	13	1
node1		true	1.000000 1.000000 1.000000	0.000000 0.000000 0.000000	1.000000 1.000000 1.000000	1	lut		tools
clip3	13	324	2
node1	Lab Balance 01	true	1.034000 1.012000 0.996000	0.004000 0.004000 0.004000	1.020000 1.020000 1.020000	1.0449999570847	lut		tools	一级平衡,饱和度，色相与亮度 混合
node2	Window Soft Lift	true	1.009000 1.009000 1.009000	0.002000 0.002000 0.002000	1.000000 1.000000 1.000000	0.99000000953674	lut		tools	一级平衡,饱和度，色相与亮度 混合,窗口
crop6	12	1.045	1.045	4	4
TXTVCLead	字字字字字字字字	Source Han Serif SC	0.071	1	1	0.992	1	1
TXTVCAmount	30万元	Source Han Serif SC	0.084	0.16	0.95	0.84	1	1
TXTVCTail	字字字	Source Han Serif SC	0.071	1	1	1	1	1
TXTVCCue2	字字字字字字	Source Han Serif SC	0.071	1	1	1	1	1
TXTVCCue3	字字字字字
字字字字字	Source Han Serif SC	0.071	1	1	1	1	1
TXTVCCue4	字字字字字字字	Source Han Serif SC	0.071	1	1	1	1	1
TXTVCCue5	字字字字字字
字字字字字字	Source Han Serif SC	0.071	1	1	1	1	1
keyVCLeadMix	Blend	101=1,102=0,4=0,5=1
keyVCAmountMix	Blend	101=1,102=0,65=0,66=1
keyVCCue2Mix	Blend	106=0,107=1,134=1,135=0
keyVCCue3Mix	Blend	144=0,145=1,195=1,196=0
keyVCCue4Mix	Blend	195=0,196=1,229=1,230=0
keyVCCue5Mix	Blend	236=0,237=1,310=1,311=0
keyVCAmount	End	65=0,66=0.25,69=0.25,70=0.5,74=0.5,75=0.75,79=0.75,80=1
keyVCLead	End	11=0.125,12=0.25,16=0.25,17=0.375,24=0.375,25=0.5,33=0.5,34=0.625,45=0.625,46=0.75,4=0,51=0.75,52=0.875,56=0.875,57=1,5=0.125
keyVCAmount	Size	66=0.071,71=0.101,78=0.084
keyEmphasis	Size	0=1,104=1.043,121=1,310=1,52=1,76=1.043
V2transition	交叉叠化	122	129
V2video	card.png	122	272
keyInfoMotion	Size	0=0.65,10=1.04,17=1,81=1,93=0.79
keyInfoFade	Blend	0=0,149=0,81=1,8=1,93=0
tonecalibration.wav	0	324	-20
END-VERIFY
```

### single-status-log

原文件 `resolve/single-status.log` · [对应逻辑](single-status.lua)

```text
runningfalse
1PackageProof.mp4	Complete	100	nil
2SinglePass_324.mp4	Complete	100	nil
```

### final-check-log

原文件 `resolve/final-check.log` · [对应逻辑](final-check.lua)

```text
finalV2_PackageCheck_1226	V2_324	324	true
video1	0	1	<LAB>/20261216.mov
video1	1	13	<LAB>/20261216.mov
video1	13	324	<LAB>/20261216.mov
video2	122	272	<LAB>/card.png
audio1	0	1	<LAB>/20261216.mov
audio1	1	13	<LAB>/20261216.mov
audio1	13	324	<LAB>/20261216.mov
audio2	0	324	<LAB>/calibration.wav
```

## 本地中间试片与输入摘要

### originals-txt

原文件 `evidence/originals.txt`

```text
rough.fcpxml a5e5b0aae73b3b9779b4c3124c58760db587b39990a49319119a81884a9a2872
20261216_portrait_v2.srt ab9ccc161d21ce2d3875e81e3a9f74460362f88da4372bdad606ebfd7cf94cd4
20261216.mov c3e1b27718e74019a556f29d7039b81111c25b88ea9b251af4874bedc4491237
```

### intermediate-video-sha256

原文件 `evidence/intermediate-video.sha256`

```text
e2f413cdbce2a293c62df6ceb9258aefc586d83edcd1b0ffb2c38be76186827a  testnative.mp4
a0e8e59d562b1170ea06832a2b55dd90097a77ff2e8f810bb418105888646d04  proof.mp4
```

### inputs-sha256

原文件 `evidence/av/inputs.sha256`

```text
c3e1b27718e74019a556f29d7039b81111c25b88ea9b251af4874bedc4491237  ../../resolve/20261216.mov
e6282985046d26cb696d19df05c09d6b55939cf3c542d316a492291b190e010f  ../../resolve/reference.srt
e71bef0b3204824585781538751dd5ec16f44ae25a2fb2e199bb1d6d66d93c9d  ../../resolve/calibration.wav
627d71cef587eba649d6236d8a9314c94d22528979609603cabd80ff11122c18  ../../resolve/V2_324.fcpxml
9132d28b2a616f80fb96d7d5cb97e0872da7d482190018d744a24fb6ddf1b694  ../../resolve/V2_A.mp4
14cb45d9566a045ed64a41498b23782efcb5cea0ae54fa445dcab8939a5e4239  ../../resolve/V2_B.mp4
```

## 导出测量

### audio-log

原文件 `evidence/av/audio.log`

```text
48k stereo decoded sample counts 2537408 518400 520128 520128
channel 0 input tone peak -19.99947
A peak -9.85593 RMS -26.92211 tail RMS -115.33825 last 1280 RMS -240.0
A tone dBFS over 10s -34.03992 src -76.72952 phase 0.019861 0.000114
B peak -10.0949 RMS -27.25051 tail RMS -115.3736 last 1280 RMS -240.0
B tone dBFS over 10s -40.07979 src -76.72952 phase 0.009908 0.000113
A-B tone dBFS -40.04102 residual RMS -86.3468
channel 1 input tone peak -19.99947
A peak -9.85593 RMS -26.92211 tail RMS -115.33825 last 1280 RMS -240.0
A tone dBFS over 10s -34.03992 src -76.72952 phase 0.019861 0.000114
B peak -10.0949 RMS -27.25051 tail RMS -115.3736 last 1280 RMS -240.0
B tone dBFS over 10s -40.07979 src -76.72952 phase 0.009908 0.000113
A-B tone dBFS -40.04102 residual RMS -86.3468
```

### captions-log

原文件 `evidence/av/captions.log`

```text
A cue 1 reference 24 min inside 0.99 max outside 0.038 observed [[18, 115]] expected 18 115
A cue 2 reference 132 min inside 0.972 max outside 0.078 observed [[120, 148]] expected 120 148
A cue 3 reference 180 min inside 0.982 max outside 0.163 observed [[158, 209]] expected 158 209
A cue 4 reference 222 min inside 0.986 max outside 0.069 observed [[209, 243]] expected 209 243
A cue 5 reference 255 min inside 0.988 max outside 0.145 observed [[250, 324]] expected 250 324
B cue 1 reference 24 min inside 0.981 max outside 0.038 observed [[18, 115]] expected 18 115
B cue 2 reference 132 min inside 0.99 max outside 0.081 observed [[120, 148]] expected 120 148
B cue 3 reference 180 min inside 0.977 max outside 0.159 observed [[158, 209]] expected 158 209
B cue 4 reference 222 min inside 0.978 max outside 0.065 observed [[209, 243]] expected 209 243
B cue 5 reference 255 min inside 0.977 max outside 0.144 observed [[250, 324]] expected 250 324
```

### video-log

原文件 `evidence/av/video.log`

```text
A bright area only, see captions.log for timing [[0, 3], [13, 14], [18, 115], [120, 148], [158, 243], [250, 324]] card [[127, 211]]
A lead [(17, 21), (18, 113), (24, 105), (25, 167), (30, 244), (38, 334), (47, 417), (59, 516), (65, 615), (70, 674), (78, 684)]
A amount [(78, 0, 0), (79, 47, 0), (82, 76, 0), (83, 192, 0), (84, 208, 0), (87, 181, 0), (88, 279, 0), (92, 250, 0), (93, 356, 0), (100, 357, 0), (114, 367, 0), (115, 1224, 0)]
A card [(121, 0, 230.021), (122, 0, 229.971), (123, 0, 229.179), (124, 0, 226.188), (125, 0, 220.836), (126, 0, 211.674), (127, 19553, 198.265), (128, 22964, 178.388), (129, 26006, 158.139), (132, 31431, 131.759), (139, 28960, 138.981), (202, 28961, 138.896), (203, 28964, 138.871), (205, 27477, 156.297), (208, 23583, 185.817), (210, 19781, 201.53), (212, 0, 214.271), (213, 0, 220.163), (214, 0, 225.149), (215, 0, 229.569), (216, 0, 229.572), (271, 0, 229.555), (272, 0, 229.553)]
A-amount.jpg [78, 79, 82, 83, 84, 87, 88, 92, 93, 100, 114, 115]
B bright area only, see captions.log for timing [[0, 3], [18, 115], [120, 148], [158, 243], [250, 324]] card [[127, 211]]
B lead [(17, 15), (18, 109), (24, 104), (25, 162), (30, 242), (38, 331), (47, 412), (59, 498), (65, 594), (70, 659), (78, 665)]
B amount [(78, 0, 0), (79, 0, 47), (82, 0, 82), (83, 0, 231), (84, 0, 239), (87, 0, 221), (88, 0, 333), (92, 0, 252), (93, 0, 360), (100, 0, 361), (114, 0, 354), (115, 274, 0)]
B card [(121, 0, 228.98), (122, 0, 228.932), (123, 0, 227.88), (124, 0, 224.907), (125, 0, 219.473), (126, 0, 210.528), (127, 19562, 196.884), (128, 22936, 177.732), (129, 26070, 157.323), (132, 31437, 131.117), (139, 28961, 138.339), (202, 28965, 138.209), (203, 28967, 138.195), (205, 27471, 156.091), (208, 23567, 184.6), (210, 19810, 200.788), (212, 0, 213.34), (213, 0, 218.658), (214, 0, 223.569), (215, 0, 228.461), (216, 0, 228.478), (271, 0, 228.483), (272, 0, 228.486)]
B-amount.jpg [78, 79, 82, 83, 84, 87, 88, 92, 93, 100, 114, 115]
B-A mid RGB 0 13 [0.0, 0.0, 0.0]
B-A mid RGB 13 324 [-6.0772, -1.3926, 2.3589]
A-cues.jpg [17, 18, 25, 30, 38, 47, 59, 65, 70, 114, 115, 119, 120, 147, 148, 157, 158, 208, 209, 242, 243, 249, 250, 323]
A-card.jpg [121, 122, 124, 126, 128, 130, 132, 139, 202, 205, 207, 209, 211, 213, 215, 271]
A-full.jpg [17, 18, 70, 79, 90, 100, 120, 130, 172, 209, 250, 323]
B-full.jpg [17, 18, 70, 79, 90, 100, 120, 130, 172, 209, 250, 323]
```
