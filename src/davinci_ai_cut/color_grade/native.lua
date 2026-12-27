-- Only the fresh, neutral first Color node in each approved clip may be claimed.
local function colors(t)
    local apply=q.step=="apply" or q.step=="materialize"
    local clips=t:GetItemListInTrack("video",1)
    local function triple(a)
        return string.format("%.6f %.6f %.6f",a[1],a[2],a[3])
    end
    local function cdl(v)
        return {NodeIndex=1, Slope=triple(v.slope), Offset=triple(v.offset), Power=triple(v.power), Saturation=v.saturation}
    end
    local function equal(a,b)
        return a.Slope==b.Slope and a.Offset==b.Offset and a.Power==b.Power and same(a.Saturation,b.Saturation)
    end
    local function read(item)
        local g=check(item:GetNodeGraph(),"color_graph")
        check(g:GetNumNodes()==1 and (q.captions or item:GetFusionCompCount()==0),"foreign_graph")
        local actual=check(item:GetCDL(1),"no_cdl")
        return g,g:GetNodeLabel(1) or "",g:GetNodeEnabled(1),actual
    end
    for _,decision in ipairs(q.colors) do
        local g,label,enabled,actual=read(clips[decision.index])
        local neutral=same(actual.Saturation,1) and table.concat({actual.Slope,actual.Offset,actual.Power},"|")==q.balance
        if apply then
            check(enabled and ((label=="" and neutral) or (label==decision.label and (neutral or equal(actual,cdl(decision))))),"occupied_color")
        else
            check(label==decision.label and equal(actual,cdl(decision)),"color_modified")
            if q.visualOff then
                check(enabled==(q.visualFrom~="grade") or ((q.job or q.reconcile) and enabled==q.enabled),"unexpected_color_state")
            else
                check(q.step=="bypass" or enabled==q.enabled,"color_status")
            end
        end
    end
    if q.preflight then return end
    local result={}
    for _,decision in ipairs(q.colors) do
        local item=clips[decision.index]
        local g,label,enabled,actual=read(item)
        local goal=cdl(decision)
        if apply then
            if label=="" then
                check(g:SetNodeLabel(1,decision.label),"name_grade")
                out.partial="named"
            end
            if not equal(actual,goal) then
                check(item:SetCDL(goal),"write_grade")
                out.partial="cdl"
            end
        elseif q.visualOff and enabled~=q.enabled then
            check(not q.job and g:SetNodeEnabled(1,q.enabled),"toggle_current_grade")
            out.partial="grade_toggle"
        elseif q.step=="bypass" and not q.enabled and enabled then
            check(g:SetNodeEnabled(1,false),"disable_grade")
        end
        g,label,enabled,actual=read(item)
        check(label==decision.label and enabled==q.enabled and equal(actual,goal),"color_readback")
        table.insert(result,table.concat({identity(item),label,tostring(enabled),actual.Slope,actual.Offset,actual.Power,tostring(actual.Saturation)},"|"))
    end
    out.colors=table.concat(result,";")
end
