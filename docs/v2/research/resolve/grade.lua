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
local g=c:GetNodeGraph()
print("png pre",p:ExportCurrentFrameAsStill(dir.."raw108.png"))
print("zoom",c:SetProperties({ZoomX=1.045,ZoomY=1.045,Pan=6,Tilt=12,CropLeft=4,CropRight=4}))
for k,v in pairs(c:GetProperties()) do if k=="ZoomX" or k=="Pan" or k=="Tilt" or k:find("Crop") then print("size",k,v) end end
print("label",g:SetNodeLabel(1,"Lab Balance 01"),g:GetNodeLabel(1))
print("cdl",c:SetCDL({NodeIndex=1,Slope="1.034 1.012 0.996",Offset="0.004 0.004 0.004",Power="1.020 1.020 1.020",Saturation=1.045}))
for k,v in pairs(c:GetCDL(1)) do print("readback",k,v) end
print("graph",g:GetNodeLabel(1),g:GetNodeEnabled(1),table.concat(g:GetToolsInNode(1),","))
print("save",pm:SaveProject())
print("export-comp",c:ExportFusionComp(dir.."lab.comp",1))
print("color",resolve:OpenPage("color"))
