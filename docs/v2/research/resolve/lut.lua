local pm=resolve:GetProjectManager()
local p=pm:GetCurrentProject()
assert(p and p:GetName()=="V2_Lab_1226","dedicated lab project only")
local mp=p:GetMediaPool()
local t=p:GetCurrentTimeline()
assert(t and t:GetName()=="V2_324" and t:GetEndFrame()==324,"dedicated timeline only")
local clips=t:GetItemListInTrack("video",1)
local c=clips[3]
assert(c and c:GetStart()==13 and c:GetDuration()==311)
print("refresh",p:RefreshLUTList())
local z=clips[1]
local g=z:GetNodeGraph()
local ok=g:SetLUT(1,"V2_Lab_1226/LabWarm.cube") print("relative",ok,g:GetLUT(1))
if not ok then print("absolute registered",g:SetLUT(1,[[<LUT_ROOT>/V2_Lab_1226/LabWarm.cube]]),g:GetLUT(1)) end
print("gain function",type(g.SetKeyOutputGain),type(g.SetLUTStrength),type(g.SetLUTMix))
print("enable toggle",g:SetNodeEnabled(1,false),g:GetNodeEnabled(1),g:SetNodeEnabled(1,true),g:GetNodeEnabled(1))
print("replace",g:ApplyGradeFromDRX([[<LAB>/LabWindow_1.3.1.drx]],0))
g=z:GetNodeGraph() print("after",g:GetNumNodes(),g:GetLUT(1),g:GetNodeLabel(2),table.concat(g:GetToolsInNode(2) or {},","))
print("save",pm:SaveProject())
