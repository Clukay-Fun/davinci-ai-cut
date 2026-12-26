local pm=resolve:GetProjectManager()
local p=pm:GetCurrentProject()
assert(p and p:GetName()=="V2_Lab_1226","dedicated lab project only")
local mp=p:GetMediaPool()
local t=p:GetCurrentTimeline()
assert(t and t:GetName()=="V2_324" and t:GetEndFrame()==324,"dedicated timeline only")
local clips=t:GetItemListInTrack("video",1)
local c=clips[3]
assert(c and c:GetStart()==13 and c:GetDuration()==311)
print("LUT-temp-end",p:RefreshLUTList())
local cp=c:GetFusionCompByIndex(1)
assert(cp:FindTool("VCPlateMix") and not cp:FindTool("Emphasis"))
local function add()
 cp:SetActiveTool()
 local tr=cp:AddTool("Transform",false,-2,1,false,false)
 tr:SetAttrs({TOOLS_Name="Emphasis",TOOLB_NameSet=true})
 tr.Pivot={0.50,0.57}
 tr.Input=cp:FindTool("MediaIn1").Output
 tr.Size=cp:BezierSpline()
 tr.Size:GetConnectedOutput():GetTool():SetKeyFrames({[0]={1},[52]={1,RH={8,0}},[76]={1.043,LH={-8,0}},[104]={1.043,RH={5,0}},[121]={1,LH={-5,0}},[310]={1}},true)
 cp:FindTool("VCPlateMix").Background=tr.Output
 for _,f in ipairs({0,52,65,76,104,121,310}) do print(f,tr:GetInput("Size",f)) end
 print("edge",cp:FindTool("VCPlateMix").Background:GetConnectedOutput():GetTool().Name)
end
cp:Lock() local ok,err=pcall(add) cp:Unlock() print("transform",ok,err)
print("export",c:ExportFusionComp([[<LAB>/CaptionMotion.comp]],1))
print("Save",pm:SaveProject(),pm:ExportProject(p:GetName(),[[<LAB>/V2_A.drp]],true))
print("edit",resolve:OpenPage("edit"))
