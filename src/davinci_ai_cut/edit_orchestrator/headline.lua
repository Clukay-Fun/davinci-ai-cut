-- A single video-only top track, one item for the whole edited duration.
local function headline(p,t,export)
    local row=q.headline
    if q.verifyText then out.themeText="" end
    local mp=p:GetMediaPool()
    local origin=t:GetStartFrame()
    local length=q.spans[#q.spans][2]
    local write=q.step=="materialize" or q.step=="apply"
    if t:GetTrackCount("video")==1 and write then
        check(t:AddTrack("video"),"title_track")
        check(t:SetTrackName("video",2,"Theme"),"title_name")
    end
    check(t:GetTrackCount("video")==2 and t:GetIsTrackEnabled("video",2) and t:GetTrackName("video",2)=="Theme","title_track_state")
    local clips=t:GetItemListInTrack("video",2)
    if #clips==0 and write then
        local asset
        for _,v in ipairs(mp:GetRootFolder():GetClipList()) do
            if v:GetClipProperty("File Path")==row.path then
                check(not asset,"ambiguous_title_media")
                asset=v
            end
        end
        if not asset then
            local added=check(mp:ImportMedia({row.path}),"title_import")
            check(#added==1,"title_count")
            asset=added[1]
        end
        check(asset:GetClipProperty("File Path")==row.path,"title_path")
        local items=mp:AppendToTimeline({{mediaPoolItem=asset,mediaType=1,trackIndex=2,startFrame=0,endFrame=length,recordFrame=origin}})
        check(items and #items==1,"title_append")
        clips=t:GetItemListInTrack("video",2)
    end
    check(#clips==1,"title_items")
    local item=clips[1]
    local media=check(item:GetMediaPoolItem(),"title_media")
    local ids=identity(item)..","..identity(media)
    check(item:GetClipEnabled() and item:GetStart()==origin and item:GetEnd()==origin+length and item:GetLeftOffset()==0 and media:GetClipProperty("File Path")==row.path,"title_range")
    check(not q.themeIdentity or ids==q.themeIdentity,"title_identity")
    if export and q.draftTheme then check(ids==q.draftTheme,"draft_theme_identity") end
    local fresh=item:GetFusionCompCount()==0
    if fresh and write and not export then
        check(item:ImportFusionComp(q.importDir.."/theme.comp"),"import_theme")
        check(item:LoadFusionCompByName(item:GetFusionCompNameList()[1]),"load_theme")
    end
    if fresh and export then
        check(resolve:OpenPage("edit"),"theme_edit")
        local rate=math.floor(tonumber(q.rate)+0.5)
        local f=origin+math.floor(length/2)
        local s=math.floor(f/rate)
        local tc=string.format("%02d:%02d:%02d:%02d",math.floor(s/3600),math.floor(s/60)%60,s%60,f%rate)
        check(t:SetCurrentTimecode(tc),"theme_seek")
        check(identity(check(t:GetCurrentVideoItem(),"no_theme_target"))==identity(item),"theme_focus")
        check(resolve:OpenPage("fusion"),"theme_fusion")
        if item:GetFusionCompCount()==0 then check(item:AddFusionComp(),"theme_comp") end
    end
    check(item:GetFusionCompCount()==1,"theme_count")
    local comp=check(item:GetFusionCompByIndex(1),"theme_get")
    local key="Topic"..q.run:sub(1,8)
    local function rgb(hex)
        return tonumber(hex:sub(2,3),16)/255,tonumber(hex:sub(4,5),16)/255,tonumber(hex:sub(6,7),16)/255
    end
    local function node(kind,id,x,y)
        comp:SetActiveTool()
        local n=check(comp:AddTool(kind,false,x,y,false,false),"theme_add")
        n:SetAttrs({TOOLS_Name=id,TOOLB_NameSet=true})
        check(n.Name==id,"theme_node")
        return n
    end
    local band=row.lines[1].backdrop and row.lines[1].backdrop.center_y
    local function build()
        local chain=check(comp:FindTool("MediaIn1"),"theme_input")
        for j,line in ipairs(row.lines) do
            local bg=line.backdrop
            if bg then
                local mask=node("RectangleMask",key.."Box"..j,j*4-1,-3)
                mask.Center={bg.center_y and 0.5 or line.x,bg.center_y or line.y}
                mask.Width=bg.width
                mask.Height=bg.height
                local paper=node("Background",key.."Tint"..j,j*4-1,-1)
                paper.TopLeftRed,paper.TopLeftGreen,paper.TopLeftBlue=rgb(bg.color)
                -- Lower the contribution of the complete opaque fill: changing the
                -- alpha alone can leave unassociated RGB and clip the wall to white.
                paper.TopLeftAlpha=1
                paper.EffectMask=mask.Mask
                local merge=node("Merge",key.."Back"..j,j*4-1,1)
                merge.Background=chain.Output
                merge.Foreground=paper.Output
                merge.Blend=bg.opacity
                chain=merge
            end
            local tx=node("TextPlus",key.."Line"..j,j*4,-1)
            tx.Font=line.font
            tx.Style=line.face
            tx.StyledText=line.text
            tx.Size=line.size
            tx.Center={line.x,line.y}
            tx.Red1,tx.Green1,tx.Blue1=rgb(line.ink)
            if band or q.printing then
                tx.Enabled2=1
                tx.Enabled3=1
                if q.printing and q.printing.title.weight_edge then
                    tx.Enabled4=1
                    tx.ElementShape4=1
                    tx.Level4=3
                end
            end
            local m=node("Merge",key.."Mix"..j,j*4,1)
            m.Background=chain.Output
            m.Foreground=tx.Output
            chain=m
        end
        comp:FindTool("MediaOut1").Input=chain.Output
    end
    if fresh and export then
        comp:Lock()
        comp:StartUndo("Create editable programme title")
        local ok,err=pcall(build)
        comp:EndUndo(ok)
        comp:Unlock()
        check(ok,err)
        check(item:LoadFusionCompByName(item:GetFusionCompNameList()[1]),"theme_activate")
        comp=item:GetFusionCompByIndex(1)
    end
    local function source(n) return n:GetConnectedOutput():GetTool().Name end
    local info=comp:GetAttrs()
    local a,b=info.COMPN_RenderStart,info.COMPN_RenderEnd
    check(b-a+1==length,"theme_span")
    local chain="MediaIn1"
    for j,line in ipairs(row.lines) do
        local bg=line.backdrop
        if bg then
            local mask=check(comp:FindTool(key.."Box"..j),"theme_box")
            local paper=check(comp:FindTool(key.."Tint"..j),"theme_tint")
            local merge=check(comp:FindTool(key.."Back"..j),"theme_back")
            check(source(merge.Background)==chain and source(merge.Foreground)==paper.Name and source(paper.EffectMask)==mask.Name,"theme_bg_link")
            local red,green,blue=rgb(bg.color)
            for _,at in ipairs({a,b}) do
                local center=mask:GetInput("Center",at)
                check(same(center[1],bg.center_y and 0.5 or line.x) and same(center[2],bg.center_y or line.y) and same(mask:GetInput("Width",at),bg.width) and same(mask:GetInput("Height",at),bg.height),"theme_box_geometry")
                local blend=q.surfaceMode=="blend"
                check(same(paper:GetInput("TopLeftRed",at),red) and same(paper:GetInput("TopLeftGreen",at),green) and same(paper:GetInput("TopLeftBlue",at),blue) and same(paper:GetInput("TopLeftAlpha",at),blend and 1 or bg.opacity),"theme_bg_color")
                check(same(merge:GetInput("Blend",at),blend and bg.opacity or 1),"theme_bg_mix")
                if blend then out.surfaceMode="blend" end
            end
            chain=merge.Name
        end
        local tx=check(comp:FindTool(key.."Line"..j),"theme_text")
        local m=check(comp:FindTool(key.."Mix"..j),"theme_overlay")
        check(source(m.Background)==chain and source(m.Foreground)==tx.Name,"theme_link")
        local red,green,blue=rgb(line.ink)
        if band and export and q.step=="materialize" and not q.printing then
            tx:SetInput("Thickness2",0.05)
            tx:SetInput("Red2",0.012)
            tx:SetInput("Green2",0.018)
            tx:SetInput("Blue2",0.03)
            tx:SetInput("SoftnessX3",1)
            tx:SetInput("SoftnessY3",1)
        end
        local times=q.verifyText and {a,math.floor((a+b)/2),b} or {a,b}
        for _,at in ipairs(times) do
            local center=tx:GetInput("Center",at)
            local body=tx:GetInput("StyledText",at)
            if q.verifyText and at==a then out.themeText=out.themeText..#body..":"..body end
            check(body==line.text and tx:GetInput("Font",at)==line.font and tx:GetInput("Style",at)==line.face,"theme_copy")
            check(same(tx:GetInput("Size",at),line.size) and same(center[1],line.x) and same(center[2],line.y),"theme_layout")
            check(same(tx:GetInput("Red1",at),red) and same(tx:GetInput("Green1",at),green) and same(tx:GetInput("Blue1",at),blue) and same(m:GetInput("Blend",at),1),"theme_color")
            if q.printing and q.step~="apply" then
                finishText(tx,q.printing.title,export and q.step=="materialize",at,false)
            elseif band and q.step~="apply" then
                check(same(tx:GetInput("Enabled2",at),1) and same(tx:GetInput("Thickness2",at),0.05) and same(tx:GetInput("Red2",at),0.012) and same(tx:GetInput("Green2",at),0.018) and same(tx:GetInput("Blue2",at),0.03),"theme_outline")
                check(same(tx:GetInput("Enabled3",at),1) and same(tx:GetInput("SoftnessX3",at),1) and same(tx:GetInput("SoftnessY3",at),1),"theme_shadow")
            end
        end
        chain=m.Name
    end
    check(source(comp:FindTool("MediaOut1").Input)==chain,"theme_output")
    if export and q.step=="materialize" then
        check(item:ExportFusionComp(q.exportDir.."/theme.comp",1),"theme_export")
        check(resolve:OpenPage("edit"),"leave_theme")
    else
        if q.step=="apply" then check(resolve:OpenPage("edit"),"leave_title_draft") end
        out.theme=ids
        out.titleRows=#row.lines
    end
end
