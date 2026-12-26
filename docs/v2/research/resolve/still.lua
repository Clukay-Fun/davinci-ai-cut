local pm=resolve:GetProjectManager()
local p=pm:GetCurrentProject()
assert(p and p:GetName()=="V2_Lab_1226","dedicated lab project only")
local mp=p:GetMediaPool()
local t=p:GetCurrentTimeline()
assert(t and t:GetName()=="V2_324" and t:GetEndFrame()==324,"dedicated timeline only")
local clips=t:GetItemListInTrack("video",1)
local c=clips[3]
assert(c and c:GetStart()==13 and c:GetDuration()==311)
local dir=[[<LAB>/]]
print("current",t:GetCurrentTimecode(),t:GetCurrentVideoItem():GetStart())
local s=t:GrabStill()
print("grab",s~=nil)
local a=p:GetGallery():GetCurrentStillAlbum()
if s then print("drx",a:ExportStills({s},dir,"V2Native","png")) end
print("OUTPUT",p:ExportCurrentFrameAsStill(dir.."grade108.png"))
local g=c:GetNodeGraph()
print("LUT absolute",g:SetLUT(1,dir.."LabWarm.cube"),g:GetLUT(1))
local al=resolve:GetEffectsList('audio') or {}
print("FX",#al) for i=1,math.min(#al,3) do for k,v in pairs(al[i]) do print(k,v) end end
