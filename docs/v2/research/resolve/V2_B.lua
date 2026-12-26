local pm=resolve:GetProjectManager()
local p=pm:GetCurrentProject()
assert(p and p:GetName()=="V2_Lab_1226","dedicated lab project only")
local mp=p:GetMediaPool()
local t=p:GetCurrentTimeline()
assert(t and t:GetName()=="V2_324" and t:GetEndFrame()==324,"dedicated timeline only")
local clips=t:GetItemListInTrack("video",1)
local c=clips[3]
assert(c and c:GetStart()==13 and c:GetDuration()==311)
print("path",p:SetCurrentRenderMode(1),p:SetCurrentRenderFormatAndCodec('mp4','H264'))
local ok=p:SetRenderSettings({SelectAllFrames=true,TargetDir=[[<LAB>]],CustomName="V2_B",ExportVideo=true,ExportAudio=true,FormatWidth=1080,FormatHeight=1920,VideoQuality=12000,AudioCodec="aac",AudioBitDepth=16,AudioSampleRate=48000})
print("settings",ok)
if ok then local id=p:AddRenderJob() print("JOB",id) if id then print("START",p:StartRendering({id},false)) end end
