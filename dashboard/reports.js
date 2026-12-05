/* The Reports tab: problems this app had on this computer (kept here, sent only when the person presses a button), and problems people reported on the project's
   GitHub, grouped, with a button that plans the fix. Uses $, get, post, esc, TAB, showTab, RelayDialog and PL (the Plan tab) from the other scripts. */
const RP={inbox:null,loading:false,msg:""};
const RP_KIND={crash:"The app hit an error",server:"A page of the app failed",update:"An update had a problem",startup:"The app could not start"};

function rpAgo(t){const s=Date.now()/1000-t;return s<90?"just now":s<5400?Math.round(s/60)+" min ago":s<129600?Math.round(s/3600)+" h ago":Math.round(s/86400)+" days ago"}

async function drawReportsTab(){
  const box=$("#tab-reports");if(!box)return;
  let d;try{d=await get("/api/reports")}catch(e){box.innerHTML='<p class="bad" role="alert">Could not read the reports.</p>';return}
  if(TAB!=="reports")return;
  const list=d.reports||[];
  box.innerHTML=`<h2 style="margin:0 0 6px;font-size:16px">Reports</h2>
  <p id="rp-msg" class="small" role="status" style="margin:0 0 8px">${esc(RP.msg)}</p>
  <div class="card"><b>Problems on this computer</b>
    <p class="mute small" style="margin:4px 0 0">Kept only here, with your folders, name and e-mail taken out. Nothing is sent unless you press a button, and you can read exactly what would be sent first.</p>
    ${list.length?list.map((r,i)=>`<div style="border-top:1px solid var(--line);margin-top:10px;padding-top:8px">
      <div><b>${esc(r.title)}</b></div>
      <div class="mute small">${esc(RP_KIND[r.kind]||r.kind)} · version ${esc(r.version)} · seen ${r.count} time${r.count===1?"":"s"}, last ${esc(rpAgo(r.lastSeen))}${r.sent?' · <span class="ok">report page opened</span>':""}</div>
      <div class="row2" style="margin-top:6px"><button class="go rp-gh" data-i="${i}">Report on GitHub</button><button class="rp-copy" data-i="${i}">Copy report</button><button class="rp-rm" data-i="${i}">Remove</button></div>
      <details style="margin-top:6px"><summary class="small">What would be sent</summary><pre style="white-space:pre-wrap;font-size:12px;max-height:240px;overflow:auto;margin:6px 0 0">${esc(r.text)}</pre></details></div>`).join(""):'<p class="ok" style="margin:8px 0 0">No problems have been recorded.</p>'}</div>
  <div class="card"><div style="display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between"><b>Reported by people</b><button id="rp-refresh" ${RP.loading?"disabled":""}>${RP.loading?"Reading…":RP.inbox?"Refresh":"Read from GitHub"}</button></div>
    <div id="rp-inbox"></div></div>`;
  box.querySelectorAll(".rp-gh").forEach(b=>b.onclick=async()=>{const r=list[+b.dataset.i];const res=await post("/api/reports/github",{id:r.id});
    RP.msg=res.ok?"A GitHub page opened with the report filled in. Read it, then press Submit if you want to send it.":(res.error||"Could not open GitHub.");drawReportsTab()});
  box.querySelectorAll(".rp-copy").forEach(b=>b.onclick=async()=>{const r=list[+b.dataset.i];try{await navigator.clipboard.writeText(r.text);RP.msg="Report copied. Paste it wherever you want to send it."}catch(e){RP.msg="Could not copy. Open \"What would be sent\" and select the text."}$("#rp-msg").textContent=RP.msg});
  box.querySelectorAll(".rp-rm").forEach(b=>b.onclick=async()=>{const r=list[+b.dataset.i];if(!await RelayDialog.ask({heading:"Remove this report?",detail:"It is only a note on this computer. Nothing is deleted anywhere else.",action:"Remove"}))return;await post("/api/reports/remove",{id:r.id});drawReportsTab()});
  $("#rp-refresh").onclick=rpLoadInbox;
  rpDrawInbox();
}

async function rpLoadInbox(){
  RP.loading=true;drawReportsTab();
  try{RP.inbox=await get("/api/inbox")}catch(e){RP.inbox={ok:false,items:[],error:"Could not read the reports from GitHub."}}
  RP.loading=false;if(TAB==="reports")drawReportsTab();
}

function rpDrawInbox(){
  const box=$("#rp-inbox");if(!box)return;
  const d=RP.inbox;
  if(!d){box.innerHTML='<p class="mute small" style="margin:6px 0 0">Problems other people reported on this project\'s GitHub appear here, grouped so the same mistake is one item. Press the button to read them.</p>';return}
  if(!d.ok){box.innerHTML=`<p class="bad small" role="alert" style="margin:6px 0 0">${esc(d.error||"Could not read the reports.")}</p>`;return}
  if(d.note){box.innerHTML=`<p class="mute small" style="margin:6px 0 0">${esc(d.note)}</p>`;return}
  if(!d.items.length){box.innerHTML=`<p class="ok" style="margin:6px 0 0">No open reports on ${esc(d.repo)}.</p>`;return}
  box.innerHTML=d.items.map((x,i)=>`<div style="border-top:1px solid var(--line);margin-top:10px;padding-top:8px">
    <div><b>${esc(x.title)}</b></div>
    <div class="mute small">${x.people} report${x.people===1?"":"s"}${x.times>x.people?", seen "+x.times+" times":""} · ${x.issues.map(n=>`<a href="#" data-ext="${esc(n.url)}">#${n.number}</a>`).join(" ")}</div>
    <div class="row2" style="margin-top:6px"><button class="go rp-plan" data-i="${i}">Plan a fix</button></div></div>`).join("");
  box.querySelectorAll(".rp-plan").forEach(b=>b.onclick=()=>{const x=d.items[+b.dataset.i];PL.kind="plan";PL.form.source="project";PL.form.goal=x.goal;showTab("plan")});
  box.querySelectorAll("[data-ext]").forEach(a=>a.onclick=e=>{e.preventDefault();post("/api/open-external",{url:a.dataset.ext})});
}
