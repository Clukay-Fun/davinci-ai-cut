local pm=resolve:GetProjectManager()
local p=pm:GetCurrentProject()
assert(p and p:GetName()=="V2_Lab_1226","dedicated lab project only")
local mp=p:GetMediaPool()
local t=p:GetCurrentTimeline()
assert(t and t:GetName()=="V2_324" and t:GetEndFrame()==324,"dedicated timeline only")
local clips=t:GetItemListInTrack("video",1)
local c=clips[3]
assert(c and c:GetStart()==13 and c:GetDuration()==311)
local a=t:GetItemListInTrack("audio",1)[3]
local b=t:GetItemListInTrack("audio",2)[1]
local eq=a:AddEffect("audio","Audio FX/Fairlight FX/Fairlight EQ")
print("eq",eq and eq:GetInfo().id,eq and eq:GetIsEnabled())
local dlg=a:AddEffect("audio","Audio FX/Fairlight FX/Dialogue Processor")
print("dialogue",dlg and dlg:GetInfo().id,dlg and dlg:GetIsEnabled())
if dlg then print("disable demo",dlg:SetIsEnabled(false),dlg:GetIsEnabled()) end
print("voice",b:SetVoiceIsolationState({isEnabled=true,amount=20}))
local v=b:GetVoiceIsolationState() print("isolation",v and v.isEnabled,v and v.amount)
if v and v.isEnabled then print("restore",b:SetVoiceIsolationState({isEnabled=false,amount=20})) end
local ctrl=clips[2]
local g=ctrl:GetNodeGraph()
local function read()
local d=ctrl:GetCDL(1)
print("CDL",g:GetNodeLabel(1),d.Slope,d.Saturation,g:GetLUT(1),g:GetNumNodes())
end
read()
print("DRX",g:ApplyGradeFromDRX([[<LAB>/V2Native_1.3.1.drx]],0))
read()
print("rename",g:SetNodeLabel(1,"DRX restored 02"))
print("edit-cdl",ctrl:SetCDL({NodeIndex=1,Slope="1.024 1.012 0.996",Saturation=1.035}))
read()
print("save",pm:SaveProject())
