-- Archive: caption text masked with equal-length glyphs except the amount.
-- Independent Fusion test only. Clip starts at timeline frame 13 (30 fps).
-- Source: 20261216_portrait_v2.srt cues 1..5 and aligned token onsets.
-- The caller owns project lifecycle, composition lock and error handling.
return function(comp, log, revision)
    local spec = {
        family="Source Han Serif SC", face="Bold", size=0.071, y=0.247,
        accent={1,0.69,0.145}, alternate={0.16,0.95,0.84},
        timelineStart=13, frameCount=311,
        -- Half-open spans. First line, source tokens 0..7. Amount, tokens 8..11.
        lead={18,25,30,38,47,59,65,70}, money={79,83,88,93},
        cues={
            {18,115,"字字字字字字字字","30万元","字字字"},
            {120,148,"字字字字字字"},
            {158,209,"字字字字字\n字字字字字"},
            {209,243,"字字字字字字字"},
            {250,324,"字字字字字字\n字字字字字字"}
        }
    }
    local a=comp:GetAttrs()
    local base=tonumber(a.COMPN_GlobalStart) or 0
    local rs,re=tonumber(a.COMPN_RenderStart),tonumber(a.COMPN_RenderEnd)
    if rs and re and re-rs+1==spec.frameCount then base=rs end
    local function cf(f) return base+f-spec.timelineStart end
    log("TXT GlobalStart="..tostring(a.COMPN_GlobalStart).." RenderStart="..tostring(rs)..
        " RenderEnd="..tostring(re).." effectiveStart="..base.." first="..cf(18))
    local function read(t, id, f) return tostring(t:GetInput(id,cf(f))) end
    local function keys(t, id)
        local result={}
        local spline=t[id]:GetConnectedOutput():GetTool()
        for k,v in pairs(spline:GetKeyFrames()) do
            result[#result+1]={k,v[1]}
        end
        table.sort(result,function(a,b) return a[1]<b[1] end)
        local values={}
        for _,p in ipairs(result) do values[#values+1]=p[1].."="..tostring(p[2]) end
        log("TXT keys "..t.Name.."."..id.." "..table.concat(values,","))
    end
    local function color(t,rgb)
        t.Red1=rgb[1]
        t.Green1=rgb[2]
        t.Blue1=rgb[3]
    end
    local function inspect()
        local keyword=assert(comp:FindTool("VCAmount"),"missing VCAmount")
        log("TXT amount="..read(keyword,"StyledText",104).." font="..read(keyword,"Font",104)..
            " style="..read(keyword,"Style",104).." size="..read(keyword,"Size",104)..
            " rgb="..read(keyword,"Red1",104)..","..read(keyword,"Green1",104)..","..read(keyword,"Blue1",104))
        for _,pair in ipairs({{"VCLead","End"},{"VCAmount","End"},{"VCAmount","Size"},
                              {"VCPlateMask","Width"},{"VCLeadMix","Blend"},{"VCCue5Mix","Blend"}}) do
            local ok,err=pcall(keys,comp:FindTool(pair[1]),pair[2])
            if not ok then log("TXT keys failed "..pair[1].." "..tostring(err)) end
        end
        for _,e in ipairs({{"VCLeadMix",18,115},{"VCCue2Mix",120,148},{"VCCue3Mix",158,209},
                            {"VCCue4Mix",209,243},{"VCCue5Mix",250,324}}) do
            local m=comp:FindTool(e[1])
            log("TXT gate "..e[1].." timeline=["..e[2]..","..e[3]..") edge samples="..
                read(m,"Blend",e[2]-1)..","..read(m,"Blend",e[2])..","..
                read(m,"Blend",e[3]-1)..","..read(m,"Blend",e[3]))
        end
    end
    if revision then
        inspect()
        if revision~="read" then
            color(comp:FindTool("VCAmount"),spec.alternate)
            log("TXT only changed VCAmount fill")
            inspect()
        end
        return true
    end
    assert(not comp:FindTool("VCLead"),"already built, use revision mode")
    local out=assert(comp:FindTool("MediaOut1"),"MediaOut1 required")
    local upstream=out.Input:GetConnectedOutput()
    if not upstream then upstream=assert(comp:FindTool("MediaIn1"),"MediaIn1 required").Output end
    local function new(id,name,x,y)
        comp:SetActiveTool()
        local t=assert(comp:AddTool(id,false,x,y,false,false),"create "..id)
        t:SetAttrs({TOOLS_Name=name,TOOLB_NameSet=true})
        return t
    end
    -- Flat handles keep holds constant without interpolating between adjacent cues.
    local function curve(t,id,points)
        local k={}
        for i,p in ipairs(points) do
            local key={p[2]}
            if i>1 then key.LH={(points[i-1][1]-p[1])/3,0} end
            if points[i+1] then key.RH={(points[i+1][1]-p[1])/3,0} end
            k[cf(p[1])]=key
        end
        t[id]=comp:BezierSpline()
        local spline=t[id]:GetConnectedOutput():GetTool()
        spline:SetKeyFrames(k,true)
    end
    local col=0
    local function layer(fg,name,first,stop)
        local m=new("Merge",name.."Mix",col,1)
        m.Background=upstream
        m.Foreground=fg.Output
        if first then
            curve(m,"Blend",{{first-1,0},{first,1},{stop-1,1},{stop,0}})
        end
        upstream=m.Output
        col=col+2
        return m
    end
    local mask=new("RectangleMask","VCPlateMask",col,-3)
    mask.Center={0.5,spec.y}
    mask.Height=0.133
    mask.CornerRadius=0.22
    curve(mask,"Width",{{18,0.22},{25,0.76},{33,0.72},{115,0.72},{120,0.57},{148,0.57},
                        {158,0.53},{208,0.53},{215,0.64},{243,0.64},{250,0.58},{323,0.58}})
    local bg=new("Background","VCPlate",col,-1)
    bg.TopLeftRed=0.02
    bg.TopLeftGreen=0.036
    bg.TopLeftBlue=0.067
    bg.TopLeftAlpha=0.76
    bg.EffectMask=mask.Mask
    local plate=layer(bg,"VCPlate")
    curve(plate,"Blend",{{17,0},{18,0.35},{25,1},{112,1},{115,0},{119,0},{120,1},
                        {147,1},{148,0},{157,0},{158,1},{242,1},{243,0},{249,0},{250,1},{323,1},{324,0}})
    local function title(name,text,x,y,size,start,stop,rgb)
        local t=new("TextPlus",name,col,-1)
        t.Font=spec.family
        t.Style=spec.face
        t.StyledText=text
        t.Size=size
        t.Center={x,y}
        t.Enabled2=1
        t.Red2=0.015
        t.Green2=0.02
        t.Blue2=0.04
        t.Thickness2=0.021
        t.Enabled3=1
        t.SoftnessX3=3
        t.SoftnessY3=3
        if rgb then color(t,rgb) end
        layer(t,name,start,stop)
        return t
    end
    local function writeOn(t,onsets)
        local points={}
        for i,f in ipairs(onsets) do
            points[#points+1]={f-1,(i-1)/#onsets}
            points[#points+1]={f,i/#onsets}
        end
        curve(t,"End",points)
    end
    local intro=spec.cues[1]
    local lead=title("VCLead",intro[3],0.50,spec.y+0.025,spec.size,intro[1],intro[2])
    writeOn(lead,spec.lead)
    local scale={{79,0.071},{84,0.093},{91,0.084}}
    local baseText=title("VCAmountBase",intro[4],0.375,spec.y-0.024,0.084,79,intro[2])
    curve(baseText,"Size",scale)
    local amount=title("VCAmount",intro[4],0.375,spec.y-0.024,0.084,79,intro[2],spec.accent)
    curve(amount,"Size",scale)
    writeOn(amount,spec.money)
    title("VCTail",intro[5],0.657,spec.y-0.024,spec.size,79,intro[2])
    for i=2,#spec.cues do
        local cue=spec.cues[i]
        title("VCCue"..i,cue[3],0.5,spec.y,spec.size,cue[1],cue[2])
    end
    out.Input=upstream
    log("TXT output="..tostring(out.Input:GetConnectedOutput():GetTool().Name))
    inspect()
    return true
end
