local pm=resolve:GetProjectManager()
local p=pm:GetCurrentProject()
assert(p and p:GetName()=="V2_PackageCheck_1226","dedicated lab project only")
local mp=p:GetMediaPool()
local t=p:GetCurrentTimeline()
assert(t and t:GetName()=="FormatTests" and t:GetEndFrame()==324,"dedicated timeline only")
local clips=t:GetItemListInTrack("video",1)
local c=clips[3]
assert(c and c:GetStart()==13 and c:GetDuration()==311)
local item=clips[2]
print("before",item:GetName(),item:GetFusionCompCount())
local cp=item:ImportFusionComp([[<LAB>/V2_B.comp]])
print("after",cp~=nil,item:GetFusionCompCount(),table.concat(item:GetFusionCompNameList(),","))
if cp then print("amount",cp:FindTool("VCAmount"):GetInput("StyledText",95),cp:FindTool("VCAmount"):GetInput("Red1",95)) end
print("powergrade albums",#p:GetGallery():GetGalleryPowerGradeAlbums())
print("automation",type(t.SetTrackAutomation),type(t.SetAudioAutomation),type(t:GetItemListInTrack("audio",2)[1].SetVolumeKeyframe))
print("fairlight",resolve:OpenPage("fairlight"))
