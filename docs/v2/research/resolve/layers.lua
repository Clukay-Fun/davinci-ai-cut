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
local function place(file,kind,media,n,st)
 local m=mp:ImportMedia({dir..file})[1]
 assert(m,file)
 if t:GetTrackCount(kind)<2 then print("track",kind,t:AddTrack(kind,kind=="audio" and "stereo" or nil)) end
 local a=mp:AppendToTimeline({{mediaPoolItem=m,startFrame=0,endFrame=n,mediaType=media,trackIndex=2,recordFrame=st}})
 local item=a and a[1]
 print("placed",file,item and item:GetStart(),item and item:GetEnd(),item and item:GetDuration())
 return item
end
local tone=place("calibration.wav","audio",2,324,0)
if tone then print("gain",tone:SetProperties({AudioVolume=-14.0}),tone:GetProperties().AudioVolume) end
local card=place("card.png","video",1,94,122)
if card then
 local cp=card:AddFusionComp()
 print("card",card:GetFusionCompCount(),cp:GetAttrs().COMPN_RenderStart,cp:GetAttrs().COMPN_RenderEnd)
 for _,v in pairs(cp:GetToolList(false)) do print("nodes",v.Name) end
end
print("save",pm:SaveProject(),t:GetEndFrame())
