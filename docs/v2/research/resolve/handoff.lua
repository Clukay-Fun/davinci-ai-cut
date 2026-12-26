local pm=resolve:GetProjectManager()
local p=pm:GetCurrentProject()
assert(p and p:GetName()=="V2_Lab_1226","dedicated lab project only")
local mp=p:GetMediaPool()
local t=p:GetCurrentTimeline()
assert(t and t:GetName()=="V2_324" and t:GetEndFrame()==324,"dedicated timeline only")
local clips=t:GetItemListInTrack("video",1)
local c=clips[3]
assert(c and c:GetStart()==13 and c:GetDuration()==311)
print("page",resolve:OpenPage("edit"))
print("save",pm:SaveProject())
local name="V2_PackageCheck_1226"
for _,n in pairs(pm:GetProjectListInCurrentFolder()) do assert(n~=name,"duplicate test") end
print("importDRP",pm:ImportProject([[<LAB>/V2_B.drp]],name))
for _,n in pairs(pm:GetProjectListInCurrentFolder()) do print("project-list",n) end
print("active",pm:GetCurrentProject():GetName())
