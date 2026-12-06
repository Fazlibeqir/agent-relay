/* The Storage tab for the open project: how full the computer is and what can safely go, in plain words and buttons. Nothing is deleted without a button and a
   question first. Uses $, get, post, esc, TAB and RelayDialog from index.html. */
const SG={path:null,timer:null,sel:{copies:new Set(),old:new Set()},msg:""};

function sgSize(mb){return mb>=1024?(mb/1024).toFixed(1)+" GB":Math.round(mb)+" MB"}
function sgAge(days){return days==null?"":days<1.5?"today":days<60?Math.round(days)+" days old":Math.round(days/30)+" months old"}

async function drawStorageTab(){
  const box=$("#tab-storage");if(!box)return;
  clearTimeout(SG.timer);
  let d;try{d=await get("/api/storage")}catch(e){box.innerHTML='<p class="bad" role="alert">Could not read the storage.</p>';return}
  if(TAB!=="storage")return;
  if(!d.project){SG.path=null;box.innerHTML='<div class="card"><p style="margin:0">Choose a project first. This page finds old files that project left behind.</p></div>';return}
  const r=d.result,path=r?r.path:"";
  if(SG.path!==path){SG.path=path;SG.sel={copies:new Set(),old:new Set()};SG.msg=""}
  sgDraw(box,d);
  if(d.scanning)SG.timer=setTimeout(()=>{if(TAB==="storage")drawStorageTab()},2000);
}

function sgGauge(d){
  const k=d.disk,m=d.memory;
  const disk=k?`<div class="card"><div class="mute small">Space on this computer's drive</div>
      <div style="font-size:18px;margin:4px 0"><span class="${k.usedPercent>=95?"bad":""}">${k.freeGB.toFixed(1)} GB free</span> <span class="mute small">of ${Math.round(k.totalGB)} GB</span></div>
      <div role="img" aria-label="${k.usedPercent} percent full" style="background:var(--line);border-radius:4px;height:10px"><div style="height:10px;border-radius:4px;width:${k.usedPercent}%;background:${k.usedPercent>=95?"var(--bad,#d9534f)":"var(--accent,#4c8dff)"}"></div></div></div>`:"";
  const mem=m?`<div class="card"><div class="mute small">Memory of this computer</div>
      <div style="font-size:18px;margin:4px 0">${m.freeGB.toFixed(1)} GB free <span class="mute small">of ${m.totalGB.toFixed(1)} GB</span></div>
      <div class="mute small">Tests run fewer at a time when this is low.</div></div>`:"";
  return `<div class="grid">${disk}${mem}</div>`;
}

/* What the look found out about a copy of the project: nothing to lose, every change already in the project, work that exists nowhere else, or kept for another reason. */
function sgVerdict(x){
  if(x.verdict==="covered")return ` · <span class="ok">${esc(x.why)}: can go</span>`;
  if(x.verdict==="unique")return ` · <span class="bad">${esc(x.why)}: work that exists nowhere else</span>`;
  return x.why?' · <span class="bad">kept: '+esc(x.why)+"</span>":"";
}
function sgChanges(x){
  if(!x.changes||!x.changes.length)return"";
  const word={modified:"changed",new:"new file",deleted:"removed here"};
  const rows=x.changes.map(c=>`<li>${c.state==="saved"?'<span class="ok">already in the project</span>':'<span class="bad">only here</span>'} · ${esc(c.file)} <span class="mute">(${word[c.kind]||c.kind})</span></li>`).join("");
  return `<details style="margin-top:2px"><summary class="small">Show the ${x.changes.length>=60?"first 60 ":""}change${x.changes.length===1?"":"s"}</summary><ul class="small" style="margin:4px 0 0;padding-left:18px">${rows}</ul></details>`;
}

