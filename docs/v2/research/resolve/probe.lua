local pm=resolve:GetProjectManager()
local p=pm:GetCurrentProject()
assert(p and p:GetName()=="V2_Lab_1226","dedicated lab project only")
local mp=p:GetMediaPool()
local t=p:GetCurrentTimeline()
assert(t and t:GetName()=="V2_324" and t:GetEndFrame()==324,"dedicated timeline only")
local clips=t:GetItemListInTrack("video",1)
local c=clips[3]
assert(c and c:GetStart()==13 and c:GetDuration()==311)
local gg=c:GetNodeGraph()
print("Graph",gg:GetNumNodes(),gg:GetNodeLabel(1),gg:GetNodeEnabled(1),type(gg.AddSerialNode),type(gg.AddNode),type(gg.SetKeyOutputGain))
for k,v in pairs(c:GetCDL(1) or {}) do print("CDL",k,v) end
print("audio",#t:GetItemListInTrack("audio",1),t:GetTrackCount("audio"))
local item=t:GetItemListInTrack("audio",1)[3]
print("vol",item:GetProperties().AudioVolume,type(item.SetAudioAutomation),type(item.SetVolumeKeyframe))
for k,v in pairs(p:GetRenderCodecs('mp4') or {}) do print('CODEC',k,v) end
print("powergrades",#p:GetGallery():GetGalleryPowerGradeAlbums())
print("current",t:GetCurrentTimecode(),t:GetCurrentVideoItem():GetStart())
print("tools",type(t.GrabStill),type(resolve.GetEffectsList),type(p.RefreshLUTList),type(c.SetVoiceIsolation),type(c.GetVoiceIsolation))
