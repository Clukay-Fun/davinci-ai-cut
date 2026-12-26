local pm=resolve:GetProjectManager()
local p=pm:GetCurrentProject()
assert(p and p:GetName()=="V2_PackageCheck_1226","dedicated lab project only")
local mp=p:GetMediaPool()
local t=p:GetCurrentTimeline()
assert(t and t:GetName()=="V2_324" and t:GetEndFrame()==324,"dedicated timeline only")
local clips=t:GetItemListInTrack("video",1)
local c=clips[3]
assert(c and c:GetStart()==13 and c:GetDuration()==311)
assert(not p:IsRenderingInProgress())
print("final",p:GetName(),t:GetName(),t:GetEndFrame(),pm:SaveProject())
for _,k in ipairs({"video","audio"}) do for i=1,t:GetTrackCount(k) do
for _,item in ipairs(t:GetItemListInTrack(k,i)) do local m=item:GetMediaPoolItem() if m then print(k,i,item:GetStart(),item:GetEnd(),m:GetClipProperty("File Path")) end end end end
