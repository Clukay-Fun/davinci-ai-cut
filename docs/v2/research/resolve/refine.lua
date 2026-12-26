local pm=resolve:GetProjectManager()
local p=pm:GetCurrentProject()
assert(p and p:GetName()=="V2_Lab_1226","dedicated lab project only")
local mp=p:GetMediaPool()
local t=p:GetCurrentTimeline()
assert(t and t:GetName()=="V2_324" and t:GetEndFrame()==324,"dedicated timeline only")
local clips=t:GetItemListInTrack("video",1)
local c=clips[3]
assert(c and c:GetStart()==13 and c:GetDuration()==311)
local card=t:GetItemListInTrack("video",2)[2] assert(card:GetName()=="card.png")
local cp=card:GetFusionCompByIndex(1)
local tr=cp:FindTool("InfoMotion")
local s=tr.Size:GetConnectedOutput():GetTool()
s:SetKeyFrames({[0]={0.65,RH={3,0}},[10]={1.04,LH={-3,0},RH={3,0}},[17]={1,LH={-2,0},RH={5,0}},[81]={1,LH={-8,0},RH={4,0}},[93]={0.79,LH={-5,0}}},true)
for _,k in ipairs({0,4,10,17,81,88,93,149}) do print("picture",122+k,tr:GetInput("Size",k),cp:FindTool("InfoFade"):GetInput("Blend",k)) end
local sub=c:GetFusionCompByIndex(1)
sub:FindTool("VCAmount").Center={0.401,0.223}
sub:FindTool("VCAmountBase").Center={0.401,0.223}
sub:FindTool("VCTail").Center={0.631,0.223}
print("export",card:ExportFusionComp([[<LAB>/Info.comp]],1))
print("edit-cdl",clips[2]:SetCDL({NodeIndex=1,Slope="1.024 1.012 0.996",Offset="0.004 0.004 0.004",Power="1.020 1.020 1.020",Saturation=1.035}),clips[2]:GetCDL(1).Slope)
print("save",pm:SaveProject())
