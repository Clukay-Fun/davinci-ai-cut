"use strict";
const $=id=>document.getElementById(id), D=JSON.parse($('payload').textContent);
const main=$('main'), second=$('second'), audio=$('audio'), other=$('other'), panel=$('panel');
const tabs=[...document.querySelectorAll('nav button')], notes=[];
const node=(parent,type,text,cls)=>{
  const el=document.createElement(type);
  if(cls) el.className=cls;
  if(text!==undefined) el.textContent=text;
  parent.append(el);
  return el;
};
function link(parent,title,url) {
  const a=node(parent,'a',title);
  a.href=url; a.target='_blank'; a.rel='noopener';
}
function stamp(n) {
  if(n==null) return '已剪除';
  const ms=Math.round(n*1000);
  return String(Math.floor(ms/60000)).padStart(2,'0')+':'+
    String(Math.floor(ms/1000)%60).padStart(2,'0')+'.'+String(ms%1000).padStart(3,'0');
}
function mapped(t,reverse=false) {
  const i=reverse?2:0, row=D.ranges.find(r=>t>=r[i] && t<r[i+1]);
  if(!row) return null;
  const result=row[2-i]+(t-row[i]);
  return reverse && result>=D.frames/D.fps ? null : result;
}
let idx=0, tab=0, filter='全部', comparing=false, listening=false, entries=[];
const movie=()=>D.movies[idx], player=()=>listening?audio:main;
const source=()=>movie().kind==='source';
const edited=()=>source()?mapped(player().currentTime,true):player().currentTime;
const resume=v=>v.play().catch(err=>{if(err.name!=='AbortError') $('error').textContent='请用播放控件启动，或直接打开文件。';});
function sync(force=false) {
  if(!comparing) return;
  if(force || Math.abs(second.currentTime-main.currentTime)>.12) second.currentTime=main.currentTime;
  second.playbackRate=main.playbackRate;
  if(main.paused) second.pause();
  else if(second.paused && second.readyState>=2) resume(second);
}
function update() {
  const t=player().currentTime, edit=edited();
  $('position').textContent=stamp(t);
  $('duration').textContent='/ '+(Number.isFinite(player().duration)?stamp(player().duration):'—');
  $('source').textContent=source()?'剪后 '+stamp(edit):'原片 '+stamp(mapped(t));
  $('progress').style.width=(100*t/player().duration||0)+'%';
  for(const [el,start,end] of entries) el.classList.toggle('current',edit!=null && start<=edit && edit<end);
  sync();
}
function seek(time) {
  const v=player();
  v.currentTime=Math.max(0,Math.min(time,Number.isFinite(v.duration)?v.duration:Infinity));
  update(); sync(true);
}
function jump(time) {
  player().pause();
  if(source()) select(0,time); else seek(time);
}
function split(on) {
  comparing=on;
  second.hidden=other.hidden=!on;
  $('compare').classList.toggle('active',on);
  if(!on) {second.pause();return;}
  other.replaceChildren();
  D.movies.forEach((v,n)=>{
    if(n!==idx && v.kind!=='source') node(other,'option',v.label).value=n;
  });
  other.onchange();
}
other.onchange=()=>{
  second.src=D.movies[Number(other.value)].url;
  second.muted=true;
  sync(true);
};
function select(n,at,listen=listening) {
  if(tab===3 && n!==idx && $('message').value.trim()) {
    $('error').textContent='请先添加或清空正在填写的记录，再切换版本。';return;
  }
  const next=D.movies[n], play=!player().paused;
  const edit=edited();
  let time=at ?? (next.kind==='source'?(source()?player().currentTime:mapped(edit)):edit);
  $('error').textContent='';
  if(time==null) {
    time=D.ranges.find(row=>row[2]>player().currentTime)?.[0]??(D.frames-1)/D.fps;
    $('error').textContent='该位置已剪除或超出成片，已定位到最近的后续剪口或末帧。';
  }
  const together=comparing && next.kind!=='source' && !listen;
  split(false); player().pause(); listening=listen; idx=n;
  audio.hidden=!listen; main.hidden=listen;
  $('compare').disabled=source()||listen;
  $('sound').textContent=listen?'回到视频':'仅听音频';
  $('label').textContent=next.label;
  $('stamp').textContent=next.label;
  $('open').href=next.url;
  const v=player();
  if(v.src!==next.url) v.src=next.url;
  seek(time);
  if(together) split(true);
  if(play) resume(v);
  document.querySelectorAll('#versions button').forEach((b,i)=>b.classList.toggle('active',i===idx));
  $('links').replaceChildren();
  for(const [k,url] of Object.entries(next.links||D.links)) link($('links'),k,url);
  if(next.proof) link($('links'),'当前版本证据',next.proof);
  $('track').hidden=source();
  show(tab);
}
function item(title,group,time,comment='',end,fn) {
  const row=node(panel,'button',undefined,'item');
  node(row,'time',stamp(time)); row.append(group); node(row,'b',title);
  if(comment) node(row,'small',comment);
  row.onclick=fn||(()=>jump(time));
  entries.push([row,time,end||time+1/D.fps]);
}
function block(title,detail) {
  node(panel,'b',title);
  node(panel,'p',typeof detail==='string'?detail:JSON.stringify(detail));
}
function show(n) {
  tab=n; entries=[];
  tabs.forEach((b,i)=>b.classList.toggle('active',i===n));
  panel.replaceChildren(); panel.hidden=n===3; $('feedback').hidden=n!==3;
  $('panel').parentElement.scrollTop=0;
  const v=movie(), report=D.review;
  if(n===3) {
    $('time').value=player().currentTime.toFixed(3);
    return;
  }
  if(n===0) {
    const filters=node(panel,'div',undefined,'filters');
    for(const name of ['全部','剪口','主题','字幕','构图','调色','人像','图卡','动效','混音']) {
      const b=node(filters,'button',name,name===filter?'active':'');
      b.onclick=()=>{filter=name;show(0);};
    }
    if(['rough','source','copy'].includes(v.kind))
      node(panel,'p',v.kind==='copy'?'仅列副本修改项及共用剪口。其余报告属于原交付。':'下列为精剪记录，点击回到精剪时间。');
    const events=[...(v.events||D.events)];
    D.ranges.slice(1).forEach(([t,,after],i)=>{
      const before=D.ranges[i][3];
      events.push({group:'剪口',title:'原片 '+stamp(before)+' → '+stamp(after),start:t*D.fps,before,after});
    });
    for(const row of events.sort((a,b)=>a.start-b.start)) {
      if(filter!=='全部' && row.group!==filter) continue;
      const info=Object.entries(row.detail||{}).map(([k,val])=>k==='keys'?
        '峰值 ×'+Math.max(...val.map(p=>p[1])):k+' '+val).join(' · ');
      item(row.title,row.group,row.start/D.fps,[row.reason,info].filter(Boolean).join('\n'),row.end/D.fps);
      if(row.before!=null) {
        const bar=node(panel,'div',undefined,'filters');
        for(const [label,t] of [['剪前原片',Math.max(0,row.before-1/D.fps)],['剪后原片',row.after]]) {
          node(bar,'button',label).onclick=()=>{player().pause();select(D.movies.findIndex(m=>m.kind==='source'),t);};
        }
      }
    }
    if(!entries.length) block('未执行或未记录','当前版本没有此类可核实的操作。');
    update();
  } else if(n===1) {
    const art=v.design||(!v.events && D.design);
    const critique=v.aesthetics||(!v.events && D.aesthetics);
    if(art) {
      block('全片主题',art.theme);
      block('观众与方向',art.audience+' · '+art.direction);
      block('标题',art.title_strategy);
      block('层级与留白',art.hierarchy+' '+art.composition);
      block('信息与动效',art.card_strategy+' '+art.motion);
      block('取舍与手机读感',art.exclusions+' '+art.phone);
    }
    if(critique) {
      node(panel,'h2','独立审美 · '+critique.judgment);
      for(const [id,title] of Object.entries({finish:'质感',template:'模板感',duplication:'信息重复',hierarchy:'层级',harmony:'标题与字幕',consistency:'风格一致性',information:'信息增量',rhythm:'动态节奏',mobile:'手机读感'})) block(title,critique[id]);
    }
    if(v.review) block(v.label+' · 独立意见',v.review);
    if(v.director) block('候选导演',v.director.purpose);
    if(v.events) node(panel,'h2','以下为原交付 · '+D.cut);
    block('导演意图',D.director.purpose);block('取舍与省略',D.director.omissions);
    block('独立审片 · '+report.verdict,report.observation);
    for(const f of report.findings)
      item(f.observation,f.id,f.frame/D.fps,f.suggestion,undefined,()=>select(0,f.frame/D.fps));
    block('未覆盖',report.unseen);
    for(const h of D.history) {
      block('修订 '+h.version+' · '+h.action,h.reason||{patch:h.patch,ranges:h.ranges,comparison:h.comparison});
    }
    for(const row of D.degraded) block('降级或未采用',row);
  } else {
    block('原交付 · 实机已渲染',D.project+' · '+D.frames+' 帧。人工介入记录 '+JSON.stringify(D.interventions));
    block('自动检查 · 抽样覆盖','参考文案来源 '+D.script+'。原生写入、解码与人工验收分开记录。');
    for(const [key,label] of Object.entries({face_detection:'人脸定位',face_overlap:'遮挡',subtitle_safe_area:'字幕安全区',subtitle_truncation:'文字截断'})) {
      const c=report.coverage[key];
      if(!c) continue;
      block(label+' · '+c.checked_cues+' / '+c.total_cues,c.limitation||c.status);
      for(const u of c.unverified_cues||[]) {
        const [a,b]=String(u.start).split('/').map(Number);
        item('第 '+u.cue_index+' 条待核',label,a/(b||1),u.reason);
      }
    }
    for(const issue of D.issues) item(issue.title,'自动提示',issue.start,issue.reason);
    if(D.warnings.length) block('文案及执行提示',D.warnings);
    block('人工验收 · 待确认',D.pending.join('、'));
    block('审片抽帧',report.frames.join(' / '));
  }
}
for(const el of [audio,main]) {
  for(const type of ['timeupdate','loadedmetadata','pause','playing','ratechange','seeking'])
    el.addEventListener(type,()=>{if(player()===el) update();});
  el.onseeked=()=>{
    sync(true);
    if(tab!==0 || player()!==el || !el.paused || source()) return;
    const match=entries.filter(([_,start,end])=>start<=el.currentTime && el.currentTime<end)
      .sort((a,b)=>(a[2]-a[1])-(b[2]-b[1]))[0];
    if(match && match[0].offsetTop>panel.parentElement.clientHeight*.62)
      panel.parentElement.scrollTop=match[0].offsetTop-panel.parentElement.clientHeight*.4;
  };
  el.onerror=()=>{if(player()===el) $('error').textContent='此浏览器无法读取媒体，请检查文件或用本机播放器打开。';};
}
second.onloadedmetadata=()=>sync(true);
second.oncanplay=()=>sync();
second.onerror=()=>{$('error').textContent='对照文件无法播放。';};
$('sound').onclick=()=>select(idx,player().currentTime,!listening);
$('compare').onclick=()=>split(!comparing);
for(const [id,delta] of [['prev',-1],['next',1]]) $(id).onclick=()=>{
  player().pause();seek(player().currentTime+delta/D.fps);
};
$('note').onclick=()=>{player().pause();show(3);$('message').focus();};
$('add').onclick=()=>{
  const t=$('time').valueAsNumber, message=$('message').value.trim();
  if(!message || !(t>=0 && t<=(Number.isFinite(player().duration)?player().duration:source()?D.ranges.at(-1)[3]:D.frames/D.fps))) {$('hint').textContent='请输入有效时间和问题描述。';return;}
  const m=movie();
  notes.push({job:m.job||D.job,version:m.version||D.version,media:m.sha,label:m.label,
    seconds:t,edited:source()?mapped(t,true):t,source:source()?t:mapped(t),
    result:$('result').value,message});
  node($('notes'),'p',m.label+' · '+stamp(t)+' · '+$('result').value+'\n'+message);
  $('export').disabled=false;$('message').value='';$('hint').textContent='本页暂存 '+notes.length+' 条，请在关闭前导出。';
};
$('export').onclick=()=>{
  const file=new Blob([JSON.stringify({schema:'review-feedback/1',job:D.job,version:D.version,notes},null,2)],{type:'application/json'});
  const a=document.createElement('a');a.href=URL.createObjectURL(file);
  a.download='feedback-'+D.job.slice(0,10)+'-'+Date.now()+'.json';a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),30000);
};
$('job').textContent=D.job.slice(0,10)+' / '+D.cut;
$('meta').textContent=D.frames+' 帧 · '+Number(D.fps.toFixed(3))+' fps · '+(D.ranges.length-1)+' 个剪口';
D.movies.forEach((v,i)=>{node($('versions'),'button',v.label).onclick=()=>select(i);});
if(!D.movies.some(v=>v.kind==='mix')) node($('versions'),'p','未生成混音版');
if(!D.movies.some(v=>v.kind==='history')) node($('versions'),'p','无历史修订预览');
D.ranges.slice(1).forEach(([t],i)=>{
  const b=node($('track'),'button');b.style.left=100*t*D.fps/D.frames+'%';
  b.title='剪口 '+(i+1)+' · '+stamp(t);b.onclick=()=>jump(t);
});
tabs.forEach((b,i)=>b.onclick=()=>show(i));
select(0,0);