function sgList(kind,items,opts){
  if(!items.length)return"";
  return `<ul style="list-style:none;margin:8px 0 0;padding:0;max-height:260px;overflow:auto">${items.map((x,i)=>{
    const pick=opts.pick&&(opts.pick===true||opts.pick(x));
    const id=`sg-${kind}-${i}`,key=kind==="copies"?x.path:x.name;
    return `<li style="display:flex;gap:10px;align-items:flex-start;margin:4px 0">
      ${pick?`<input type="checkbox" id="${id}" data-kind="${kind}" data-key="${esc(key)}" ${SG.sel[kind]&&SG.sel[kind].has(key)?"checked":""} style="margin-top:3px">`:'<span style="width:13px"></span>'}
      <div style="flex:1;min-width:0"><label for="${pick?id:""}" style="cursor:${pick?"pointer":"default"}" title="${esc(key)}">${esc(x.name)}
        <span class="mute small">· ${sgAge(x.days)}${x.mentioned?" · still named in the project's notes":""}${x.branch?" · "+esc(x.branch):""}${sgVerdict(x)}</span></label>${sgChanges(x)}</div>
      <span class="small" style="width:70px;text-align:right">${sgSize(x.mb)}</span></li>`}).join("")}</ul>`;
}

function sgDraw(box,d){
  const r=d.result,scanning=d.scanning;
  const title=`<div style="display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between;margin:0 0 10px"><h2 style="margin:0;font-size:16px">Storage</h2>
    <button id="sg-look" ${scanning?"disabled":""}>${scanning?"Looking…":"Look again"}</button></div>`;
  let body="";
  if(!r){body=`<div class="card"><p style="margin:0">${scanning?"Looking for old files. A big project can take a minute.":d.error?'<span class="bad">Could not look: '+esc(d.error)+"</span>":"Nothing has been looked at yet."}</p></div>`}
  else{
    const hint=scanning?'<p class="mute small" role="status" style="margin:0 0 8px">Looking again. What is shown is from the last look.</p>':"";
    const canCopies=r.copies.items.filter(x=>x.removable).length;const canAnyCopy=r.copies.items.filter(x=>x.removable||x.anyway).length;
    const lg=d.log||{bytes:0,logMb:0,mb:0,files:[]};
    body=hint+`
    <div class="card"><b>The relay's log</b>
      <p class="mute small" style="margin:4px 0 0">The relay writes everything it does to relay.log and the app reads it on every update. Over 20 MB it is packed away on its own (two older copies are kept); here you can do it now.</p>
      <p style="margin:8px 0 0">relay.log is ${sgSize(lg.logMb||0)}${lg.files&&lg.files.length>1?`, with ${lg.files.length-1} older packed cop${lg.files.length===2?"y":"ies"} (${sgSize(Math.max(0,(lg.mb||0)-(lg.logMb||0)))})`:""}</p>
      <div class="row2" style="margin-top:8px"><button id="sg-rotate" ${lg.logMb>0?"":"disabled"}>Pack the log away now</button></div></div>
    <div class="card"><b>Leftovers that build themselves again</b>
      <p class="mute small" style="margin:4px 0 0">Throwaway folders the project's checks left behind, over a day old. Safe to clear.</p>
      ${r.safe.items.length?`<p style="margin:8px 0 0">${r.safe.items.length} folder${r.safe.items.length===1?"":"s"}, ${sgSize(r.safe.mb)}</p>
        <div class="row2" style="margin-top:8px"><button class="go" id="sg-safe" ${scanning?"disabled":""}>Clear ${sgSize(r.safe.mb)}</button></div>
        <details style="margin-top:6px"><summary class="small">Show what is in it</summary>${sgList("safe",r.safe.items.slice(0,60),{})}${r.safe.items.length>60?`<p class="mute small">and ${r.safe.items.length-60} more</p>`:""}</details>`
        :'<p class="ok" style="margin:8px 0 0">Nothing to clear.</p>'}</div>
    <div class="card"><b>Old copies of the project</b>
      <p class="mute small" style="margin:4px 0 0">Extra checkouts of the same project. Each copy's changes are compared with the project itself, file by file. A copy with no changes, or whose changes are all already in the project, can go. A copy with work that exists nowhere else is shown with its files named and is kept, unless you tick it yourself: its changes are then saved as a patch first.</p>
      ${r.copies.items.length?`${sgList("copies",r.copies.items,{pick:x=>x.removable||x.anyway})}
        <div class="row2" style="margin-top:8px"><button id="sg-copies" ${scanning||!canAnyCopy?"disabled":""}>Remove selected</button>
          <button id="sg-copies-all" ${scanning||!canCopies?"disabled":""}>Select all that can go (${sgSize(r.copies.mb)})</button></div>`
        :'<p class="ok" style="margin:8px 0 0">There are none.</p>'}</div>
    <div class="card"><b>Old run evidence</b>
      <p class="mute small" style="margin:4px 0 0">Folders in the project's work area that nothing has touched for over 30 days. Pick what to delete. Ones the project's notes still name are marked.</p>
      ${r.old.items.length?`${sgList("old",r.old.items,{pick:true})}
        <div class="row2" style="margin-top:8px"><button id="sg-old" ${scanning?"disabled":""}>Delete selected</button>
          <button id="sg-old-free" ${scanning?"disabled":""}>Select the ones no note names</button></div>`
        :'<p class="ok" style="margin:8px 0 0">Nothing old enough.</p>'}</div>
    <div class="card"><b>The computer's temporary files</b>
      <p class="mute small" style="margin:4px 0 0">Windows and programs leave these in the Temp folder. Only ones over a week old, and never this app's own.</p>
      ${r.temp.count?`<p style="margin:8px 0 0">${r.temp.count} item${r.temp.count===1?"":"s"}, ${sgSize(r.temp.mb)}</p>
        <div class="row2" style="margin-top:8px"><button id="sg-temp" ${scanning?"disabled":""}>Clear ${sgSize(r.temp.mb)}</button></div>`
        :'<p class="ok" style="margin:8px 0 0">Nothing old in there.</p>'}</div>`;
  }
  box.innerHTML=title+sgGauge(d)+`<div id="sg-left"></div><p id="sg-msg" class="small" role="status" style="margin:8px 0">${esc(SG.msg)}</p>`+body;
  $("#sg-look").onclick=async()=>{SG.msg="";SG.left=null;await post("/api/storage/scan",{});drawStorageTab()};
  sgLeftovers();
  box.querySelectorAll('input[type=checkbox][data-kind]').forEach(c=>c.onchange=()=>{const s=SG.sel[c.dataset.kind];if(c.checked)s.add(c.dataset.key);else s.delete(c.dataset.key)});
  const wire=(id,fn)=>{const b=$(id);if(b)b.onclick=fn};
  if(r){
    wire("#sg-safe",()=>sgClean("safe",r.safe.items.map(x=>x.name),`Clear ${sgSize(r.safe.mb)} of leftovers?`,"They are throwaway folders and the project makes them again when it needs them."));
    wire("#sg-temp",()=>sgClean("temp",r.temp.items.map(x=>x.name),`Clear ${sgSize(r.temp.mb)} of temporary files?`,"Only items over a week old. Anything a program is using right now is skipped."));
    wire("#sg-copies",()=>{const names=[...SG.sel.copies];if(!names.length){SG.msg="Tick the copies to remove first.";sgDraw(box,d);return}
      const mb=r.copies.items.filter(x=>SG.sel.copies.has(x.path)).reduce((a,x)=>a+x.mb,0);
      const anyway=r.copies.items.filter(x=>SG.sel.copies.has(x.path)&&x.anyway).map(x=>x.path);
      sgClean("copies",names,`Remove ${names.length} cop${names.length===1?"y":"ies"} (${sgSize(mb)})?`,(anyway.length?anyway.length+" of them "+(anyway.length===1?"has":"have")+" work that exists nowhere else. Its changes are saved as a patch in the project's work/removed-copies folder first. ":"")+"Each one is checked again just before it goes. Their commits stay saved on their branches.",anyway)});
    wire("#sg-copies-all",()=>{r.copies.items.filter(x=>x.removable).forEach(x=>SG.sel.copies.add(x.path));sgDraw(box,d)});
    wire("#sg-old",()=>{const names=[...SG.sel.old];if(!names.length){SG.msg="Tick the folders to delete first.";sgDraw(box,d);return}
      const mb=r.old.items.filter(x=>SG.sel.old.has(x.name)).reduce((a,x)=>a+x.mb,0),named=r.old.items.filter(x=>SG.sel.old.has(x.name)&&x.mentioned).length;
      sgClean("old",names,`Delete ${names.length} old folder${names.length===1?"":"s"} (${sgSize(mb)})?`,(named?named+" of them "+(named===1?"is":"are")+" still named in the project's notes. ":"")+"This cannot be undone.")});
    wire("#sg-rotate",async()=>{const res=await post("/api/storage/rotate-log",{});SG.msg=res.ok?"The log was packed away.":(res.error||"Could not pack the log.");await post("/api/storage/scan",{});drawStorageTab()});
    wire("#sg-old-free",()=>{r.old.items.filter(x=>!x.mentioned).forEach(x=>SG.sel.old.add(x.name));sgDraw(box,d)});
  }
}

