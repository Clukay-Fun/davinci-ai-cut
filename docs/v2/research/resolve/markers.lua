local pm=resolve:GetProjectManager()
local p=pm:GetCurrentProject()
assert(p and p:GetName()=="V2_Lab_1226","dedicated lab project only")
local mp=p:GetMediaPool()
local t=p:GetCurrentTimeline()
assert(t and t:GetName()=="V2_324" and t:GetEndFrame()==324,"dedicated timeline only")
local clips=t:GetItemListInTrack("video",1)
local c=clips[3]
assert(c and c:GetStart()==13 and c:GetDuration()==311)
for _,it in ipairs(t:GetItemListInTrack("video",2)) do print(it:GetName(),it:GetType(),it:GetStart(),it:GetEnd(),it:GetFusionCompCount()) end
print("marker",t:GetMarkerByCustomData("V2-menu-1226")~=nil)
