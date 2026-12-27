-- An inactive draft clip can acquire an empty Fusion shell during a page switch.
-- Only inspect it on the already bound Edit timeline. Never export this shell.
local function passthrough(item)
    if item:GetFusionCompCount()~=1 then return false end
    local comp=check(item:GetFusionCompByIndex(1),"inactive_comp")
    local required={MediaIn1="MediaIn",MediaOut1="MediaOut",Left="AudioDisplay",Right="AudioDisplay"}
    for _,n in pairs(comp:GetToolList(false)) do
        if not required[n.Name] or required[n.Name]~=n.ID then return false end
        required[n.Name]=nil
    end
    if next(required) then return false end
    local port=comp:FindTool("MediaOut1").Input:GetConnectedOutput()
    return port and port:GetTool().Name=="MediaIn1"
end
-- Called only after the full source, timeline and object snapshot has matched.
local function captions(timeline)
    local style=q.style
    local clips=timeline:GetItemListInTrack("video",1)
    local create=q.step=="apply"
    local change=q.step=="bypass"
    local prefix="Caption"..q.run:sub(1,8)
    out.registered=0
    out.motion=0
    out.cards=0
    out.portraits=0
    out.moves=0
    if q.verifyText then out.pageText="" end
    out.captions=0
    out.layers=0
    out.revised=q.revised
    local function rgb(hex)
        return tonumber(hex:sub(2,3),16)/255,tonumber(hex:sub(4,5),16)/255,tonumber(hex:sub(6,7),16)/255
    end
    local function verifyColor(tool,frame,hex)
        local r,g,b=rgb(hex)
        return same(tool:GetInput("Red1",frame),r) and same(tool:GetInput("Green1",frame),g) and same(tool:GetInput("Blue1",frame),b)
    end
    local function color(tool,hex)
        tool.Red1,tool.Green1,tool.Blue1=rgb(hex)
    end
    local function segment(i,rows,moves,portraits)
        local item=clips[i]
        local span=q.spans[i]
        if q.importDir and item:GetFusionCompCount()==0 then
            check(item:ImportFusionComp(q.importDir.."/v"..i..".comp"),"import_comp")
            check(item:LoadFusionCompByName(item:GetFusionCompNameList()[1]),"load_comp")
            out.partial="imported"
        end
        local new=item:GetFusionCompCount()==0
        check(not new or create,"missing_comp")
        local comp
        local activate=new or (change and (function()
            -- A full-length Theme is the current item on V2. The verified V1
            -- composition is already bound. Do not enter the overlaid title.
            if q.headline or q.testPortrait or q.replaceImage then return false end
            for _,row in ipairs(rows) do if row.cue==style.revision.cue then return true end end
            return false
        end)())
        if activate then
            check(resolve:OpenPage("edit"),"select_edit")
            local rate=math.floor(tonumber(q.rate)+0.5)
            local f=timeline:GetStartFrame()+(rows[1] and rows[1].start or span[1])
            local s=math.floor(f/rate)
            local tc=string.format("%02d:%02d:%02d:%02d",math.floor(s/3600),math.floor(s/60)%60,s%60,f%rate)
            check(timeline:SetCurrentTimecode(tc) and identity(timeline:GetCurrentVideoItem())==identity(item),"select_clip")
            check(resolve:OpenPage("fusion"),"select_fusion")
        end
        if new and item:GetFusionCompCount()==0 then
            comp=check(item:AddFusionComp(),"add_comp")
            out.partial="newComp"
        end
        check(item:GetFusionCompCount()==1,"foreign_comp")
        comp=check(item:GetFusionCompByIndex(1),"get_comp")
        local info=comp:GetAttrs()
        local offset=check(tonumber(info.COMPN_RenderStart),"render_start")-span[1]
        check(info.COMPN_RenderEnd+1==span[2]+offset,"comp_span")
        local function name(r,j)
            return prefix.."C"..r.cue.."L"..j
        end
        local function frameLayer(chain,node)
            if not q.crop then return chain end
            local id="Framing"..q.run:sub(1,8)
            local c=q.crop
            local x,y=0.5+c.x,0.5+c.y
            if node then
                local n=node("Transform",id,1)
                n.Input=chain.Output
                n.Size=c.scale
                n.Center={x,y}
                return n
            end
            local n=check(comp:FindTool(id),"missing_fit")
            check(n.Input:GetConnectedOutput():GetTool().Name==chain,"fit_input")
            for _,at in ipairs({info.COMPN_RenderStart,info.COMPN_RenderEnd}) do
                local center=n:GetInput("Center",at)
                local pivot=n:GetInput("Pivot",at)
                check(same(pivot[1],0.5) and same(pivot[2],0.5) and same(center[1],x) and same(center[2],y) and same(n:GetInput("Size",at),c.scale),"fit_layout")
            end
            out.registered=out.registered+1
            return id
        end
        local function draw()
            local input=check(comp:FindTool("MediaIn1"),"missing_input")
            local output=check(comp:FindTool("MediaOut1"),"missing_output")
            local chain=input
            local col=1
            local function node(kind,id,level)
                comp:SetActiveTool()
                local n=check(comp:AddTool(kind,false,col,level,false,false),"add_"..kind)
                n:SetAttrs({TOOLS_Name=id,TOOLB_NameSet=true})
                check(n.Name==id,"node_name")
                return n
            end
            local function spline(n,field,keys)
                local k={}
                for f,v in pairs(keys) do k[f+offset]={v,Flags={Linear=true}} end
                n[field]=comp:BezierSpline()
                n[field]:GetConnectedOutput():GetTool():SetKeyFrames(k,true)
            end
            local function overlay(fg,id,a,b)
                local n=node("Merge",id.."Gate",1)
                n.Background=chain.Output
                n.Foreground=fg.Output
                spline(n,"Blend",{[a-1]=0,[a]=1,[b-1]=1,[b]=0})
                col=col+2
                chain=n
            end
            local function text(id,v,ink,accent)
                local n=node("TextPlus",id.."Text",-1)
                n.Font=style.font
                n.Style=style.face
                n.StyledText=v.text
                n.Center={v.x,v.y}
                n.Enabled2=accent and 0 or 1
                n.Enabled3=not accent and style.shadow>0 and 1 or 0
                color(n,ink)
                if v.zoom>1 then
                    spline(n,"Size",{[v.start]=v.size,[v.start+2]=v.size*v.zoom,[v.start+5]=v.size})
                else n.Size=v.size end
                return n
            end
            chain=frameLayer(chain,node)
            if q.crop then col=col+2 end
            for _,m in ipairs(moves) do
                chain=moveLayer(m,node,comp,chain,offset,spline)
                col=col+2
            end
            for _,m in ipairs(portraits) do
                chain=portraitLayer(m,node,comp,chain,offset,spline)
                col=col+3
            end
            for _,m in ipairs(q.cards or {}) do
                if m.segment==i-1 then
                    chain=cardLayer(m,node,comp,chain,offset,spline)
                    col=col+4
                end
            end
            for _,m in ipairs(q.motion or {}) do
                if m.segment==i-1 then
                    chain=motionLayer(m,node,comp,chain,offset,spline)
                    col=col+3
                end
            end
            for _,row in ipairs(rows) do
                if style.plate>0 then
                    local id=name(row,0)
                    local h,w=0,0
                    for _,v in ipairs(row.layers) do
                        h=math.max(h,math.abs(v.y-style.y)*2+0.79*v.size*v.zoom*q.width/q.height)
                        w=math.max(w,math.abs(v.x-0.5)*2+v.width)
                    end
                    local mask=node("RectangleMask",id.."Mask",-3)
                    mask.Center={0.5,style.y}
                    mask.Width=math.min(0.87,w+0.055)
                    mask.Height=h+0.012
                    mask.CornerRadius=0.2
                    local bg=node("Background",id.."Back",-1)
                    bg.TopLeftRed=0.012
                    bg.TopLeftGreen=0.024
                    bg.TopLeftBlue=0.041
                    bg.TopLeftAlpha=style.plate
                    bg.EffectMask=mask.Mask
                    overlay(bg,id,row.start,row["end"])
                end
                for j,v in ipairs(row.layers) do
                    local id=name(row,j)
                    local n=text(id,v,v.fill,false)
                    local starts,ends={},{}
                    if #v.reveal>0 then
                        local left,right=0,0
                        for _,p in ipairs(v.reveal) do
                            starts[p[1]-1],ends[p[1]-1]=left,right
                            left,right=right,p[2]
                            starts[p[1]],ends[p[1]]=left,right
                        end
                        spline(n,"End",ends)
                    end
                    overlay(n,id,v.start,row["end"])
                    if v.active_end then
                        local active=text(id.."Active",v,style.accent,true)
                        spline(active,"Start",starts)
                        spline(active,"End",ends)
                        overlay(active,id.."Active",v.start,v.active_end)
                    end
                end
            end
            output.Input=chain.Output
            out.partial="connected"
        end
        if new then
            comp:Lock()
            comp:StartUndo("Build approved caption layers")
            local ok,reason=pcall(draw)
            comp:EndUndo(ok)
            comp:Unlock()
            check(ok,reason)
            local loaded=item:LoadFusionCompByName(item:GetFusionCompNameList()[1])
            check(loaded,"activate_comp")
            comp=item:GetFusionCompByIndex(1)
        end
        local chain=frameLayer("MediaIn1",nil)
        for _,m in ipairs(moves) do
            chain=moveLayer(m,nil,comp,chain,offset)
        end
        for _,m in ipairs(portraits) do
            chain=portraitLayer(m,nil,comp,chain,offset)
        end
        for _,m in ipairs(q.cards or {}) do
            if m.segment==i-1 then chain=cardLayer(m,nil,comp,chain,offset) end
        end
        for _,m in ipairs(q.motion or {}) do
            if m.segment==i-1 then chain=motionLayer(m,nil,comp,chain,offset) end
        end
        local function source(n) return n:GetConnectedOutput():GetTool().Name end
        local function gate(id,fg,a,b)
            local m=check(comp:FindTool(id.."Gate"),"missing_gate")
            check(source(m.Background)==chain and source(m.Foreground)==fg,"miswired_gate")
            check(same(m:GetInput("Blend",a+offset),1) and same(m:GetInput("Blend",b-1+offset),1),"invisible")
            if a>span[1] then check(same(m:GetInput("Blend",a-1+offset),0),"early_gate") end
            if b<span[2] then check(same(m:GetInput("Blend",b+offset),0),"late_gate") end
            chain=m.Name
        end
        for _,row in ipairs(rows) do
            if style.plate>0 then gate(name(row,0),name(row,0).."Back",row.start,row["end"]) end
            for j,v in ipairs(row.layers) do
                local id=name(row,j)
                local n=check(comp:FindTool(id.."Text"),"missing_text")
                gate(id,n.Name,v.start,row["end"])
                local at=v.start+offset
                if q.exportDir and not q.printing then
                    n:SetInput("Thickness2",style.stroke)
                    n:SetInput("Red2",0.012)
                    n:SetInput("Green2",0.018)
                    n:SetInput("Blue2",0.03)
                    if style.shadow>0 then
                        n:SetInput("SoftnessX3",style.shadow)
                        n:SetInput("SoftnessY3",style.shadow)
                    end
                end
                if q.printing and q.step~="apply" then
                    finishText(n,q.printing.subtitle,q.exportDir,at,false)
                elseif q.step~="apply" then
                    check(same(n:GetInput("Thickness2",at),style.stroke) and same(n:GetInput("Red2",at),0.012) and same(n:GetInput("Green2",at),0.018) and same(n:GetInput("Blue2",at),0.03),"stroke")
                    if style.shadow>0 then check(same(n:GetInput("SoftnessX3",at),style.shadow) and same(n:GetInput("SoftnessY3",at),style.shadow),"shadow") end
                end
                local body=n:GetInput("StyledText",at)
                if q.verifyText then
                    check(n:GetInput("StyledText",row["end"]-1+offset)==body,"caption_text_changed")
                    out.pageText=out.pageText..row.cue.."."..j..":"..#body..":"..body
                end
                check(body==v.text and n:GetInput("Font",at)==style.font and n:GetInput("Style",at)==style.face,"font_or_body")
                check(same(n:GetInput("Size",at),v.size),"size")
                if v.zoom>1 then check(same(n:GetInput("Size",at+2),v.size*v.zoom),"zoom") end
                for _,p in ipairs(v.reveal) do
                    check(same(n:GetInput("End",p[1]+offset),p[2]),"reveal")
                end
                local expected=v.fill
                if q.revised and style.revision and style.revision.cue==row.cue and v.highlight==1 then
                    expected=style.revision.fill
                    if change and verifyColor(n,at,v.fill) then color(n,expected) end
                end
                check(verifyColor(n,at,expected),"fill")
                if v.active_end then
                    local active=check(comp:FindTool(id.."ActiveText"),"missing_active_word")
                    if q.printing and q.step~="apply" then finishText(active,q.printing.subtitle,q.exportDir,at,true) end
                    gate(id.."Active",active.Name,v.start,v.active_end)
                    local function verifyWord(f,left,right)
                        local t=f+offset
                        check(same(active:GetInput("Start",t),left) and same(active:GetInput("End",t),right) and same(n:GetInput("End",t),right),"active_window")
                        check(verifyColor(active,t,style.accent),"active_color")
                    end
                    for _,t in ipairs({at,v.active_end-1+offset}) do
                        local pos=active:GetInput("Center",t)
                        local base=n:GetInput("Center",t)
                        check(active:GetInput("StyledText",t)==v.text and active:GetInput("Font",t)==style.font and active:GetInput("Style",t)==style.face,"active_copy")
                        check(same(active:GetInput("Size",t),v.size) and same(pos[1],v.x) and same(pos[2],v.y) and same(base[1],v.x) and same(base[2],v.y),"active_layout")
                    end
                    local left,right=0,0
                    for _,p in ipairs(v.reveal) do
                        if p[1]>v.start then verifyWord(p[1]-1,left,right) end
                        left,right=right,p[2]
                        verifyWord(p[1],left,right)
                    end
                    verifyWord(v.active_end-1,left,right)
                end
                out.layers=out.layers+1
            end
            out.captions=out.captions+1
        end
        check(source(comp:FindTool("MediaOut1").Input)==chain,"disconnected")
        if q.exportDir then
            check(item:ExportFusionComp(q.exportDir.."/v"..i..".comp",1),"export_comp")
        end
        if activate then check(resolve:OpenPage("edit"),"leave_fusion") end
    end
    for i=1,#q.spans do
        local rows={}
        for _,r in ipairs(q.captions) do
            if r.segment==i-1 then table.insert(rows,r) end
        end
        local moves={}
        for _,m in ipairs(q.moves or {}) do
            if m.segment==i-1 then table.insert(moves,m) end
        end
        local portraits={}
        for _,m in ipairs(q.portraits or {}) do
            if m.segment==i-1 then table.insert(portraits,m) end
        end
        local animated=false
        for _,m in ipairs(q.motion or {}) do if m.segment==i-1 then animated=true end end
        if q.crop or animated or #rows>0 or #moves>0 or #portraits>0 then
            segment(i,rows,moves,portraits)
        elseif clips[i]:GetFusionCompCount()~=0 then
            check(q.headline and q.step=="materialize" and q.exportDir and not q.importDir and identity(timeline)==q.draft and passthrough(clips[i]),"foreign_layer")
            out.emptyDraft=(out.emptyDraft or 0)+1
        end
    end
end
