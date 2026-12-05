/* The Performance tab: how busy the computer is right now (processor, memory, disk, graphics card), which programs are using it, grouped by who they belong to, and
   what that means in plain words. Read-only: nothing here closes anything (forgotten programs are closed from the Storage tab). Updates every 3 seconds while this tab is
   open. Uses $, get, esc, TAB and showTab from index.html. */
const PF={timer:null,open:new Set(),left:null,leftAt:0};

function pfSize(mb){return mb>=1024?(mb/1024).toFixed(1)+" GB":Math.round(mb)+" MB"}

function pfSpark(values,max,color){
  const v=values.filter(x=>x!=null);if(v.length<2)return"";
  const top=max||Math.max(1,...v),w=160,h=34,step=w/(v.length-1);
  const pts=v.map((x,i)=>`${(i*step).toFixed(1)},${(h-2-(Math.min(x,top)/top)*(h-4)).toFixed(1)}`).join(" ");
  return `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}" preserveAspectRatio="none" aria-hidden="true"><polyline points="${pts}" fill="none" stroke="${color}" stroke-width="1.6" vector-effect="non-scaling-stroke"/></svg>`;
}

function pfBar(percent,warn){
  const p=Math.max(0,Math.min(100,percent));
  return `<div role="img" aria-label="${Math.round(p)} percent" style="background:var(--line);border-radius:4px;height:8px"><div style="height:8px;border-radius:4px;width:${p}%;background:${warn?"var(--bad,#e5484d)":"var(--accent,#3b82f6)"}"></div></div>`;
}

async function drawPerformanceTab(){
  const box=$("#tab-performance");if(!box)return;
  clearTimeout(PF.timer);
  let d;try{d=await get("/api/perf")}catch(e){box.innerHTML='<p class="bad" role="alert">Could not read the performance of this computer.</p>';return}
  if(TAB!=="performance")return;
  pfDraw(box,d);
  pfForgotten();
  PF.timer=setTimeout(()=>{if(TAB==="performance")drawPerformanceTab()},3000);
}

