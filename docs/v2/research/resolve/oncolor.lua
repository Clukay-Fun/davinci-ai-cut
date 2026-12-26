local pm=resolve:GetProjectManager()
local p=pm:GetCurrentProject()
assert(p and p:GetName()=="V2_Lab_1226","dedicated lab project only")
local mp=p:GetMediaPool()
local t=p:GetCurrentTimeline()
assert(t and t:GetName()=="V2_324" and t:GetEndFrame()==324,"dedicated timeline only")
local clips=t:GetItemListInTrack("video",1)
local c=clips[3]
assert(c and c:GetStart()==13 and c:GetDuration()==311)
print("menuWasRun",t:GetMarkerByCustomData("V2-menu-1226")~=nil)
if t:GetMarkerByCustomData("V2-menu-1226") then print("marker removed",t:DeleteMarkerByCustomData("V2-menu-1226")) end
print("color",resolve:OpenPage("color"))
print("seek",t:SetCurrentTimecode("00:00:03:16"),t:GetCurrentVideoItem():GetStart(),c:GetNodeGraph():GetNumNodes())
