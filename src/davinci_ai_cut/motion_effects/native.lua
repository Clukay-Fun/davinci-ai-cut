-- A paired dip uses only existing frames from each side of a retained cut.
local function motionLayer(op,node,comp,chain,offset,spline)
    local prefix="Motion"..q.run:sub(1,8)..op.kind.."F"..op.start
    local function source(pin) return pin:GetConnectedOutput():GetTool().Name end
    local function animate(n,field,keys)
        if node then
            local values={}
            for _,key in ipairs(keys) do values[key[1]]=key[2] end
            spline(n,field,values)
        else
            for _,key in ipairs(keys) do
                check(same(n:GetInput(field,key[1]+offset),key[2]),"motion_keys_"..field)
            end
        end
    end
    local function layer(rule,hex)
        local key=prefix..(rule and "Line" or "Wash")
        local function tool(kind,suffix,pos)
            if node then return node(kind,key..suffix,pos) end
            return check(comp:FindTool(key..suffix),"missing_"..suffix)
        end
        local paint=tool("Background","Paint",-2)
        local mix=tool("Merge","Blend",1)
        local r,g,b=tonumber(hex:sub(2,3),16)/255,tonumber(hex:sub(4,5),16)/255,tonumber(hex:sub(6,7),16)/255
        if node then
            paint.TopLeftRed,paint.TopLeftGreen,paint.TopLeftBlue=r,g,b
            mix.Background=chain.Output
            mix.Foreground=paint.Output
        else
            check(source(mix.Background)==chain and source(mix.Foreground)==paint.Name,"motion_order")
            check(same(paint:GetInput("TopLeftRed"),r) and same(paint:GetInput("TopLeftGreen"),g) and same(paint:GetInput("TopLeftBlue"),b),"motion_color")
        end
        if rule then
            local mask=tool("RectangleMask","Reveal",-4)
            local y=op.kind=="outro" and 0.115 or 0.792
            if node then
                mask.Center={0.5,y}
                mask.Height=0.006
                paint.EffectMask=mask.Mask
            else
                check(source(paint.EffectMask)==mask.Name and same(mask:GetInput("Center")[2],y) and same(mask:GetInput("Height"),0.006),"motion_mask")
            end
            animate(mask,"Width",op.width)
        end
        animate(mix,"Blend",op.keys)
        if node then chain=mix else chain=mix.Name end
    end
    if op.kind~="underline" then layer(false,op.color) end
    if op.kind~="dip" then layer(true,op.kind=="outro" and q.style.accent or op.color) end
    if not node then out.motion=out.motion+1 end
    return chain
end
