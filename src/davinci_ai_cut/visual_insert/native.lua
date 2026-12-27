-- Native Text+ quotes over independently editable shapes.
local function cardLayer(row,node,comp,chain,offset,spline)
    local id="Card"..q.run:sub(1,8).."N"..row.index
    local a,b=row.start,row["end"]
    local function rgb(hex)
        return tonumber(hex:sub(2,3),16)/255,tonumber(hex:sub(4,5),16)/255,tonumber(hex:sub(6,7),16)/255
    end
    local function link(input)
        return input:GetConnectedOutput():GetTool().Name
    end
    local function layer(k,shape,hex,geometry)
        local r,g,h=rgb(hex)
        local key=id..k
        if node then
            local fg
            if shape then
                local mask=node("RectangleMask",key.."Mask",-4)
                mask.Center={geometry[1],geometry[2]}
                mask.Width=geometry[3]
                mask.Height=geometry[4]
                mask.CornerRadius=0.12
                fg=node("Background",key.."Fill",-2)
                fg.TopLeftRed,fg.TopLeftGreen,fg.TopLeftBlue=r,g,h
                fg.EffectMask=mask.Mask
            else
                fg=node("TextPlus",key.."Fill",-2)
                fg.Font=q.style.font
                fg.Style=q.style.face
                fg.StyledText=geometry.text
                fg.Size=geometry.size
                fg.Center={geometry.x,geometry.y}
                fg.Red1,fg.Green1,fg.Blue1=r,g,h
            end
            local m=node("Merge",key.."Mix",1)
            m.Background=chain.Output
            m.Foreground=fg.Output
            spline(m,"Blend",{[a-1]=0,[a]=1,[b-1]=1,[b]=0})
            chain=m
            return
        end
        local m=check(comp:FindTool(key.."Mix"),"missing_panel")
        local fg=check(comp:FindTool(key.."Fill"),"missing_fill")
        check(link(m.Background)==chain and link(m.Foreground)==fg.Name,"panel_link")
        check(same(m:GetInput("Blend",a+offset),1) and same(m:GetInput("Blend",b-1+offset),1),"panel_time")
        if row.finish=="type" then
            local span=q.spans[row.segment+1]
            if a>span[1] then check(same(m:GetInput("Blend",a-1+offset),0),"early_card") end
            if b<span[2] then check(same(m:GetInput("Blend",b+offset),0),"late_card") end
            check(fg:GetInput("Font",a+offset)==q.style.font and fg:GetInput("Style",a+offset)==q.style.face,"card_font")
        end
        local t=a+offset
        if shape then
            local mask=check(comp:FindTool(key.."Mask"),"panel_mask")
            check(link(fg.EffectMask)==mask.Name and same(mask:GetInput("Width",t),geometry[3]) and same(mask:GetInput("Height",t),geometry[4]),"panel_shape")
            check(same(fg:GetInput("TopLeftRed",t),r) and same(fg:GetInput("TopLeftGreen",t),g) and same(fg:GetInput("TopLeftBlue",t),h),"panel_color")
        else
            local p=fg:GetInput("Center",t)
            check(fg:GetInput("StyledText",t)==geometry.text and same(fg:GetInput("Size",t),geometry.size) and same(p[1],geometry.x) and same(p[2],geometry.y),"panel_copy")
            check(same(fg:GetInput("Red1",t),r) and same(fg:GetInput("Green1",t),g) and same(fg:GetInput("Blue1",t),h),"panel_ink")
        end
        chain=m.Name
    end
    if row.finish~="type" then
        layer("Paper",true,row.paper,{0.5,0.854,0.84,0.146})
    end
    if not row.finish then
        layer("Rule",true,row.accent,{0.105,0.854,0.009,0.085})
        if row.kind=="compare" then layer("Divider",true,row.accent,{0.51,0.854,0.61,0.0015}) end
    end
    for j,v in ipairs(row.lines) do layer("Line"..j,false,row.ink,v) end
    if not node then out.cards=out.cards+1 end
    return chain
end

-- Stills occupy their actual project duration. Never add on top of unknown clips.
local function images(p,t)
    local write=q.step=="materialize"
    local mp=p:GetMediaPool()
    local origin=t:GetStartFrame()
    if t:GetTrackCount("video")==1 and write then check(t:AddTrack("video"),"add_illustration_track") end
    check(t:GetTrackCount("video")==2 and t:GetIsTrackEnabled("video",2),"illustration_track")
    local ids={}
    local function picture(c,row)
        local media=check(c:GetMediaPoolItem(),"no_image")
        check(c:GetStart()==origin+row.start and c:GetEnd()==origin+row.stop and c:GetClipEnabled(),"still_duration")
        check(c:GetFusionCompCount()==0,"unexpected_image_graph")
        return media
    end
    local clips=t:GetItemListInTrack("video",2)
    check(#clips<=#q.images,"extra_still")
    for i,row in ipairs(q.images) do
        local item=clips[i]
        if not item and write then
            local asset
            for _,v in ipairs(mp:GetRootFolder():GetClipList()) do
                if v:GetClipProperty("File Path")==row.path then
                    check(not asset,"duplicate_image")
                    asset=v
                end
            end
            if not asset then
                local imported=check(mp:ImportMedia({row.path}),"import_image")
                check(#imported==1,"invalid_still")
                asset=imported[1]
            end
            check(asset:GetClipProperty("File Path")==row.path,"import_path")
            local list=check(mp:AppendToTimeline({{mediaPoolItem=asset,mediaType=1,trackIndex=2,startFrame=0,endFrame=row.stop-row.start,recordFrame=origin+row.start}}),"append_image")
            item=check(list[1],"missing_image")
        end
        local media=picture(check(item,"still_missing"),row)
        table.insert(ids,identity(item))
        table.insert(ids,identity(media))
        local expected=row.path
        if q.replaceImage and q.revised then
            expected=q.replaceImage
            if q.step=="bypass" and media:GetClipProperty("File Path")==row.path then
                check(q.imageIdentity==table.concat(ids,",") and #q.images==1,"stale_image")
                check(media:ReplaceClip(q.replaceImage),"replace_image")
                media=picture(item,row)
            end
        end
        check(media:GetClipProperty("File Path")==expected,"wrong_image")
    end
    check(#t:GetItemListInTrack("video",2)==#q.images and t:GetEndFrame()==origin+out.frames,"still_end")
    out.pictures=table.concat(ids,",")
end