async function sgClean(kind,names,heading,detail,anyway){
  if(!await RelayDialog.ask({heading,detail,action:"Yes, delete"}))return;
  const res=await post("/api/storage/clean",{kind,names,anyway:anyway||[]});
  SG.msg=res.ok?`Freed ${sgSize(res.freedMB||0)}.`+((res.failed||[]).length?` Kept ${res.failed.length}: ${res.failed.slice(0,3).join(", ")}.`:""):(res.error||"Could not delete.");
  SG.sel={copies:new Set(),old:new Set()};
  await post("/api/storage/scan",{});
  drawStorageTab();
}

/* Programs the relay's tools started and forgot (test servers, game runs, encoders, browser helpers whose parent is gone and that have run for hours). Listed, then
   stopped only when the person presses the button; each is checked again just before. */
async function sgLeftovers(){
  const slot=$("#sg-left");if(!slot)return;
  if(SG.left)sgDrawLeftovers(slot);
  try{SG.left=await get("/api/leftovers")}catch(e){return}
  const again=$("#sg-left");if(TAB==="storage"&&again)sgDrawLeftovers(again);
}
function sgDrawLeftovers(slot){
  const d=SG.left;if(!d||!d.ok)return;
  const n=d.items.length;
  slot.innerHTML=`<div class="card"><b>Forgotten programs</b>
    <p class="mute small" style="margin:4px 0 0">Programs the relay's tools started and then left running for hours, with nothing using them. Your browser, chat apps and the relay itself are never listed.</p>
    ${n?`<p style="margin:8px 0 0">${n} program${n===1?"":"s"} using ${sgSize(d.mb)}</p>
      <div class="row2" style="margin-top:8px"><button class="go" id="sg-left-stop">Close ${n===1?"it":"all "+n} (${sgSize(d.mb)})</button></div>
      <details style="margin-top:6px"><summary class="small">Show what they are</summary><ul style="list-style:none;margin:8px 0 0;padding:0;max-height:220px;overflow:auto">${d.items.map(x=>`<li class="small" style="margin:4px 0" title="${esc(x.cmd)}"><b>${esc(x.label)}</b> <span class="mute">· ${esc(x.name)} · ${sgSize(x.mb)} · running ${x.hours<48?Math.round(x.hours)+" h":Math.round(x.hours/24)+" days"} · ${esc(x.why)}</span></li>`).join("")}</ul></details>`
      :'<p class="ok" style="margin:8px 0 0">Nothing forgotten is running.</p>'}</div>`;
  const b=$("#sg-left-stop");
  if(b)b.onclick=async()=>{
    if(!await RelayDialog.ask({heading:`Close ${n} forgotten program${n===1?"":"s"}?`,detail:"Each one is checked again just before it is closed. Only the listed programs are closed, nothing else.",action:"Yes, close"}))return;
    const res=await post("/api/leftovers/stop",{items:d.items.map(x=>({pid:x.pid,started:x.started}))});
    SG.msg=res.ok?`Closed ${res.stopped.length}, freed about ${sgSize(res.mb)}.`+(res.skipped.length?` Left ${res.skipped.length} alone (${res.skipped[0].why}).`:""):"Could not close them.";
    SG.left=null;drawStorageTab();
  };
}
