local pm=resolve:GetProjectManager()
local p=pm:GetCurrentProject()
assert(p and p:GetName()=="V2_PackageCheck_1226","dedicated lab project only")
local mp=p:GetMediaPool()
local t=p:GetCurrentTimeline()
assert(t and t:GetName()=="FormatTests" and t:GetEndFrame()==324,"dedicated timeline only")
local clips=t:GetItemListInTrack("video",1)
local c=clips[3]
assert(c and c:GetStart()==13 and c:GetDuration()==311)
print("source",t:GetName(),c:GetFusionCompCount())
local cp=c:ImportFusionComp([[<LAB>/V2_B.comp]])
print("comp",cp~=nil,c:GetFusionCompCount(),table.concat(c:GetFusionCompNameList(),","))
if cp then
local amt=cp:FindTool("VCAmount")
if amt then print("comp-content",amt:GetInput("StyledText",95),amt:GetInput("Red1",95),amt:GetInput("Size",71)) end
local function verify()
 cp:SetActiveTool()
 local t1=cp:AddTool("TextPlus",false,2,-6,false,false)
 t1.StyledText="测试原值"
 local ok,result=pcall(function()return t1:LoadSettings([[<LAB>/demo.setting]])end)
 print("setting",ok,result,t1:GetInput("StyledText",3),t1:GetInput("Size",3),t1:GetInput("Green1",3))
 t1.StyledText="高亮30万元"
 local m=t1:AddModifier("StyledText","StyledTextCLS")
 local u=t1.StyledText:GetConnectedOutput():GetTool()
 print("CLS",m,u and u:GetAttrs().TOOLS_RegID,t1:GetInput("StyledText",3),type(u.SetSelection),type(u.GetSelection))
 if u then for i,entry in pairs(u:GetInputList()) do
 local n=entry:GetAttrs().INPS_ID
 if n:find("Select") or n:find("CharacterLevel") or n:find("StyledText") then print("CLS input",n,entry:GetAttrs().INPS_DataType) end end end
end
cp:Lock() local ok,err=pcall(verify) cp:Unlock() print("format check",ok,err)
end
