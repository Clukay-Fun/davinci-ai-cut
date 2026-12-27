-- Internal Resolve Free Lua. q is a literal table supplied by the local controller.
-- One operation per invocation. Never close or load the project from this script.
local out = {run=q.run, revision=q.revision, plan=q.plan, request=q.request, step=q.step, operation=q.operation}
local function check(ok, code)
    if not ok then error(code, 0) end
    return ok
end
local function named(list, name)
    for _, item in ipairs(list) do if item==name then return true end end
    return false
end
local function same(x,y)
    return x and y and math.abs(tonumber(x)-tonumber(y))<0.0001
end
local function identity(x)
    local id = x:GetUniqueId()
    check(type(id)=="string" and #id>0, "missing_id")
    return id
end
local function snapshot(t)
    local origin = t:GetStartFrame()
    local stop = t:GetEndFrame()
    check(same(t:GetSetting("timelineFrameRate"),q.rate), "timeline_rate")
    check(tonumber(t:GetSetting("timelineResolutionWidth"))==q.width and tonumber(t:GetSetting("timelineResolutionHeight"))==q.height, "dimensions")
    check(stop-origin == q.spans[#q.spans][2], "duration")
    local objects = {}
    local target
    for _, kind in ipairs({"video","audio"}) do
        local extra=kind=="video" and ((q.images and t:GetName()=="Preview") or (q.headline and t:GetName()~=q.base))
        local count=t:GetTrackCount(kind)
        check((count==1 or (extra and count==2) or (kind=="audio" and q.sound and count>=2 and count<=q.sound[#q.sound].track)) and t:GetIsTrackEnabled(kind,1), "tracks")
        local items = t:GetItemListInTrack(kind,1)
        check(#items==#q.spans, "clip_count")
        for i, item in ipairs(items) do
            local s = q.spans[i]
            check(item:GetStart()==origin+s[1] and item:GetEnd()==origin+s[2] and item:GetLeftOffset()==s[3], "cut_or_source_offset")
            local media = item:GetMediaPoolItem()
            check(media and media:GetClipProperty("File Path")==q.video and item:GetClipEnabled(), "media_or_clip_disabled")
            table.insert(objects, identity(item))
            table.insert(objects, identity(media))
            if kind=="video" and i==q.index then target=item end
        end
    end
    local ids=table.concat(objects,",")
    out.timeline=identity(t)
    out.objects=ids
    out.origin=origin
    out.frames=stop-origin
    out.target=identity(target)
    if q.timeline then
        check(q.timeline==out.timeline and q.objects==ids and q.origin==origin, "stale_objects")
    end
    return target
end
local function stamp(t,create)
    local marker=t:GetMarkerByCustomData(q.stamp)
    if not marker and create then
        check(t:AddMarker(0,"Blue","AI Cut","Task identity",1,q.stamp),"add_stamp")
        marker=t:GetMarkerByCustomData(q.stamp)
    end
    check(marker and marker.name=="AI Cut", "missing_stamp")
end
local function prepare(pm,p)
    local pool=p:GetMediaPool()
    local root=pool:GetRootFolder()
    check(p:GetTimelineCount()<=1 and #root:GetSubFolderList()==0,"unexpected_content")
    if p:GetTimelineCount()==0 then
        local media=root:GetClipList()
        check(#media==0 or (#media==1 and media[1]:GetClipProperty("File Path")==q.video),"nonempty_pool")
        if #media==0 then
            p:SetSetting("timelineFrameRate",q.rate)
            p:SetSetting("timelineResolutionWidth",tostring(q.width))
            p:SetSetting("timelineResolutionHeight",tostring(q.height))
            check(same(p:GetSetting("timelineFrameRate"),q.rate),"project_rate")
            local imported=pool:ImportMedia({q.video})
            check(imported and #imported==1 and imported[1]:GetClipProperty("File Path")==q.video,"import_media")
        end
        out.partial="media"
        local t=pool:ImportTimelineFromFile(q.xml,{timelineName=q.base,importSourceClips=false,sourceClipsFolders={root},setProjectSettings=false})
        check(t and p:SetCurrentTimeline(t),"import_timeline")
    end
    local t=p:GetCurrentTimeline()
    check(t and t:GetName()==q.base,"base_timeline")
    snapshot(t)
    stamp(t,true)
    check(pm:SaveProject(),"save_baseline")
end
local function grade(item)
    local graph=item:GetNodeGraph()
    check(graph and graph:GetNumNodes()==1 and (q.captions or item:GetFusionCompCount()==0), "unexpected_graph")
    local function read()
        local c=item:GetCDL(1)
        check(c and c.Saturation and c.Slope and c.Offset and c.Power,"missing_cdl")
        out.saturation=tonumber(c.Saturation)
        out.enabled=graph:GetNodeEnabled(1)
        out.label=graph:GetNodeLabel(1) or ""
        out.balance=table.concat({c.Slope,c.Offset,c.Power},"|")
        return c
    end
    local c=read()
    if q.balance then check(q.balance==out.balance,"balance_changed") end
    if q.step=="apply" and not q.captions then
        check(out.enabled and (out.label==q.label or out.label==q.initialLabel), "foreign_node")
        if out.label~=q.label then
            check(same(out.saturation,1),"unexpected_grade")
            check(graph:SetNodeLabel(1,q.label),"set_label")
            out.partial="label"
        end
        if not same(out.saturation,q.saturation) then
            check(same(out.saturation,1),"unexpected_saturation")
            check(item:SetCDL({NodeIndex=1,Slope=c.Slope,Offset=c.Offset,Power=c.Power,Saturation=q.saturation}),"set_cdl")
            out.partial="cdl"
        end
    end
    if q.step=="bypass" and not q.captions then
        check(out.label==q.label and same(out.saturation,q.saturation),"wrong_restored_grade")
        if out.enabled then check(graph:SetNodeEnabled(1,false),"bypass") end
    end
    graph=item:GetNodeGraph()
    read()
    if q.balance then check(q.balance==out.balance,"balance_changed") end
    if q.graded then
        check(out.label==q.label and same(out.saturation,q.saturation) and out.enabled==q.enabled,"grade_readback")
    else
        check(same(out.saturation,1) and out.enabled==true, "non_neutral_baseline")
    end
end
local function render(p,t)
    local job
    for _,r in ipairs(p:GetRenderJobList()) do
        if r.OutputFilename==q.filename..".mp4" then
            check(not job and r.TargetDir==q.directory and r.TimelineName==t:GetName(),"render_conflict")
            job=r.JobId
        end
    end
    if q.job then check(q.job==job,"job_missing") end
    if not job then
        check(not q.exists and not p:IsRenderingInProgress(),"render_not_safe")
        check(p:SetCurrentRenderMode(1) and p:SetCurrentRenderFormatAndCodec("mp4","H264"),"render_format")
        check(p:SetRenderSettings({SelectAllFrames=true,TargetDir=q.directory,CustomName=q.filename,ExportVideo=true,ExportAudio=true,FormatWidth=q.width,FormatHeight=q.height,VideoQuality=12000,AudioCodec="aac",AudioSampleRate=48000,AudioBitDepth=16}),"render_settings")
        job=check(p:AddRenderJob(),"add_job")
        out.partial="added"
    end
    out.job=job
    local status=p:GetRenderJobStatus(job).JobStatus
    if status=="Ready" then
        check(not q.exists and not p:IsRenderingInProgress(),"ready_conflict")
        check(p:StartRendering({job},false),"start_job")
        out.partial="started"
        status=p:GetRenderJobStatus(job).JobStatus
    end
    if status=="Complete" and q.step=="after" then
        -- Read back settings only. Do not select a new codec or update the project.
        local settings={}
        local all=p:GetSetting() or {}
        local keys={"colorScienceMode","colorSpaceTimeline","colorSpaceOutput","colorSpaceTimelineGamma",
                    "colorSpaceOutputGamma","timelineFrameRate","timelinePlaybackFrameRate",
                    "videoDataLevels","timelineWorkingLuminanceMode","timelineProxyResolution","renderCacheMode"}
        for _,k in ipairs(keys) do
            local value=all[k]
            table.insert(settings,k.."="..(value==nil and "unknown" or tostring(value)))
        end
        local format=p:GetCurrentRenderFormatAndCodec() or {}
        out.videoSettings=table.concat(settings,",")
        out.renderFormat=tostring(format.format or "unknown")
        out.renderCodec=tostring(format.codec or "unknown")
        out.hostVersion=resolve:GetVersionString()
    end
    out.render=status
    check(status=="Complete" or status=="Ready" or status=="Rendering","render_failed")
end
-- Resolve 21 can show the right MediaIn range in memory yet persist a stale
-- GlobalOut after importing a composition. Reassert only a fully matched range.
local function syncMediaRanges(t)
    local function verify(input,a,s)
        local first,last=a.COMPN_GlobalStart,a.COMPN_GlobalEnd
        check(first==-s[3] and a.COMPN_RenderStart==0 and a.COMPN_RenderEnd==s[2]-s[1]-1 and last>=a.COMPN_RenderEnd,"source_range")
        check(input:GetInput("GlobalIn",0)==first and input:GetInput("GlobalOut",0)==last and input:GetInput("ClipTimeStart",0)==first and input:GetInput("ClipTimeEnd",0)==last,"media_in_time")
    end
    local entries={}
    for i,item in ipairs(t:GetItemListInTrack("video",1)) do
        if item:GetFusionCompCount()>0 then
            check(item:GetFusionCompCount()==1,"ambiguous_comp")
            local comp=check(item:GetFusionCompByIndex(1),"missing_comp")
            local input=check(comp:FindTool("MediaIn1"),"missing_source")
            local a=comp:GetAttrs()
            verify(input,a,q.spans[i])
            entries[#entries+1]={input,comp,a.COMPN_GlobalEnd,q.spans[i]}
        end
    end
    check(#entries>0,"no_compositions")
    for _,entry in ipairs(entries) do
        entry[1]:SetInput("GlobalOut",entry[3])
        verify(entry[1],entry[2]:GetAttrs(),entry[4])
    end
    out.syncedInputs=#entries
end
-- Shared Text+ finishing. Optional channels are available on the second
-- call, after the host has evaluated the newly enabled shading elements.
local fontFamilies
local function finishText(tx,s,write,at,accent)
    fontFamilies=fontFamilies or resolve:Fusion().FontManager:GetFontList()
    local families=fontFamilies
    check(families[s.font] and families[s.font][s.face],"font_unavailable")
    if write then tx:SetInput("CharacterSpacing",s.spacing) end
    check(same(tx:GetInput("CharacterSpacing",at),s.spacing),"tracking")
    if accent then return end
    local fields={Thickness2=s.stroke,Red2=0,Green2=0,Blue2=0,Opacity2=s.opacity,SoftnessX3=s.shadow,SoftnessY3=s.shadow,Opacity3=s.shadow_alpha,Red3=0,Green3=0,Blue3=0}
    if s.weight_edge then
        fields.Thickness2=s.weight_edge
        fields.Red2,fields.Green2,fields.Blue2=tx:GetInput("Red1",at),tx:GetInput("Green1",at),tx:GetInput("Blue1",at)
        fields.ElementShape4=1
        fields.Level4=3
        fields.Thickness4=s.stroke
        fields.Red4,fields.Green4,fields.Blue4=0,0,0
        fields.Opacity4=s.opacity
        check(same(tx:GetInput("Enabled4",at),1),"heading_edge")
    end
    for key,value in pairs(fields) do
        if write then tx:SetInput(key,value) end
        check(same(tx:GetInput(key,at),value),"text_"..key)
    end
    if write then tx:SetInput("Offset3",{s.dx,s.dy}) end
    local shift=tx:GetInput("Offset3",at)
    check(shift and same(shift[1],s.dx) and same(shift[2],s.dy),"shadow_offset")
    check(same(tx:GetInput("Enabled2",at),1) and same(tx:GetInput("Enabled3",at),1),"text_shading")
end
--@moves
--@portraits
--@motion
--@cards
--@sound
--@headline
--@captions
--@colors
--@layoutTrial
local function run()
    local pm=resolve:GetProjectManager()
    local p=pm:GetCurrentProject()
    check(p and p:GetName()==q.project,"wrong_project")
    if p:IsRenderingInProgress()~=false then
        if q.job and q.uid==identity(p) then
            local status=p:GetRenderJobStatus(q.job)
            if status and status.JobStatus=="Rendering" then
                out.job=q.job
                error("poll_active_job",0)
            end
        end
        error("busy",0)
    end
    local lib=pm:GetCurrentProjectLibrary()
    check(lib and lib.ProjectLibraryType=="Local","local_only")
    out.project=identity(p)
    out.library=lib.ProjectLibraryName
    out.folder=pm:GetCurrentFolder()
    if q.uid then check(out.project==q.uid and out.library==q.library and out.folder==q.folder,"wrong_identity") end
    if q.step=="bind" then
        local root=p:GetMediaPool():GetRootFolder()
        check(p:GetTimelineCount()==0 and #root:GetClipList()==0 and #root:GetSubFolderList()==0 and #p:GetRenderJobList()==0, "not_empty")
        return
    end
    if q.step=="rebind" then
        check(out.project~=q.old and out.library==q.library and out.folder==q.folder,"restore_identity")
    else
        check(q.uid,"unbound")
    end
    if q.step=="prepare" then
        check(resolve:OpenPage("edit"),"edit_page")
        prepare(pm,p)
    end
    local t=p:GetCurrentTimeline()
    check(t,"missing_timeline")
    if q.step=="duplicate" and p:GetTimelineCount()==1 then
        check(t:GetName()==q.base and identity(t)==q.parent, "parent")
        stamp(t,false)
        local item=snapshot(t)
        check(out.objects==q.parentObjects and out.origin==q.parentOrigin,"parent_changed")
        grade(item)
        local clone=check(t:DuplicateTimeline(q.copy),"duplicate")
        check(p:SetCurrentTimeline(clone),"select_duplicate")
        t=p:GetCurrentTimeline()
    end
    if q.step=="materialize" then
        check(q.captions and q.exportDir and (p:GetTimelineCount()==2 or p:GetTimelineCount()==3),"invalid_publish")
        local base=p:GetTimelineByIndex(1)
        local draft=p:GetTimelineByIndex(2)
        check(identity(base)==q.parent and identity(draft)==q.draft and base:GetName()==q.base and draft:GetName()==q.copy,"stale_source")
        stamp(base,false)
        stamp(draft,false)
        snapshot(base)
        check(out.objects==q.parentObjects and out.origin==q.parentOrigin,"source_changed")
        snapshot(draft)
        check(out.objects==q.draftObjects and out.origin==q.parentOrigin,"draft_changed")
        captions(draft)
        if q.headline then headline(p,draft,true) end
        q.importDir=q.exportDir
        q.exportDir=nil
        if p:GetTimelineCount()==2 then
            check(identity(t)==q.draft,"stale_draft")
            local clone=check(base:DuplicateTimeline(q.active),"create_preview")
            check(p:SetCurrentTimeline(clone),"select_preview")
            t=p:GetCurrentTimeline()
        end
        check(identity(t)~=q.draft and identity(t)~=q.parent,"preview_not_isolated")
    end
    check(p:GetTimelineCount()==q.count and t:GetName()==q.active,"wrong_timeline")
    if q.count>=2 then
        check(p:GetTimelineByIndex(1):GetName()==q.base and identity(p:GetTimelineByIndex(1))~=identity(t),"not_isolated")
    end
    local item=snapshot(t)
    stamp(t,q.step=="duplicate" or q.step=="materialize")
    if q.visualOff then
        local allowed={noLight="light",noTone="tone",noSoften="soften",noGrade="grade",checkOn="none"}
        check(q.verifyText and q.filename==q.step and allowed[q.step]==q.visualOff and q.enabled==(q.visualOff~="grade"),"probe_mode")
        if not q.job then
            q.preflight=true
            captions(t)
            if q.colors then colors(t) end
            if q.headline then headline(p,t,false) end
            if q.images then images(p,t) end
            q.preflight=false
        end
        out.visualOff=q.visualOff
    end
    if not q.colors then grade(item) end
    if q.captions then captions(t) end
    if q.colors then colors(t) end
    if q.headline then headline(p,t,q.step=="apply") end
    if q.images then images(p,t) end
    if q.sound then sound(p,t) end
    if q.step=="layoutTrial" then
        testLayout(t)
        check(out.trial and pm:SaveProject(),"save_layout")
    elseif q.step=="attenuate" then
        check(q.sound and out.attenuated and pm:SaveProject(),"save_attenuation")
    elseif q.step=="mix" or q.step=="duplicate" or q.step=="materialize" or q.step=="apply" or q.step=="bypass" or q.step=="confirmImport" then
        check(pm:SaveProject(),"save")
    elseif q.visualOff then
        if not q.job then check(pm:SaveProject(),"save_probe") end
        render(p,t)
    elseif q.filename and (q.step=="before" or q.step=="after" or q.step=="mixed" or q.step=="restored") then
        render(p,t)
    elseif q.step=="backup" or q.step=="checkpoint" then
        if not q.reuse then
            if q.step=="backup" and q.captions then syncMediaRanges(t) end
            check(pm:SaveProject() and pm:ExportProject(q.project,q.drp,false),"backup")
        end
        out.exported=true
    elseif q.step=="restore" then
        local exists=named(pm:GetProjectListInCurrentFolder(),q.restore)
        -- A previous attempt does not prove ownership of a same-name project.
        check(not exists,"restore_conflict")
        check(pm:ImportProject(q.drp,q.restore),"restore_failed")
        check(named(pm:GetProjectListInCurrentFolder(),q.restore),"restore_missing")
        out.imported=q.restore
    else
        check(q.step=="prepare" or q.step=="rebind" or q.step=="inspect","invalid_step")
    end
end
local ok,err=pcall(run)
out.status=ok and "ok" or "error"
if not ok then out.error=tostring(err) end
local lines={}
for key,value in pairs(out) do
    local hex=string.gsub(tostring(value),".",function(c) return string.format("%02x",string.byte(c)) end)
    table.insert(lines,key.."="..hex)
end
print("DAC2".."/"..q.request.."/"..table.concat(lines,";").."/END")
