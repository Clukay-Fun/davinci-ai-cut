local pm=resolve:GetProjectManager()
local p=pm:GetCurrentProject()
assert(p and p:GetName()=="V2_PackageCheck_1226","dedicated lab project only")
local mp=p:GetMediaPool()
local t=p:GetCurrentTimeline()
assert(t and t:GetName()=="FormatTests" and t:GetEndFrame()==324,"dedicated timeline only")
local clips=t:GetItemListInTrack("video",1)
local c=clips[3]
assert(c and c:GetStart()==13 and c:GetDuration()==311)
print("tc",t:GetCurrentTimecode(),c:GetNodeGraph():GetNumNodes(),table.concat(c:GetNodeGraph():GetToolsInNode(2),","))
local s=t:GrabStill() if s then print("DRX",p:GetGallery():GetCurrentStillAlbum():ExportStills({s},[[<LAB>]],"TrackTrial","png")) end
