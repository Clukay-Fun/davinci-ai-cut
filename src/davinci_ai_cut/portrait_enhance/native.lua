-- Screen-space masks follow the accepted face track. No geometric face edits.
local function portraitLayer(op,node,comp,chain,offset,spline)
    local id="Skin"..q.run:sub(1,8)..op.kind.."F"..op.start
    local a,b=op.start,op["end"]
    local region={{0,0.04,0.84,0.93}}
    local calibrated=op.kind=="light" and q.skinFit
    local feather=calibrated and 0.027 or 0.014
    if calibrated then
        -- Forehead, cheekbones and chin; leave eyes and glasses out of the
        -- warm-cast correction. This is a soft mask, not face reshaping.
        region={{0,0.49,0.73,0.36},{-0.29,-0.12,0.29,0.25},{0.29,-0.12,0.29,0.25},{0,-0.389,0.35,0.13}}
    end
    if op.kind~="light" then
        region={{0,0.46,0.51,0.22},{-0.27,-0.14,0.19,0.16},{0.27,-0.14,0.19,0.16}}
    end
    local function point(key,r)
        return key[2]+key[4]*r[1],key[3]+key[5]*r[2]
    end
    local function link(input)
        return input:GetConnectedOutput():GetTool().Name
    end
    local source=node and chain.Name or chain
    local mask
    for j,r in ipairs(region) do
        local nm=id.."Mask"..j
        local w,h=op.width*r[3],op.height*r[4]
        if node then
            local nextMask=node("EllipseMask",nm,-2-j)
            nextMask.Width=w
            nextMask.Height=h
            nextMask.SoftEdge=feather
            if mask then nextMask.EffectMask=mask.Mask end
            mask=nextMask
            mask.Center=comp:XYPath()
            local path=mask.Center:GetConnectedOutput():GetTool()
            local xs,ys={},{}
            for _,key in ipairs(op.keys) do xs[key[1]],ys[key[1]]=point(key,r) end
            xs[a-1],ys[a-1]=point(op.keys[1],r)
            spline(path,"X",xs)
            spline(path,"Y",ys)
        else
            local nextMask=check(comp:FindTool(nm),"missing_skin_mask")
            if mask then check(link(nextMask.EffectMask)==mask.Name,"skin_mask_chain") end
            mask=nextMask
            check(same(mask:GetInput("Width"),w) and same(mask:GetInput("Height"),h) and same(mask:GetInput("SoftEdge"),feather),"mask_shape")
            if q.step=="apply" and q.reconcile then
                local path=mask.Center:GetConnectedOutput():GetTool()
                local x,y=point(op.keys[1],r)
                for axis,value in pairs({X=x,Y=y}) do
                    local curve=path[axis]:GetConnectedOutput():GetTool()
                    local stored=curve:GetKeyFrames()
                    if stored[a+offset]==nil then
                        for idx,key in ipairs(op.keys) do
                            if idx>1 then
                                local u,v=point(key,r)
                                local actual=stored[key[1]+offset]
                                check(actual and same(actual[1],axis=="X" and u or v),"track_conflict")
                            end
                        end
                        stored[a+offset-1]={value,Flags={Linear=true}}
                        stored[a+offset]={value,Flags={Linear=true}}
                        curve:SetKeyFrames(stored,true)
                    end
                end
            end
            local path=mask.Center:GetConnectedOutput():GetTool()
            local xs=path.X:GetConnectedOutput():GetTool():GetKeyFrames()
            local ys=path.Y:GetConnectedOutput():GetTool():GetKeyFrames()
            for _,k in ipairs(op.keys) do
                local f=k[1]+offset
                local x,y=point(k,r)
                check(xs[f] and ys[f] and same(xs[f][1],x) and same(ys[f][1],y),"mask_keys_"..j.."_"..k[1])
                if q.step~="apply" then
                    local p=mask:GetInput("Center",f)
                    check(p and same(p[1],x) and same(p[2],y),"mask_track_"..j.."_"..k[1])
                end
            end
        end
    end
    local parameter=op.kind=="light" and "Gain" or "XBlurSize"
    local value=op.kind=="light" and 1.09 or (op.kind=="tone" and 6.5 or 1.9)
    if q.currentFit then
        check((op.kind=="light" and op.value>1 and op.value<=1.28 and op.mix<=0.55) or
            (op.kind=="tone" and op.value>=5 and op.value<=10 and op.mix<=0.55) or
            (op.kind=="soften" and op.value>=1.4 and op.value<=3.4 and op.mix<=0.28),"fit_range")
        parameter,value=op.kind=="light" and "Gamma" or "XBlurSize",op.value
    end
    local lift=not q.currentFit and q.crop and op.kind=="light"
    if lift then parameter,value="Gamma",1.32 end
    local mode=op.kind=="tone" and "Color" or "Normal"
    if node then
        local effect=node(op.kind=="light" and "BrightnessContrast" or "Blur",id.."Effect",-2)
        if calibrated then
            local red=node("BrightnessContrast",id.."RedLight",-8)
            red.Input=chain.Output
            red.Gamma=1.08
            red.Green=0
            red.Blue=0
            effect.Input=red.Output
        else
            effect.Input=chain.Output
        end
        effect[parameter]=value
        if lift then effect.Red=0 end
        local mix=node("Merge",id.."Mix",-1)
        mix.Background=chain.Output
        mix.Foreground=effect.Output
        mix.EffectMask=mask.Mask
        mix.ApplyMode=mode
        mix.Blend=op.mix
        local gate=node("Merge",id.."Gate",1)
        gate.Background=chain.Output
        gate.Foreground=mix.Output
        local ease=math.min(4,math.floor((b-a-1)/3))
        spline(gate,"Blend",{[a]=0,[a+ease]=1,[b-1-ease]=1,[b-1]=0})
        return gate
    end
    local effect=check(comp:FindTool(id.."Effect"),"missing_skin_filter")
    local mix=check(comp:FindTool(id.."Mix"),"missing_skin_mix")
    local gate=check(comp:FindTool(id.."Gate"),"missing_skin_gate")
    if lift then check(same(effect:GetInput("Red"),0) and same(effect:GetInput("Green"),1) and same(effect:GetInput("Blue"),1),"skin_channels") end
    local prior=source
    if calibrated then
        local red=check(comp:FindTool(id.."RedLight"),"missing_red_lift")
        check(link(red.Input)==source and same(red:GetInput("Gamma"),1.08) and same(red:GetInput("Red"),1) and same(red:GetInput("Green"),0) and same(red:GetInput("Blue"),0),"red_lift")
        prior=red.Name
    end
    check(link(effect.Input)==prior and same(effect:GetInput(parameter),value),"skin_filter")
    check(link(mix.Background)==source and link(mix.Foreground)==effect.Name and link(mix.EffectMask)==mask.Name,"skin_mix")
    check(mix:GetInput("ApplyMode")==mode,"skin_mode")
    check(link(gate.Background)==source and link(gate.Foreground)==mix.Name,"skin_gate")
    check(same(gate:GetInput("Blend",a+offset),0) and same(gate:GetInput("Blend",b-1+offset),0) and same(gate:GetInput("Blend",math.floor((a+b)/2)+offset),1),"skin_range")
    if q.testPortrait and q.step=="bypass" and same(mix:GetInput("Blend"),op.mix) then
        mix.Blend=0
    end
    local expected=(q.testPortrait and q.revised or q.visualOff==op.kind) and 0 or op.mix
    if q.visualOff then
        local previous=q.visualFrom==op.kind and 0 or op.mix
        local actual=mix:GetInput("Blend")
        check(same(actual,previous) or ((q.job or q.reconcile) and same(actual,expected)),"unexpected_skin_state")
        if not q.preflight and not same(actual,expected) then
            check(not q.job,"changed_during_render")
            mix.Blend=expected
            out.partial="skin_toggle"
        end
    end
    if not q.preflight then check(same(mix:GetInput("Blend"),expected),"skin_strength") end
    out.portraits=out.portraits+1
    return gate.Name
end
