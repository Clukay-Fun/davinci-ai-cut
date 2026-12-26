-- Acceptance only. Never accept arbitrary replacement copy or new key times.
local function testLayout(t)
    check(q.project=="DAC_"..q.run.."_restore" and q.uid and q.original and q.uid~=q.original and q.timeline==identity(t),"copy_only")
    check(q.cards and q.moves and q.captions and not q.sound and not q.images and not q.motion and not q.portraits,"trial_scope")
    local v=q.trial
    local card=q.cards[v.card]
    local line=card.lines[v.line]
    local move=q.moves[v.move]
    check(card.segment==move.segment and card["end"]<=move.start and #move.keys==#v.keys,"trial_targets")
    local ok=false
    for _,c in ipairs(q.captions) do
        if c.cue==line.cue then
            local body=""
            for _,layer in ipairs(c.layers) do body=body..layer.text end
            ok=#v.text>#line.text and v.text:sub(-#line.text)==line.text and body:find(v.text,1,true)
        end
    end
    check(ok,"trial_quote")
    local item=t:GetItemListInTrack("video",1)[card.segment+1]
    local comp=check(item:GetFusionCompByIndex(1),"trial_comp")
    local offset=comp:GetAttrs().COMPN_RenderStart-q.spans[card.segment+1][1]
    local id=q.run:sub(1,8)
    local title=check(comp:FindTool("Card"..id.."N"..card.index.."Line"..v.line.."Fill"),"trial_title")
    local push=check(comp:FindTool("Push"..id.."F"..move.start),"trial_move")
    local spline=check(push.Size:GetConnectedOutput():GetTool(),"trial_spline")
    check(title:GetInput("StyledText",card.start+offset)==line.text and not title.StyledText:GetConnectedOutput(),"trial_original")
    local stored=check(spline:GetKeyFrames(),"trial_keyframes")
    local keys={}
    for i,point in ipairs(v.keys) do
        local value=point[2]
        check(point[1]==move.keys[i][1] and value>=1 and value<=1.35,"trial_key")
        if i==1 or i==#v.keys then check(value==1,"trial_endpoint") end
        local f=point[1]+offset
        check(stored[f] and same(stored[f][1],move.keys[i][2]),"trial_curve_changed")
        keys[f]={value,Flags={Linear=true}}
    end
    for f in pairs(stored) do check(keys[f],"trial_foreign_key") end
    title.StyledText=v.text
    out.partial="title"
    spline:SetKeyFrames(keys,true)
    out.partial="titleAndScale"
    line.text=v.text
    move.keys=v.keys
    captions(t)
    out.trial=title.Name..","..push.Name
end