function pfDraw(box,d){
  const head='<div style="display:flex;flex-wrap:wrap;gap:10px;align-items:baseline;justify-content:space-between;margin:0 0 10px"><h2 style="margin:0;font-size:16px">Performance</h2><span class="mute small">Updates every 3 seconds while this page is open. Nothing here changes anything.</span></div>';
  if(d.warming){box.innerHTML=head+'<div class="card"><p style="margin:0" role="status">Taking the first measurements…</p></div>';return}
  const L=d.latest,H=d.history,total=L.ramTotalMB,used=total-L.ramAvailMB,usedPct=total?100*used/total:0,gpu=L.gpu;
  const cpu=`<div class="card"><div class="mute small">Processor</div><div style="font-size:18px;margin:4px 0">${Math.round(L.cpu)}%</div>${pfBar(L.cpu,L.cpu>=90)}<div style="margin-top:6px">${pfSpark(H.map(x=>x.cpu),100,"var(--accent,#3b82f6)")}</div></div>`;
  const mem=`<div class="card"><div class="mute small">Memory</div><div style="font-size:18px;margin:4px 0"><span class="${L.ramAvailMB<1500?"bad":""}">${pfSize(L.ramAvailMB)} free</span> <span class="mute small">of ${pfSize(total)}</span></div>${pfBar(usedPct,L.ramAvailMB<1500)}<div style="margin-top:6px">${pfSpark(H.map(x=>x.ramUsedMB),total,"var(--accent,#3b82f6)")}</div></div>`;
  const disk=`<div class="card"><div class="mute small">Disk activity</div><div style="font-size:18px;margin:4px 0">${L.diskMBs==null?"not available":L.diskMBs.toFixed(1)+" MB/s"}</div>${L.diskBusy==null?"":pfBar(L.diskBusy,L.diskBusy>=90)+`<div class="mute small" style="margin-top:4px">${L.diskBusy}% busy</div>`}<div style="margin-top:6px">${pfSpark(H.map(x=>x.disk),null,"var(--accent,#3b82f6)")}</div></div>`;
  const card=gpu?`<div class="card"><div class="mute small">Graphics card</div><div style="font-size:18px;margin:4px 0">${Math.round(gpu.util)}%</div>${pfBar(gpu.util,false)}<div class="mute small" style="margin-top:4px">${esc(gpu.name)} · ${pfSize(gpu.memUsedMB)} of ${pfSize(gpu.memTotalMB)}</div><div style="margin-top:6px">${pfSpark(H.map(x=>x.gpu),100,"var(--accent,#3b82f6)")}</div></div>`
    :`<div class="card"><div class="mute small">Graphics card</div><p class="mute small" style="margin:6px 0 0">No NVIDIA card found. Speech recognition and video encoding use the processor instead.</p></div>`;
  const words=(d.findings||[]).map(f=>`<li style="margin:6px 0">${esc(f)}</li>`).join("");
  const rows=d.groups.map(g=>{
    const open=PF.open.has(g.key),share=total?100*g.mb/total:0;
    return `<div style="border-top:1px solid var(--line);padding:8px 0">
      <button class="pf-g" data-key="${esc(g.key)}" style="all:unset;cursor:pointer;display:flex;gap:10px;align-items:center;width:100%" aria-expanded="${open}">
        <span style="width:14px">${open?"▾":"▸"}</span><b style="flex:1">${esc(g.label)}</b><span class="mute small">${g.count} program${g.count===1?"":"s"}</span><span style="width:70px;text-align:right">${pfSize(g.mb)}</span></button>
      <div style="margin:4px 0 0 24px">${pfBar(share,false)}</div>
      ${open?`<ul style="list-style:none;margin:8px 0 0 24px;padding:0">${g.programs.slice(0,25).map(p=>`<li class="small" style="display:flex;gap:10px;margin:3px 0"><span style="flex:1">${esc(p.name)}${p.count>1?` <span class="mute">× ${p.count}</span>`:""}</span><span>${pfSize(p.mb)}</span></li>`).join("")}</ul>`:""}</div>`}).join("");
  box.innerHTML=head+`<style>.pf-grid{display:grid;gap:12px;grid-template-columns:repeat(2,minmax(0,1fr))}.pf-grid .card{margin:0}@media(max-width:560px){.pf-grid{grid-template-columns:1fr}}</style><div class="pf-grid" style="margin-bottom:12px">${cpu}${mem}${disk}${card}</div>
    <div class="card"><b>What this says</b><ul style="margin:6px 0 0;padding-left:18px">${words||'<li class="ok">Nothing is running short right now.</li>'}</ul></div>
    <div class="card"><b>What is running</b><p class="mute small" style="margin:4px 0 8px">Memory used by every program, grouped by who started it. Press a group to see its programs.</p>${rows||'<p class="mute small">No programs found.</p>'}
      <p id="pf-forgotten" class="small" style="margin:10px 0 0"></p></div>`;
  box.querySelectorAll(".pf-g").forEach(b=>b.onclick=()=>{const k=b.dataset.key;if(PF.open.has(k))PF.open.delete(k);else PF.open.add(k);pfDraw(box,d)});
  pfForgottenLine();
}

/* forgotten programs: counted here, closed from the Storage tab. Looked at most once a minute (the scan takes a second or two). */
async function pfForgotten(){
  if(Date.now()-PF.leftAt<60000)return;
  PF.leftAt=Date.now();
  try{PF.left=await get("/api/leftovers")}catch(e){PF.left=null}
  if(TAB==="performance")pfForgottenLine();
}
function pfForgottenLine(){
  const el=$("#pf-forgotten");if(!el)return;
  const l=PF.left;
  if(!l||!l.ok){el.textContent="";return}
  if(!l.items.length){el.innerHTML='<span class="ok">No forgotten programs are running.</span>';return}
  el.innerHTML=`${l.items.length} forgotten program${l.items.length===1?"":"s"} (${pfSize(l.mb)}) left running by the relay's tools. <button id="pf-open-storage">Show and close them</button>`;
  $("#pf-open-storage").onclick=()=>showTab("storage");
}
