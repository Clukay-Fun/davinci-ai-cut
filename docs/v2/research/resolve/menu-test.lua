local p=resolve:GetProjectManager():GetCurrentProject()
if p and p:GetName()=="V2_Lab_1226" then
 local t=p:GetCurrentTimeline()
 if t and t:GetName()=="V2_324" then
 print("menu-marker",t:AddMarker(101,"Blue","Probe 1226","Internal menu script test",1,"V2-menu-1226"))
 end
end
