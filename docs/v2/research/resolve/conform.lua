local pm=resolve:GetProjectManager() local p=pm:GetCurrentProject()
assert(p:GetName()=="V2_Lab_1226" and p:GetTimelineCount()==0)
local mp=p:GetMediaPool()
local dir=[[<LAB>/]]
local media=mp:ImportMedia({dir.."20261216.mov"})
print("ImportMedia",media and #media)
if media and media[1] then print("source",media[1]:GetClipProperty("Resolution"), media[1]:GetClipProperty("FPS"),media[1]:GetClipProperty("Video Codec")) end
local function add(path,name)
 local t=mp:ImportTimelineFromFile(path,{timelineName=name,importSourceClips=false,sourceClipsFolders={mp:GetRootFolder()},setProjectSettings=false})
 print("import",name,t and t:GetName(),t and t:GetEndFrame())
 if t then print("current",p:SetCurrentTimeline(t),t:GetStartFrame(),t:GetSetting("timelineFrameRate"),t:GetSetting("timelineResolutionWidth"),t:GetSetting("timelineResolutionHeight")) end
end
add([[<REPO>/workspace/goal-20261226/20261216/rough.fcpxml]],"Baseline")
add(dir.."V2_324.fcpxml","V2_324")
print("SAVE",pm:SaveProject())
