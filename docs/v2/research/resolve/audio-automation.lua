local pm=resolve:GetProjectManager()
local p=pm:GetCurrentProject()
assert(p and p:GetName()=="V2_PackageCheck_1226","dedicated lab project only")
local mp=p:GetMediaPool()
local t=p:GetCurrentTimeline()
assert(t and t:GetName()=="FormatTests" and t:GetEndFrame()==324,"dedicated timeline only")
local clips=t:GetItemListInTrack("video",1)
local c=clips[3]
assert(c and c:GetStart()==13 and c:GetDuration()==311)
local item=t:GetItemListInTrack("audio",2)[1]
print("test",item:GetName(),item:GetProperties().AudioVolume)
local tr=item:AddTransition({type="Cross Fade 0 dB",category="audio",position="end",alignment="left",duration=12})
print("audio fade",tr and tr:GetName(),tr and tr:GetStart(),tr and tr:GetDuration())
for _,v in pairs(p:GetGallery():GetGalleryPowerGradeAlbums() or {}) do if type(v)=="userdata" then print("shared album",#v:GetStills()) end end
print("color",resolve:OpenPage("color"))
print(t:SetCurrentTimecode("00:00:03:16"))
