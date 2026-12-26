local pm=resolve:GetProjectManager()
local p=pm:GetCurrentProject()
assert(p and p:GetName()=="V2_Lab_1226","dedicated lab project only")
local mp=p:GetMediaPool()
local t=p:GetCurrentTimeline()
assert(t and t:GetName()=="V2_324" and t:GetEndFrame()==324,"dedicated timeline only")
local clips=t:GetItemListInTrack("video",1)
local c=clips[3]
assert(c and c:GetStart()==13 and c:GetDuration()==311)
for j=1,p:GetTimelineCount() do local tt=p:GetTimelineByIndex(j)
print("timeline",tt:GetName(),tt:GetEndFrame())
for _,kind in ipairs({"video","audio"}) do for _,v in ipairs(tt:GetItemListInTrack(kind,1)) do print(kind,v:GetStart(),v:GetEnd(),v:GetLeftOffset(),v:GetDuration(),v:GetName()) end end end
print("active",t:SetCurrentTimecode("00:00:03:18"),c:GetFusionCompCount())
local cp=c:GetFusionCompByIndex(1) or c:AddFusionComp()
print("comp",cp)
if cp then for k,v in pairs(cp:GetAttrs()) do if k:find("Start") or k:find("End") then print(k,v) end end for _,v in pairs(cp:GetToolList(false)) do print("tool",v.Name) end end
print("save",pm:SaveProject())
