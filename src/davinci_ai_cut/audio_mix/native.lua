local function sound(p,t)
    local write=q.step=="mix"
    local pool=p:GetMediaPool()
    local origin=t:GetStartFrame()
    local ids={}
    for track=2,q.sound[#q.sound].track do
        if t:GetTrackCount("audio")<track and write then check(t:AddTrack("audio","stereo"),"add_audio") end
        check(t:GetIsTrackEnabled("audio",track),"audio_disabled")
        local items=t:GetItemListInTrack("audio",track)
        local j=0
        for _,row in ipairs(q.sound) do
            if row.track==track then
                j=j+1
                local c=items[j]
                if write and not c then
                    local asset
                    for _,m in ipairs(pool:GetRootFolder():GetClipList()) do
                        if m:GetClipProperty("File Path")==row.path then
                            check(not asset,"ambiguous_audio")
                            asset=m
                        end
                    end
                    if not asset then
                        local result=check(pool:ImportMedia({row.path}),"import_audio")
                        check(#result==1,"import_count")
                        asset=result[1]
                    end
                    check(asset:GetClipProperty("File Path")==row.path,"audio_path")
                    local result=check(pool:AppendToTimeline({{mediaPoolItem=asset,mediaType=2,trackIndex=track,startFrame=row.offset,endFrame=row.offset+row.stop-row.start,recordFrame=origin+row.start}}),"append_audio")
                    c=check(result[1],"missing_audio")
                end
                check(c and c:GetClipEnabled(),"missing_layer")
                local m=c:GetMediaPoolItem()
                check(m and m:GetClipProperty("File Path")==row.path,"sound_source")
                check(c:GetStart()==origin+row.start and c:GetEnd()==origin+row.stop and c:GetLeftOffset()==row.offset,"sound_range_"..j.."_"..c:GetStart().."_"..c:GetEnd().."_"..c:GetLeftOffset())
                if write and same(c:GetProperties().AudioVolume,0) then
                    check(c:SetProperties({AudioVolume=row.gain}),"set_gain")
                end
                check(same(c:GetProperties().AudioVolume,row.gain),"gain")
                table.insert(ids,identity(c))
                table.insert(ids,identity(m))
            end
        end
        check(#t:GetItemListInTrack("audio",track)==j,"unknown_audio")
    end
    out.audio=table.concat(ids,",")
    check(not q.audioIdentity or q.audioIdentity==out.audio,"stale_audio")
    check(t:GetEndFrame()==origin+out.frames,"audio_duration")
    if q.step=="attenuate" then
        check(q.project=="DAC_"..q.run.."_restore" and q.uid and q.original and q.uid~=q.original and q.audioIdentity==out.audio,"copy_only")
        local items=t:GetItemListInTrack("audio",2)
        check(#items>0,"no_bed")
        for i,c in ipairs(items) do
            local row=q.sound[i]
            check(row.track==2 and same(c:GetProperties().AudioVolume,row.gain) and row.gain>=-54,"unexpected_gain")
        end
        for i,c in ipairs(items) do
            local gain=q.sound[i].gain-6
            check(c:SetProperties({AudioVolume=gain}) and same(c:GetProperties().AudioVolume,gain),"a2_edit")
            out.partial="gain"
        end
        out.attenuated=#items
    end
end
