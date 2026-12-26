local pm=resolve:GetProjectManager()
local p=pm:GetCurrentProject()
assert(p and p:GetName()=="V2_Lab_1226","dedicated lab project only")
local mp=p:GetMediaPool()
local t=p:GetCurrentTimeline()
assert(t and t:GetName()=="V2_324" and t:GetEndFrame()==324,"dedicated timeline only")
local clips=t:GetItemListInTrack("video",1)
local c=clips[3]
assert(c and c:GetStart()==13 and c:GetDuration()==311)
local cp=c:GetFusionCompByIndex(1)
local function keys(x,name)
 local ks={}
 for k,v in pairs(x[name]:GetConnectedOutput():GetTool():GetKeyFrames()) do table.insert(ks,k.."="..v[1]) end
 table.sort(ks) print("key",x.Name,name,table.concat(ks,","))
end
print("project",p:GetName(),t:GetName(),t:GetStartFrame(),t:GetEndFrame())
print("counts",p:GetTimelineCount(),t:GetTrackCount("video"),t:GetTrackCount("audio"))
for i,clip in ipairs(clips) do
 local g=clip:GetNodeGraph()
 print("clip",i,clip:GetStart(),clip:GetEnd(),g:GetNumNodes())
 for n=1,g:GetNumNodes() do local d=clip:GetCDL(n)
 print("node",n,g:GetNodeLabel(n),g:GetNodeEnabled(n),d.Slope,d.Offset,d.Power,d.Saturation,"lut",g:GetLUT(n),"tools",table.concat(g:GetToolsInNode(n),",")) end
end
local z=c:GetProperties()
print("crop",z.Pan,z.Tilt,z.ZoomX,z.ZoomY,z.CropLeft,z.CropRight)
for _,name in ipairs({"VCLead","VCAmount","VCTail","VCCue2","VCCue3","VCCue4","VCCue5"}) do local x=assert(cp:FindTool(name))
print("TXT",name,x:GetInput("StyledText",95),x:GetInput("Font",95),x:GetInput("Size",95),x:GetInput("Red1",95),x:GetInput("Green1",95),x:GetInput("Blue1",95),x:GetInput("Enabled2",95),x:GetInput("Enabled3",95)) end
for _,name in ipairs({"VCLeadMix","VCAmountMix","VCCue2Mix","VCCue3Mix","VCCue4Mix","VCCue5Mix"}) do keys(cp:FindTool(name),"Blend") end
keys(cp:FindTool("VCAmount"),"End") keys(cp:FindTool("VCLead"),"End") keys(cp:FindTool("VCAmount"),"Size")
keys(cp:FindTool("Emphasis"),"Size")
for _,v in ipairs(t:GetItemListInTrack("video",2)) do
 print("V2",v:GetType(),v:GetName(),v:GetStart(),v:GetEnd())
 if v:GetType()=="video" then
 local f=v:GetFusionCompByIndex(1) keys(f:FindTool("InfoMotion"),"Size") keys(f:FindTool("InfoFade"),"Blend") end end
for _,fx in ipairs(t:GetItemListInTrack("audio",1)[3]:GetEffects("audio") or {}) do print("FX",fx:GetInfo().id,fx:GetIsEnabled()) end
local tone=t:GetItemListInTrack("audio",2)[1] print("tone",tone:GetName(),tone:GetStart(),tone:GetEnd(),tone:GetProperties().AudioVolume)
print("END-VERIFY")
