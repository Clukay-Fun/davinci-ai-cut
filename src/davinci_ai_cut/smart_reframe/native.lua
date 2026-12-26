-- Named Transform nodes on the source side of every overlay.
local function moveLayer(m,node,comp,chain,offset,spline)
    local id="Push"..q.run:sub(1,8).."F"..m.start
    if node then
        local n=node("Transform",id,1)
        n.Input=chain.Output
        n.Pivot=m.pivot
        n.Center={0.5,0.5}
        local keys={}
        for _,p in ipairs(m.keys) do keys[p[1]]=p[2] end
        spline(n,"Size",keys)
        return n
    end
    local n=check(comp:FindTool(id),"missing_reframe")
    check(n.Input:GetConnectedOutput():GetTool().Name==chain,"wrong_reframe_input")
    for _,p in ipairs(m.keys) do
        local f=p[1]+offset
        check(same(n:GetInput("Size",f),p[2]),"wrong_scale")
        for _,field in ipairs({"Pivot","Center"}) do
            local v=n:GetInput(field,f)
            local expected=field=="Pivot" and m.pivot or {0.5,0.5}
            check(same(v[1],expected[1]) and same(v[2],expected[2]),"wrong_anchor")
        end
    end
    out.moves=out.moves+1
    return n.Name
end
