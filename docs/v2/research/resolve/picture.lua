local pm=resolve:GetProjectManager()
local p=pm:GetCurrentProject()
assert(p and p:GetName()=="V2_Lab_1226","dedicated lab project only")
local mp=p:GetMediaPool()
local t=p:GetCurrentTimeline()
assert(t and t:GetName()=="V2_324" and t:GetEndFrame()==324,"dedicated timeline only")
local clips=t:GetItemListInTrack("video",1)
local c=clips[3]
assert(c and c:GetStart()==13 and c:GetDuration()==311)
local card=t:GetItemListInTrack("video",2)[1]
assert(card:GetName()=="card.png" and card:GetStart()==122)
local cp=card:GetFusionCompByIndex(1)
local function add()
 cp:SetActiveTool()
 local tr=assert(cp:AddTool("Transform",false,1,0,false,false))
 tr:SetAttrs({TOOLS_Name="InfoMotion",TOOLB_NameSet=true})
 tr.Pivot={0.5,0.86}
 tr.Input=cp:FindTool("MediaIn1").Output
 tr.Size=cp:BezierSpline()
 local s=tr.Size:GetConnectedOutput():GetTool()
 s:SetKeyFrames({[0]={0.65,RH={3,0.65}},[10]={1.04,LH={7,1.04},RH={13,1.04}},[17]={1,LH={15,1},RH={22,1}},[81]={1,LH={73,1},RH={85,1}},[93]={0.79,LH={88,0.79}}},true)
 local zero=cp:AddTool("Background",false,0,1,false,false) zero.TopLeftAlpha=0
 local m=cp:AddTool("Merge",false,1,1,false,false) m:SetAttrs({TOOLS_Name="InfoFade",TOOLB_NameSet=true})
 m.Background=zero.Output m.Foreground=tr.Output
 m.Blend=cp:BezierSpline()
 m.Blend:GetConnectedOutput():GetTool():SetKeyFrames({[0]={0},[8]={1},[81]={1},[93]={0},[149]={0}},true)
 cp:FindTool("MediaOut1").Input=m.Output
 for _,k in ipairs({0,4,10,17,81,88,93,149}) do print("picture",122+k,tr:GetInput("Size",k),m:GetInput("Blend",k)) end
end
cp:Lock() local ok,err=pcall(add) cp:Unlock()
print("build",ok,err)
print("load",card:LoadFusionCompByName("Composition 1")~=nil)
print("export",card:ExportFusionComp([[<LAB>/picture.comp]],1))
local tx=card:AddTransition({type="Cross Dissolve",category="simple",position="start",alignment="right",duration=7})
print("transition",tx and tx:GetType(),tx and tx:GetName(),tx and tx:GetDuration())
print("save",pm:SaveProject())
