local pm=resolve:GetProjectManager()
local p=pm:GetCurrentProject()
assert(p and p:GetName()=="V2_PackageCheck_1226","dedicated lab project only")
local mp=p:GetMediaPool()
local t=p:GetCurrentTimeline()
assert(t and t:GetName()=="SinglePass_324" and t:GetEndFrame()==324,"dedicated timeline only")
local clips=t:GetItemListInTrack("video",1)
local c=clips[3]
assert(c and c:GetStart()==13 and c:GetDuration()==311)
print("running",p:IsRenderingInProgress()) for i,item in ipairs(p:GetRenderJobList() or {}) do local st=p:GetRenderJobStatus(item.JobId) print(i,item.OutputFilename,st.JobStatus,st.CompletionPercentage,st.Error) end
