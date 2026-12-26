local pm=resolve:GetProjectManager()
local p=pm:GetCurrentProject()
assert(p and p:GetName()=="V2_Lab_1226","dedicated lab project only")
local mp=p:GetMediaPool()
local t=p:GetCurrentTimeline()
assert(t and t:GetName()=="V2_324" and t:GetEndFrame()==324,"dedicated timeline only")
local clips=t:GetItemListInTrack("video",1)
local c=clips[3]
assert(c and c:GetStart()==13 and c:GetDuration()==311)
print("page",resolve:GetCurrentPage())
print("load",c:LoadFusionCompByName("Composition 1")~=nil)
local cp=c:GetFusionCompByIndex(1)
print("time",cp.CurrentTime,cp:GetAttrs().COMPN_RenderStart,cp:FindTool("MediaOut1").Input:GetConnectedOutput():GetTool().Name)
local function pr(k,v) print(k,tostring(v)) end
for k,v in pairs(c:GetProperties()) do if not k:find("Color") and not k:find("Audio") then pr(k,v) end end
for k,v in pairs(cp:GetAttrs()) do if type(v)=="boolean" then pr(k,v) end end
print("setting",p:GetSetting("timelineResolutionHeight"),p:GetSetting("timelineFrameRate"))
print("fusion",resolve:OpenPage("fusion"))
