/* The Plan tab: the AIs plan a project together, and review this app's own design. Uses $, get, post, esc, sleep and showTab from index.html. */
const PL={files:[],filesMsg:"",filesOpen:null,opts:null,kind:"plan",run:null,doc:null,docText:"",timer:null,busy:false,form:{source:"project",goal:"",remote:"",notes:"",drafter:"",reviewers:null,rounds:2,uxGoal:"Find what is confusing, hard to use or plain wrong in this app's screens. The reader is a busy owner who is not a programmer, on a computer and on a phone."}};
const PL_STATE={running:"working",done:"finished",failed:"failed",stopped:"stopped"};

async function drawPlanTab(){
  const box=$("#tab-plan");if(!box)return;
  if(!PL.opts){box.innerHTML='<p class="mute" role="status">Loading…</p>';try{PL.opts=await get("/api/council/options")}catch(e){box.innerHTML='<p class="bad" role="alert">Could not read the AIs on this computer. Try again.</p>';return}}
  const o=PL.opts,f=PL.form;
  if(!f.drafter||!o.ais.some(a=>a.id===f.drafter))f.drafter=o.ais.some(a=>a.id===o.dispatcher)?o.dispatcher:(o.ais[0]||{}).id||"";
  if(!f.reviewers)f.reviewers=o.ais.map(a=>a.id).filter(x=>x!==f.drafter);
  f.reviewers=f.reviewers.filter(x=>x!==f.drafter&&o.ais.some(a=>a.id===x));
  const ux=PL.kind==="ux",talk=PL.kind==="talk",noAI=o.ais.length<2;
  const aiName=id=>({claude:"Claude",codex:"Codex",copilot:"GitHub Copilot",opencode:"OpenCode"}[id]||id);
  const calls=planCalls(f.reviewers.length,f.rounds);
  box.innerHTML=`
  <p class="mute" style="margin:0 0 12px">One AI writes the plan, the others read it and say what is missing, what could be better and what cannot be done yet. It repeats until they agree or the round limit is reached. <b>${ux?"When a review is finished, add its findings to the project as tasks.":"When a plan is finished, add its tasks to the project (the main button under it), or use Save to keep the draft."}</b></p>
  <div class="card">
    <div role="group" aria-label="What to do" class="row2" style="margin-bottom:10px">
      <button class="${ux||talk?"":"pri"}" data-pk="plan" aria-pressed="${!ux&&!talk}">Plan a project</button>
      <button class="${talk?"pri":""}" data-pk="talk" aria-pressed="${talk}">Talk it through</button>
      <button class="${ux?"pri":""}" data-pk="ux" aria-pressed="${ux}">Review this app's design</button>
    </div>
    ${talk?`<div id="pl-talk"></div>`:ux?`<label class="l" for="pl-goal" style="margin-top:0">What should they look for?</label>
      <textarea id="pl-goal" rows="3">${esc(f.uxGoal)}</textarea>
      <p class="mute small" style="margin:6px 0 0">The page measures itself first (the text and controls of each tab, small buttons, low contrast, overflow at phone width) and gives the AIs those facts and its source files. They cannot see the screen, so they will say where a finding needs your eyes.</p>`
    :`<fieldset style="border:0;padding:0;margin:0"><legend class="l" style="padding:0;margin-top:0">Where are the plans?</legend>
      <label class="opt"><input type="radio" name="pl-src" value="project" ${f.source==="project"?"checked":""}> <span><b>This project</b>${o.project?" ("+esc(o.project)+")":""}: its Markdown files (README, docs, plans, tasks)</span></label>
      <label class="opt"><input type="radio" name="pl-src" value="remote" ${f.source==="remote"?"checked":""}> <span><b>A repository online</b>: copied read-only, never changed</span></label>
      <label class="opt"><input type="radio" name="pl-src" value="notes" ${f.source==="notes"?"checked":""}> <span><b>Only my notes</b>: paste them below</span></label></fieldset>
    <div id="pl-remote-row" ${f.source==="remote"?"":"hidden"}><label class="l" for="pl-remote">Repository (owner/name, or an https:// address)</label><input id="pl-remote" type="text" value="${esc(f.remote)}" placeholder="owner/repository" style="width:100%"></div>
    <label class="l" for="pl-goal">What do you want planned? <span class="mute small" style="font-weight:400">(a game, a web app, the next milestone, anything)</span></label>
    <textarea id="pl-goal" rows="3" placeholder="For example: plan the next three months of this game, and tell me what is missing.">${esc(f.goal)}</textarea>
    <details ${f.notes?"open":""} style="margin-top:8px"><summary>Add notes or plans from Notion (optional)</summary>
      <p class="mute small" style="margin:6px 0">Paste text from your Notion pages or export them as Markdown. The AIs cannot open Notion from here.</p>
      <label class="l" for="pl-notes" style="margin-top:0">Your notes</label><textarea id="pl-notes" rows="5">${esc(f.notes)}</textarea></details><div id="pl-files" style="margin-top:8px"></div>`}
    <div class="cols" style="margin:14px 0 0"><div>
      <label class="l" for="pl-drafter" style="margin-top:0">${ux?"Writes the findings":"Writes the plan"}</label>
      <select id="pl-drafter">${o.ais.map(a=>`<option value="${esc(a.id)}" ${a.id===f.drafter?"selected":""}>${esc(aiName(a.id))} (${esc(a.model)})</option>`).join("")}</select>
      <label class="l" for="pl-rounds">Rounds, at most</label>
      <select id="pl-rounds">${[1,2,3,4].map(n=>`<option ${n===f.rounds?"selected":""}>${n}</option>`).join("")}</select>
    </div><fieldset style="border:0;padding:0;margin:0"><legend class="l" style="padding:0;margin-top:0">${ux?"Use the app and review it":"Reviewing it"}</legend>
      ${o.ais.filter(a=>a.id!==f.drafter).map(a=>`<label class="opt"><input type="checkbox" data-rv="${esc(a.id)}" ${f.reviewers.includes(a.id)?"checked":""}> <span>${esc(aiName(a.id))} <span class="mute small">${esc(a.model)}</span></span></label>`).join("")||'<p class="mute small">No other AI is installed and signed in.</p>'}
    </fieldset></div>
    <p class="mute small" role="note" style="margin:10px 0 0">About ${calls[0]===calls[1]?calls[0]:calls[0]+" to "+calls[1]} AI calls, a few minutes each. They count against each AI's usage limit, Claude's included.</p>
    <div class="row2" style="margin-top:10px"><button class="go" id="pl-start" ${noAI||!f.reviewers.length||PL.busy||(talk&&!TK.msgs.some(m=>m.role==="ai"))?"disabled":""}>${ux?"Start the design review":talk?"Make a plan from this conversation":"Start planning"}</button><span id="pl-msg" class="small" role="status"></span></div>
  </div>
  <div id="pl-run"></div><div id="pl-history"></div><div id="pl-past"></div>`;
  if($("#pl-files")){try{PL.files=(await get("/api/plan/uploads")).files||[]}catch(e){PL.files=[]}plDrawFiles()}
  box.querySelectorAll("[data-pk]").forEach(b=>b.onclick=()=>{readPlanForm();PL.kind=b.dataset.pk;drawPlanTab()});
  box.querySelectorAll("[name=pl-src]").forEach(r=>r.onchange=()=>{readPlanForm();drawPlanTab()});
  box.querySelectorAll("[data-rv]").forEach(c=>c.onchange=()=>{readPlanForm();drawPlanTab()});
  const dr=$("#pl-drafter"),rd=$("#pl-rounds");dr.onchange=()=>{readPlanForm();f.reviewers=null;drawPlanTab()};rd.onchange=()=>{readPlanForm();drawPlanTab()};
  $("#pl-start").onclick=startPlan;
  if(talk)drawTalk();
  drawRun();loadHistory().then(drawHistory);loadPast();
}
function whenText(ts){const d=new Date(ts*1000),n=new Date(),hm=d.toLocaleTimeString([],{hour:"2-digit",minute:"2-digit"});return d.toDateString()===n.toDateString()?"Today "+hm:d.toLocaleDateString([],{day:"numeric",month:"short"})+" "+hm}
function planCalls(n,r){return[1+n,1+r*n+(r-1)]}
function readPlanForm(){
  const f=PL.form;
  if(PL.kind==="talk"){if($("#pl-drafter")){f.drafter=$("#pl-drafter").value;f.rounds=+$("#pl-rounds").value||2;const cs=[...document.querySelectorAll("[data-rv]")];if(cs.length)f.reviewers=cs.filter(c=>c.checked).map(c=>c.dataset.rv)}return}
  if(!$("#pl-goal"))return;
  if(PL.kind==="ux")f.uxGoal=$("#pl-goal").value;else{f.goal=$("#pl-goal").value;const s=document.querySelector("[name=pl-src]:checked");if(s)f.source=s.value;if($("#pl-remote"))f.remote=$("#pl-remote").value;if($("#pl-notes"))f.notes=$("#pl-notes").value}
  f.drafter=$("#pl-drafter").value;f.rounds=+$("#pl-rounds").value||2;
  const cs=[...document.querySelectorAll("[data-rv]")];if(cs.length)f.reviewers=cs.filter(c=>c.checked).map(c=>c.dataset.rv);
}
async function startPlan(){
  if(PL.kind==="talk")return startTalkPlan();
  readPlanForm();const f=PL.form,ux=PL.kind==="ux",msg=$("#pl-msg");
  if(!ux&&f.source==="remote"&&!f.remote.trim()){msg.className="small bad";msg.textContent="Type the repository first.";$("#pl-remote").focus();return}
  if(!ux&&f.source==="notes"&&!f.notes.trim()&&!PL.files.length){msg.className="small bad";msg.textContent="Paste your notes or add a file first.";return}
  PL.busy=true;$("#pl-start").disabled=true;msg.className="small mute";msg.textContent=ux?"Measuring the page…":"Preparing the project files…";
  let body={kind:PL.kind,drafter:f.drafter,reviewers:f.reviewers,rounds:f.rounds};
  try{
    if(ux){body.goal=f.uxGoal;body.source="app";body.snapshot=await collectUiSnapshot()}
    else{body.goal=f.goal;body.source=f.source;body.remote=f.remote;body.notes=f.notes;body.files=PL.files.map(x=>x.id)}
    const r=await post("/api/council/start",body);
    if(!r.ok){msg.className="small bad";msg.textContent=r.error||"Could not start.";PL.busy=false;$("#pl-start").disabled=false;return}
    PL.run=null;PL.doc=null;PL.docText="";msg.textContent="";PL.busy=false;PL.files=[];PL.filesOpen=null;PL.filesMsg="";PL.runId=r.run;await refreshRun();pollRun();
  }catch(e){msg.className="small bad";msg.textContent="Could not start: "+e.message;PL.busy=false;$("#pl-start").disabled=false}
}
function pollRun(){clearInterval(PL.timer);PL.timer=setInterval(async()=>{if(TAB!=="plan"){return}await refreshRun();if(!PL.run||PL.run.state!=="running")clearInterval(PL.timer)},4000)}
async function refreshRun(){
  if(!PL.runId)return;
  try{const r=await get("/api/council/status?run="+encodeURIComponent(PL.runId));if(r.ok){PL.run=r;if(!PL.doc&&r.final)PL.doc=r.final}}catch(e){}
  if(PL.doc&&PL.run&&!PL.docText||PL.docFor!==PL.doc+PL.runId)await loadDoc(PL.doc);
  drawRun();
  await loadHistory();drawHistory();
}
async function loadDoc(name){
  PL.doc=name;PL.docFor=name+PL.runId;PL.docText="";
  if(!name||!PL.runId)return;
  try{const r=await get("/api/council/doc?run="+encodeURIComponent(PL.runId)+"&name="+encodeURIComponent(name));PL.docText=r.ok?r.text:(r.error||"")}catch(e){PL.docText="Could not read this document."}
}
function docLabel(n){
  const m=/rounds\/(\d+)\/(.+)\.md$/.exec(n);if(!m)return n;const r=m[1],w=m[2];
  return w==="draft"?"Plan, round "+r:w==="decisions"?"What was accepted or rejected, round "+r:"Review by "+w.replace("review-","")+", round "+r;
}
function drawRun(){
  const box=$("#pl-run");if(!box)return;const r=PL.run;
  if(!r){box.innerHTML="";return}
  const running=r.state==="running",ux=r.kind==="ux";
  const cls=r.state==="failed"?"stop":running?"wait":r.state==="stopped"?"stop":"run";
  const rounds=(r.rounds||[]).map(rd=>`<div style="margin:6px 0"><b>Round ${rd.n}</b>${rd.revise?' <span class="mute small">(then revised)</span>':""}<div class="row2" style="margin-top:4px">${rd.reviews.map(v=>{
    const t=v.state==="done"?(v.verdict==="APPROVE"?'<span class="ok">approves</span>':'<span class="warnc">wants '+(v.points||"some")+' change'+(v.points===1?"":"s")+"</span>"):v.state==="skipped"?'<span class="mute" title="'+esc(v.note)+'">skipped</span>':'<span class="mute">'+(v.state==="reading"?"reading…":"waiting")+"</span>";
    return`<span class="card" style="margin:0;padding:6px 10px;font-size:13px"><b>${esc(v.provider)}</b> ${t}${v.seconds?' <span class="mute small">'+Math.round(v.seconds/60*10)/10+" min</span>":""}</span>`}).join("")}</div>${rd.reviews.filter(v=>v.state==="skipped"&&v.note).map(v=>`<div class="mute small">${esc(v.provider)}: ${esc(v.note)}</div>`).join("")}</div>`).join("");
  const docs=(r.docs||[]).slice().sort((a,b)=>a.localeCompare(b,undefined,{numeric:true}));
  setLiveHTML(box,`<div class="card">
    <div class="row"><h2 style="margin:0">${ux?"Design review":"Plan"}: ${esc(PL_STATE[r.state]||r.state)}</h2><span class="pill ${cls}">${esc((r.state||"").toUpperCase())}</span></div>
    <p id="pl-step" class="big" style="font-size:16px;margin:8px 0" role="status" aria-live="polite">${running?esc(r.step||"Working…"):esc(r.outcome||r.error||"")}</p>
    ${running?`<p class="mute small" style="margin:0 0 6px">${esc(r.drafter)} writes, ${esc((r.reviewers||[]).join(", "))} review. You can leave this page; it keeps going while the app is open.</p>`:""}
    ${r.error?`<p class="bad" role="alert">${esc(r.error)}</p>`:""}
    ${!running&&r.final&&["done","stopped"].includes(r.state)?(()=>{
      const added=(r.taskTransfers||[]),what=ux?"findings":"plan's tasks";
      return added.length
        ?`<div class="card" style="margin:10px 0;border-color:var(--ok)" role="status"><b class="ok">✓ ${ux?"The findings are":"The tasks from this plan are"} in your project</b>${added.map((item,index)=>`<p style="margin:8px 0 0">Added to <b>${esc(item.board)}</b>: ${item.tasks.map(esc).join(", ")}.${item.currentDraft?"":"<br><span class=\"mute\">Some were already there. Adding a plan again does not change their descriptions; check them against the latest draft.</span>"}<br><button class="pri" data-task-board="${index}">Open the task list</button></p>`).join("")}
          <p class="mute small" style="margin:8px 0 0">Next: open the project, press <b>Start relay</b>, and the relay builds the tasks one by one. Nothing is built until you do.</p></div>`
        :`<div class="card" style="margin:10px 0;border-color:var(--acc)" role="status"><b>Next step: put ${ux?"these findings":"this plan's tasks"} into your project</b>
          <p class="mute small" style="margin:6px 0 8px">This is finished. This turns it into tasks in the project's task list. You see the list and confirm before anything is saved, and nothing is built until you press <b>Start relay</b>.</p>
          <button class="pri" id="pl-tasks">Add the ${what} to the project…</button></div>`})():""}
    ${r.draft&&r.draft.state==="writing"?'<p class="mute small">The first draft is being written…</p>':""}
    ${rounds}
    <div class="row2" style="margin:10px 0">
      ${running?'<button id="pl-stop">Stop</button>':`${r.final?'<span class="mute small" style="align-self:center">Optional:</span>':""}<button id="pl-more" ${r.final?"":"disabled"} title="The AIs read the plan again and improve it">Ask the AIs for one more round</button>${ux?"":'<button id="pl-save" '+(r.final?"":"disabled")+' title="Writes the plan text as a file in the project; it does not add tasks">Save the plan text as PLAN-REVIEW.md</button>'}<button id="pl-copy" ${PL.docText?"":"disabled"}>Copy the plan text</button>`}
      <span id="pl-act" class="small" role="status"></span></div>
    ${docs.length?`<div class="row2" role="group" aria-label="Documents" style="margin-bottom:6px">${r.final?`<button data-doc="${esc(r.final)}" class="${PL.doc===r.final?"pri":""}">${ux?"Final findings":"Final plan"}</button>`:""}${docs.filter(d=>d!==r.final).map(d=>`<button data-doc="${esc(d)}" class="${PL.doc===d?"pri":""}">${esc(docLabel(d))}</button>`).join("")}</div>
      <pre class="doc" tabindex="0" aria-label="Document">${esc(PL.docText||"Pick a document above.")}</pre>`:""}
    <p class="mute small" style="margin:8px 0 0">${r.pack?esc(r.pack.files+" files ("+r.pack.kilobytes+" KB) were given to the AIs"+(r.pack.skipped?"; "+r.pack.skipped+" left out for size":"")+"."):""}</p>
  </div>`);
  box.querySelectorAll("[data-doc]").forEach(b=>b.onclick=async()=>{await loadDoc(b.dataset.doc);drawRun()});
  const st=$("#pl-stop");if(st)st.onclick=async()=>{await post("/api/council/stop",{run:r.id});await refreshRun()};
  const mo=$("#pl-more");if(mo)mo.onclick=async()=>{const a=await post("/api/council/extend",{run:r.id});if(!a.ok){$("#pl-act").className="small bad";$("#pl-act").textContent=a.error;return}PL.doc=null;await refreshRun();pollRun()};
  const sv=$("#pl-save");if(sv)sv.onclick=async()=>{const a=await post("/api/council/save",{run:r.id});$("#pl-act").className="small "+(a.ok?"ok":"bad");$("#pl-act").textContent=a.ok?"Saved as "+a.path+" in your project. It is not committed.":a.error};
  const add=$("#pl-tasks");
  if(add)add.onclick=()=>addPlanTasks(r.id,add);
  box.querySelectorAll("[data-task-board]").forEach(button=>button.onclick=()=>openPlanTaskBoard(r.taskTransfers[Number(button.dataset.taskBoard)],button));
  const cp=$("#pl-copy");if(cp)cp.onclick=async()=>{try{await navigator.clipboard.writeText(PL.docText);$("#pl-act").className="small ok";$("#pl-act").textContent="Copied."}catch(e){$("#pl-act").className="small bad";$("#pl-act").textContent="Could not copy: select the text and copy it."}};
}
async function addPlanTasks(run,button){
  const status=$("#pl-act");
  button.disabled=true;
  status.textContent="Reading the draft…";
  try{
    const preview=await post("/api/council/tasks",{run});
    if(!preview.ok)throw Error(preview.error);
    let destination="";
    if(!preview.localBoard){
      const folder=await post("/api/pick-folder",{title:"Choose the Agent Relay project for these tasks"});
      if(!folder.ok)throw Error(folder.error);
      if(!folder.path){status.textContent="";return}
      destination=folder.path;
    }
    const names=preview.entries.slice(0,5).map(item=>item.title).join("\n");
    const more=preview.entries.length-5;
    const target=destination?destination.split(/[\\/]/).filter(Boolean).at(-1):"this project";
    const heading=preview.entries.length===1?`Add 1 task to ${target}?`:`Add ${preview.entries.length} tasks to ${target}?`;
    if(!await RelayDialog.ask({heading,detail:`These go into ${target}'s task list:\n\n${names}${more>0?`\n… and ${more} more`:""}\n\nNothing is built yet. Press Start relay in the project when you want the relay to start on them.`,action:"Add tasks",trigger:button})){
      status.textContent="";return;
    }
    const result=await post("/api/council/tasks",{run,destination,revision:preview.revision});
    const added=result.added||[];
    const existing=result.existing||[];
    status.textContent=[
      added.length?`Added ${added.join(", ")} to ${result.board}.`:"",
      existing.length?`Already in Tasks: ${existing.join(", ")}.`:"",
      result.error||"",
      result.warnings?.[0]||""
    ].filter(Boolean).join(" ");
    status.className="small "+(result.ok?"ok":"bad");
    PL.run.taskTransfers=result.taskTransfers||[];
    drawRun();
    $("#pl-act").textContent=status.textContent;
    $("#pl-act").className=status.className;
  }catch(error){
    status.className="small bad";
    status.textContent=error.message||"Could not add tasks.";
  }finally{button.disabled=false}
}
async function openPlanTaskBoard(transfer,button){
  const status=$("#pl-act");
  try{
    if(transfer.path!==WZ.project.path){
      if(!await RelayDialog.ask({heading:"Open task board?",detail:`Switch to ${transfer.board}.\n${transfer.path}\n\nThis opens its tasks. It does not start building.`,action:"Open task board",trigger:button}))return;
      const result=await post("/api/project",{path:transfer.path});
      if(!result.ok)throw Error(result.error);
      clearInterval(PL.timer);PL.opts=null;PL.run=null;PL.runId=null;PL.doc=null;PL.docText="";
      await boot();
    }
    TT.filter="all";TT.q="";TT.page=1;TT.touched=true;
    showTab("tasks");
    await drawTasksTab(transfer.tasks[0]);
  }catch(error){status.className="small bad";status.textContent=error.message||"Could not open the task board."}
}
async function loadPast(){
  const box=$("#pl-past");if(!box)return;let r;try{r=await get("/api/council/runs")}catch(e){return}
  if(!r.ok||!r.runs.length)return;
  box.innerHTML=`<div class="card"><h2>Earlier runs</h2><ul>${r.runs.map(x=>`<li><button data-run="${esc(x.id)}" style="border:0;padding:2px 0;text-align:left;background:none;text-decoration:underline">${esc(whenText(x.started))}</button> <span class="mute small">${esc(PL_STATE[x.state]||x.state)}${x.outcome?" - "+esc(x.outcome.slice(0,90)):x.goal?": "+esc(x.goal):""} · ${(x.taskTransfers||[]).length?"Tasks added to "+x.taskTransfers.map(item=>esc(item.board)).join(", "):"No task link saved"}</span></li>`).join("")}</ul></div>`;
  box.querySelectorAll("[data-run]").forEach(b=>b.onclick=async()=>{PL.runId=b.dataset.run;PL.doc=null;PL.docText="";await refreshRun();if(PL.run&&PL.run.state==="running")pollRun();$("#pl-run").scrollIntoView({block:"start"})});
}

/* ------------------------------------------------------------ how the plan changed, round by round (reads the run's own documents; nothing is sent anywhere) */
/* HIST-PURE-BEGIN */
function parseDecisions(text){      // the lead's decisions.md: a table of | # | who | point | decision | reason |
  const rows=[];
  for(const line of String(text||"").split(/\r?\n/)){
    if(!/^\s*\|/.test(line))continue;
    const c=line.trim().replace(/^\||\|$/g,"").split("|").map(s=>s.trim());
    if(c.length<4||c[0]==="#"||/^[-: ]+$/.test(c[0]))continue;
    rows.push(c.length>=5?{n:c[0],who:c[1],point:c[2],decision:c[3],reason:c.slice(4).join(" | ")}:{n:c[0],who:"",point:c[1],decision:c[2],reason:c.slice(3).join(" | ")});
  }
  return rows;
}
function decisionKind(d){const u=String(d).toUpperCase();return/^ACCEPT/.test(u)?"accepted":/^REJECT/.test(u)?"rejected":/^DEFER/.test(u)?"deferred":"other"}
function lineDiff(a,b){      // [[" "|"+"|"-", line], ...]; null when the two texts are too different to compare line by line
  const x=String(a).split(/\r?\n/),y=String(b).split(/\r?\n/);
  let s=0;while(s<x.length&&s<y.length&&x[s]===y[s])s++;
  let e=0;while(e<x.length-s&&e<y.length-s&&x[x.length-1-e]===y[y.length-1-e])e++;
  const xm=x.slice(s,x.length-e),ym=y.slice(s,y.length-e),n=xm.length,m=ym.length;
  if(n*m>4e6)return null;
  const w=m+1,L=new Uint16Array((n+1)*w);
  for(let i=n-1;i>=0;i--)for(let j=m-1;j>=0;j--)L[i*w+j]=xm[i]===ym[j]?L[(i+1)*w+j+1]+1:Math.max(L[(i+1)*w+j],L[i*w+j+1]);
  const ops=[];for(let i=0;i<s;i++)ops.push([" ",x[i]]);
  let i=0,j=0;
  while(i<n&&j<m){if(xm[i]===ym[j]){ops.push([" ",xm[i]]);i++;j++}else if(L[(i+1)*w+j]>=L[i*w+j+1])ops.push(["-",xm[i++]]);else ops.push(["+",ym[j++]])}
  while(i<n)ops.push(["-",xm[i++]]);while(j<m)ops.push(["+",ym[j++]]);
  for(let k=e;k>0;k--)ops.push([" ",x[x.length-k]]);
  return ops;
}
function diffView(ops,context){      // only the changed lines with a little around them; long unchanged stretches become "… N unchanged lines"
  const keep=new Array(ops.length).fill(false);
  ops.forEach((o,i)=>{if(o[0]!==" ")for(let k=Math.max(0,i-context);k<=Math.min(ops.length-1,i+context);k++)keep[k]=true});
  const out=[];let hidden=0;
  ops.forEach((o,i)=>{if(keep[i]){if(hidden){out.push({gap:hidden});hidden=0}out.push({t:o[0],s:o[1]})}else hidden++});
  if(hidden)out.push({gap:hidden});
  return out;
}
/* HIST-PURE-END */
PL.hist={runId:"",docs:{},sig:""};
async function loadHistory(){
  const r=PL.run;if(!r||!r.docs)return;
  if(PL.hist.runId!==r.id)PL.hist={runId:r.id,docs:{},sig:""};
  const last=Math.max(0,...(r.rounds||[]).map(x=>x.n)),running=r.state==="running";
  const want=r.docs.filter(n=>{const m=/^rounds\/(\d+)\/(draft|decisions|review-[A-Za-z0-9._-]+)\.md$/.exec(n);return m&&(PL.hist.docs[n]===undefined||(running&&+m[1]>=last))});
  await Promise.all(want.map(async n=>{try{const d=await get("/api/council/doc?run="+encodeURIComponent(r.id)+"&name="+encodeURIComponent(n));if(d.ok)PL.hist.docs[n]=d.text}catch(e){}}));
}
function drawHistory(){
  const box=$("#pl-history");if(!box)return;const r=PL.run,H=PL.hist.docs;
  if(!r||!(r.rounds||[]).length||!Object.keys(H).length){box.innerHTML="";PL.hist.sig="";return}
  const sig=[r.id,r.state,...Object.keys(H).sort().map(k=>k+":"+H[k].length)].join("|");
  if(sig===PL.hist.sig)return;PL.hist.sig=sig;      // redrawing would close the sections you opened
  const ux=r.kind==="ux",lines=t=>t?t.split(/\r?\n/).length:0,kb=t=>Math.max(1,Math.round(t.length/1024));
  const naming=id=>({claude:"Claude",codex:"Codex",copilot:"GitHub Copilot",opencode:"OpenCode"}[id]||id);
  const badge={accepted:'<span class="ok">accepted</span>',rejected:'<span class="bad">rejected</span>',deferred:'<span class="warnc">deferred</span>',other:'<span class="mute">noted</span>'};
  const rounds=(r.rounds||[]).map(rd=>{
    const n=rd.n,draft=H["rounds/"+n+"/draft.md"],prev=n>1?H["rounds/"+(n-1)+"/draft.md"]:null,dec=H["rounds/"+n+"/decisions.md"];
    let h='<div class="histround"><h3>Round '+n+'</h3>';
    if(n===1){
      h+=draft?'<p>The first '+(ux?"findings":"plan")+' ('+lines(draft)+' lines, '+kb(draft)+' KB). <button data-doc="rounds/1/draft.md">Read it</button></p>':'<p class="mute">The first draft is being written…</p>';
    }else{
      const rows=dec?parseDecisions(dec):[];
      if(rows.length){
        const cnt={accepted:0,rejected:0,deferred:0,other:0};rows.forEach(x=>cnt[decisionKind(x.decision)]++);
        h+='<p><b>The lead answered the reviewers of round '+(n-1)+':</b> '+cnt.accepted+' accepted, '+cnt.rejected+' rejected'+(cnt.deferred?", "+cnt.deferred+" left for you":"")+(cnt.other?", "+cnt.other+" noted":"")+' (of '+rows.length+' points).</p>'
          +'<ul class="histdec">'+rows.map(x=>'<li><span class="who">'+esc(x.who?naming(x.who):"")+'</span> '+badge[decisionKind(x.decision)]+' <span class="point">'+esc(x.point)+'</span><div class="mute small">'+esc(x.reason)+'</div></li>').join("")+'</ul>';
      }else if(dec)h+='<p class="mute">The lead\'s answers to the reviewers (not in a table):</p><pre class="doc" tabindex="0" aria-label="Decisions, round '+n+'">'+esc(dec)+'</pre>';
      if(draft&&prev){
        const ops=lineDiff(prev,draft);
        if(!ops)h+='<p class="mute">The '+(ux?"findings":"plan")+' was rewritten too much to compare line by line. <button data-doc="rounds/'+n+'/draft.md">Read round '+n+'</button></p>';
        else{
          const add=ops.filter(o=>o[0]==="+").length,del=ops.filter(o=>o[0]==="-").length;
          h+='<details><summary>What changed in the '+(ux?"findings":"plan")+': '+add+' lines added, '+del+' removed <span class="mute small">(round '+(n-1)+' to round '+n+')</span></summary><div class="diff" role="group" aria-label="Changes from round '+(n-1)+' to round '+n+'">'
            +(add||del?diffView(ops,1).map(v=>v.gap?'<div class="dl gap">… '+v.gap+' unchanged line'+(v.gap===1?"":"s")+'</div>':'<div class="dl '+(v.t==="+"?"add":v.t==="-"?"del":"")+'"><span aria-hidden="true">'+(v.t==="+"?"+ ":v.t==="-"?"− ":"  ")+'</span>'+(v.t==="+"?'<span class="sr">added: </span>':v.t==="-"?'<span class="sr">removed: </span>':"")+esc(v.s)+'</div>').join(""):'<div class="dl gap">No change.</div>')
            +'</div></details>';
        }
      }
    }
    const reviews=Object.keys(H).filter(k=>k.startsWith("rounds/"+n+"/review-")).sort();
    if(reviews.length)h+='<div class="mute small" style="margin-top:6px">What the reviewers said about round '+n+':</div>'+reviews.map(k=>{
      const who=k.replace(/^.*review-/,"").replace(/\.md$/,""),rv=(rd.reviews||[]).find(v=>v.provider===who),t=rv&&rv.state==="done"?(rv.verdict==="APPROVE"?"approves":"wants "+(rv.points||"some")+" change"+(rv.points===1?"":"s")):"";
      return'<details><summary>'+esc(naming(who))+(t?' <span class="mute small">'+esc(t)+'</span>':"")+'</summary><pre class="doc" tabindex="0" aria-label="Review by '+esc(naming(who))+', round '+n+'">'+esc(H[k])+'</pre></details>'}).join("");
    return h+'</div>';
  }).join("");
  setLiveHTML(box,'<div class="card"><h2 style="margin-top:0">How this '+(ux?"review":"plan")+' changed</h2><p class="mute small" style="margin:0 0 6px">Every round, in order: what the AI wrote, what the reviewers asked for, what the lead accepted or rejected, and the lines that changed because of it. The result is under "'+(ux?"Final findings":"Final plan")+'" above.</p>'+rounds+'</div>');
  box.querySelectorAll("[data-doc]").forEach(b=>b.onclick=async()=>{await loadDoc(b.dataset.doc);drawRun();$("#pl-run").scrollIntoView({block:"start"})});
}

/* ------------------------------------------------------------ what the page measures about itself, for the design review */
function lum(c){const m=/rgba?\((\d+)[ ,]+(\d+)[ ,]+(\d+)(?:[ ,/]+([\d.]+))?/.exec(c);if(!m)return null;const a=m[4]===undefined?1:+m[4];const f=v=>{v/=255;return v<=0.03928?v/12.92:Math.pow((v+0.055)/1.055,2.4)};return{l:0.2126*f(+m[1])+0.7152*f(+m[2])+0.0722*f(+m[3]),a}}
function bgOf(el,doc){let e=el;while(e&&e.nodeType===1){const c=getComputedStyle(e).backgroundColor,l=lum(c);if(l&&l.a>0.95)return l.l;e=e.parentElement}const b=lum(getComputedStyle(doc.body).backgroundColor);return b&&b.a>0.5?b.l:1}
function nameOf(el){return(el.getAttribute("aria-label")||(el.labels&&el.labels[0]&&el.labels[0].textContent)||el.textContent||el.title||el.getAttribute("placeholder")||el.value||"").trim().replace(/\s+/g," ").slice(0,60)}
function visible(el){const r=el.getBoundingClientRect(),s=getComputedStyle(el);return r.width>0&&r.height>0&&s.visibility!=="hidden"&&s.display!=="none"}
function describeRoot(root,win,label){
  const doc=root.ownerDocument,out=["## "+label,""];
  const hs=[...root.querySelectorAll("h1,h2,h3")].filter(visible).map(h=>h.textContent.trim()).filter(Boolean);
  if(hs.length)out.push("Headings: "+hs.slice(0,25).join(" | "));
  const ctr=[...root.querySelectorAll("button,a[href],input,select,textarea,summary,[role=button]")].filter(visible);
  out.push("Visible controls: "+ctr.length+". Buttons and links: "+ctr.filter(c=>/^(BUTTON|A|SUMMARY)$/.test(c.tagName)||c.getAttribute("role")==="button").map(nameOf).filter(Boolean).slice(0,40).join(" | "));
  const unnamed=ctr.filter(c=>!nameOf(c));out.push("Controls with no accessible name: "+unnamed.length+unnamed.slice(0,6).map(c=>" ["+c.tagName.toLowerCase()+(c.id?"#"+c.id:"")+"]").join(""));
  const noLabel=ctr.filter(c=>/^(INPUT|SELECT|TEXTAREA)$/.test(c.tagName)&&c.type!=="hidden"&&!(c.labels&&c.labels.length)&&!c.getAttribute("aria-label"));out.push("Inputs with no label (placeholder or title only): "+noLabel.length+noLabel.slice(0,6).map(c=>" ["+c.tagName.toLowerCase()+(c.id?"#"+c.id:"")+(c.placeholder?" placeholder="+JSON.stringify(c.placeholder):"")+"]").join(""));
  const small=ctr.filter(c=>{const r=c.getBoundingClientRect();return r.width<24||r.height<24});out.push("Controls smaller than 24x24 px: "+small.length+small.slice(0,8).map(c=>" ["+nameOf(c)+" "+Math.round(c.getBoundingClientRect().width)+"x"+Math.round(c.getBoundingClientRect().height)+"]").join(""));
  const bad=new Map();
  root.querySelectorAll("*").forEach(el=>{if(!visible(el))return;const own=[...el.childNodes].some(n=>n.nodeType===3&&n.textContent.trim());if(!own)return;const s=getComputedStyle(el),fg=lum(s.color);if(!fg)return;const bg=bgOf(el,doc);const L1=Math.max(fg.l,bg),L2=Math.min(fg.l,bg),ratio=(L1+0.05)/(L2+0.05);const px=parseFloat(s.fontSize),bold=parseInt(s.fontWeight)>=700,large=px>=24||(px>=18.66&&bold);if(ratio<(large?3:4.5)){const k=el.textContent.trim().slice(0,40);if(!bad.has(k))bad.set(k,ratio.toFixed(2))}});
  out.push("Text below WCAG AA contrast (4.5, or 3 for large text): "+bad.size+[...bad.entries()].slice(0,10).map(([k,v])=>" ["+JSON.stringify(k)+" "+v+":1]").join(""));
  const text=(root.innerText||"").replace(/\n{3,}/g,"\n\n").trim();out.push("","Text on screen:","```",text.slice(0,3500),"```","");return out;
}
async function responsiveChecks(){
  const out=["## Layout at other widths (the app loaded in a frame)",""];
  for(const w of [375,768]){
    const fr=document.createElement("iframe");fr.setAttribute("aria-hidden","true");fr.tabIndex=-1;fr.style.cssText="position:fixed;left:-20000px;top:0;border:0;width:"+w+"px;height:900px";fr.src="/";document.body.appendChild(fr);
    await new Promise(r=>{fr.onload=r;setTimeout(r,8000)});await sleep(3000);
    try{const iw=fr.contentWindow,d=fr.contentDocument;
      for(const t of ["overview","tasks","setup"]){try{iw.showTab(t)}catch(e){}await sleep(700);
        const over=[...d.querySelectorAll("body *")].filter(e=>{const r=e.getBoundingClientRect();return r.width>0&&r.right>w+1&&getComputedStyle(e).position!=="fixed"}).slice(0,6).map(e=>e.tagName.toLowerCase()+(e.id?"#"+e.id:"")+(e.className&&typeof e.className==="string"?"."+e.className.split(" ")[0]:"")+" ("+Math.round(e.getBoundingClientRect().right)+"px)");
        out.push("- "+w+"px wide, "+t+" tab: page scroll width "+d.documentElement.scrollWidth+"px"+(d.documentElement.scrollWidth>w+1?" (SIDEWAYS SCROLL)":" (fits)")+(over.length?"; wider than the screen: "+over.join(", "):""))}
    }catch(e){out.push("- "+w+"px: could not be measured ("+e.message+")")}
    fr.remove();
  }
  return out;
}
async function collectUiSnapshot(){
  const keep=TAB,out=["# What the page measured about itself","","Screen "+innerWidth+"x"+innerHeight+" px, "+(matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light")+" theme. Measured in a real browser; nobody looked at the pictures.",""];
  out.push("## Page-wide",""+"Page title: "+document.title,"Language attribute on <html>: "+(document.documentElement.lang||"(none)"),"Landmarks: main="+document.querySelectorAll("main,[role=main]").length+", nav="+document.querySelectorAll("nav,[role=navigation]").length+", header="+document.querySelectorAll("header").length,"");
  const names={overview:"Overview tab",plan:"Plan tab",tasks:"Tasks tab",setup:"AIs & settings tab"};
  for(const t of ["overview","plan","tasks","setup"]){showTab(t);await sleep(900);out.push(...describeRoot($("#tab-"+t),window,names[t]))}
  showTab(keep);
  out.push(...await responsiveChecks());
  return out.join("\n").slice(0,190000);
}


/* ------------------------------------------------------------ talk it through: speak or type, the primary AI answers (and asks questions back), and the conversation becomes a plan */
const TK={voice:(function(){try{return localStorage.getItem("relay.talk.voice")==="azure"?"azure":"device"}catch(e){return"device"}})(),id:"",msgs:[],busy:false,listening:false,loop:false,lang:"",speak:false,hands:false,rec:null,past:[],stt:undefined,webBroken:false,mode:"",live:null,wh:null,whisperHeard:false,pollTimer:null,polling:false,pending:[],speaking:false,muteUntil:0};
const TK_LANGS=[["auto","Auto: Shqip + English (Whisper)"],["en-US","English"],["sq-AL","Shqip (Albanian)"],["mk-MK","Македонски (Macedonian)"],["de-DE","Deutsch"],["tr-TR","Türkçe"]];
function tkStore(k,v){try{if(v===undefined)return localStorage.getItem("relay.talk."+k);localStorage.setItem("relay.talk."+k,v)}catch(e){return null}}
function tkSupported(){return !!(window.SpeechRecognition||window.webkitSpeechRecognition)}
function tkSay(text,cls){const n=$("#tk-status");if(n){n.className="small "+(cls||"mute");n.textContent=text}}
function tkMic(){const b=$("#tk-mic");if(!b)return;b.setAttribute("aria-pressed",String(TK.listening));b.classList.toggle("listening",TK.listening);b.querySelector("span").textContent=TK.listening?"Listening… tap to stop":"Talk"}
function tkLog(){
  const box=$("#tk-log");if(!box)return;
  box.innerHTML=TK.msgs.length?TK.msgs.map(m=>`<div class="tkmsg ${m.role==="owner"?"me":"ai"}"><div class="tkwho">${m.role==="owner"?"You":esc(m.ai||"AI")}</div>${m.streaming&&!m.text?'<span class="spin" aria-hidden="true"></span> thinking\u2026':esc(String(m.text).replace(/\*\*|`/g,""))}</div>`).join("")+"":
    '<p class="mute" style="margin:0">Press <b>Talk</b> and say what you want, or type it. The AI answers and asks you questions, and when you are done you can turn the conversation into a plan.</p>';
  box.scrollTop=box.scrollHeight;
  const go=$("#pl-start");if(go&&PL.kind==="talk")go.disabled=!TK.msgs.some(m=>m.role==="ai")||PL.busy||TK.busy;
}
function drawTalk(){
  const box=$("#pl-talk");if(!box)return;
  if(!TK.lang)TK.lang=tkStore("lang")||((navigator.language||"en-US").startsWith("sq")?"sq-AL":(navigator.language||"").startsWith("mk")?"mk-MK":"en-US");
  TK.speak=tkStore("speak")!=="0";                  // on unless the owner turned it off: a spoken conversation should answer aloud
  if(window.speechSynthesis)speechSynthesis.getVoices();                            // the browser loads its voice list on the first call; ask now so it is ready when the first reply arrives
  box.innerHTML=`<div id="tk-log" class="tklog" role="log" aria-live="polite" aria-label="Conversation"></div>
    <div class="row2" style="margin-top:10px;flex-wrap:nowrap">
      <button id="tk-mic" class="pri micbtn" type="button" aria-pressed="false" ${tkSupported()?"":'title="Voice input is not available in this window"'}><svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><rect x="9" y="3" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg> <span>Talk</span></button>
      <input id="tk-text" type="text" style="flex:1;min-width:0" placeholder="Speak, or type here and press Enter" aria-label="What you want to say" autocomplete="off">
      <button id="tk-send" type="button">Send</button></div>
    <div class="row2 small" style="margin-top:8px">
      <label>Language <select id="tk-lang" aria-label="Speaking language">${TK_LANGS.map(([c,n])=>`<option value="${c}" ${c===TK.lang?"selected":""}>${esc(n)}</option>`).join("")}</select></label>
      <label><input type="checkbox" id="tk-speak" ${TK.speak?"checked":""}> Read the replies aloud</label>
      <label>Voice <select id="tk-voice" aria-label="Which voice reads the replies"><option value="device" ${TK.voice!=="azure"?"selected":""}>This computer's voice</option><option value="azure" ${TK.voice==="azure"?"selected":""}>Azure neural voice (your own account)</option></select></label>
      <button id="tk-stopvoice" type="button" style="display:none">Stop voice</button>
      <button id="tk-new" type="button">New conversation</button></div>
    <div id="tk-azure"></div>
    <p id="tk-status" class="small mute" role="status" style="margin:8px 0 0"></p>
    <p id="tk-note" class="mute small" style="margin:4px 0 0">Your words go to the AI you choose below, the same as anything else you ask it.</p>
    <div id="tk-past"></div>`;
  tkLog();tkPast();tkSttStatus();tkAzureDraw();
  $("#tk-mic").onclick=tkListen;
  $("#tk-voice").onchange=e=>{tkCancelVoice();TK.voice=e.target.value==="azure"?"azure":"device";tkStore("voice",TK.voice);tkAzureDraw()};
  $("#tk-stopvoice").onclick=()=>{tkStopSpeaking();tkSay("Stopped.","mute")};$("#tk-send").onclick=()=>tkSend();
  $("#tk-text").onkeydown=e=>{if(e.key==="Enter"){e.preventDefault();tkSend()}};
  $("#tk-lang").onchange=async e=>{
    TK.lang=e.target.value;tkStore("lang",TK.lang);TK.stt=undefined;
    const wasLive=TK.mode==="live";if(wasLive)tkStop();                       // the listener was started for the old language
    await tkSttStatus();if(wasLive)tkListen()};
  $("#tk-speak").onchange=e=>{TK.speak=e.target.checked;tkStore("speak",TK.speak?"1":"0");if(!TK.speak)tkCancelVoice()};
  $("#tk-new").onclick=()=>{tkStop();TK.id="";TK.msgs=[];tkLog();tkSay("");$("#tk-text").value=""};
}
function tkStop(){tkPttCancel();TK.loop=false;clearInterval(TK.pollTimer);TK.pollTimer=null;if(TK.wh){TK.wh.stop();TK.wh=null}if(TK.mode==="live"){TK.live=null;try{post("/api/speech/live/stop",{})}catch(e){}}TK.mode="";if(TK.rec){try{TK.rec.onend=null;TK.rec.abort()}catch(e){}TK.rec=null}TK.listening=false;tkCancelVoice();tkMic()}
function tkListenWeb(){
  const SR=window.SpeechRecognition||window.webkitSpeechRecognition;
  if(TK.listening){tkStop();tkSay("");return}
  if(!SR){tkSay("Voice input is not available in this window. Type in the box, or press Windows+H to dictate into it.","bad");$("#tk-text").focus();return}
  tkCancelVoice();                // so it does not hear its own voice
  const r=new SR();r.lang=TK.lang;r.interimResults=true;r.continuous=false;r.maxAlternatives=1;
  let heard="";
  r.onstart=()=>{TK.listening=true;tkMic();tkSay("Listening… speak now.","mute")};
  r.onresult=e=>{let interim="";for(let i=e.resultIndex;i<e.results.length;i++){const t=e.results[i][0].transcript;if(e.results[i].isFinal)heard+=t;else interim+=t}
    const n=$("#tk-text");if(n)n.value=(heard+interim).trim()};
  r.onerror=e=>{TK.loop=false;
    if(e.error==="network"||e.error==="service-not-allowed")TK.webBroken=true;   // this window has no online speech service (Edge WebView2 never has): not an internet or permission problem
    const m={"not-allowed":"The microphone is blocked. Allow it for this window, or type instead.","service-not-allowed":"This window has no speech service. Type instead, or press Windows+H to dictate.","audio-capture":"No microphone was found.","network":"This window has no online speech service (it is not your internet or a permission). Type instead, or press Windows+H to dictate.","no-speech":"I did not hear anything. Tap Talk and try again.","aborted":""};
    tkSay(m[e.error]!==undefined?m[e.error]:"Voice input stopped: "+e.error,e.error==="aborted"?"mute":"bad")};
  r.onend=()=>{TK.listening=false;TK.rec=null;tkMic();const n=$("#tk-text"),t=n?n.value.trim():"";if(t)tkSend();else if(TK.mode==="web"&&TK.loop&&PL.kind==="talk"&&TAB==="plan")setTimeout(()=>{if(TK.mode==="web"&&TK.loop&&!TK.listening&&!TK.busy)tkListenWeb()},300)};
  TK.rec=r;try{r.start()}catch(e){tkSay("Could not start the microphone: "+e.message,"bad")}
}
/* ------------------------------------------------------------ live voice: the app listens to the microphone itself (Windows' own recognizer) and streams the words here as they are spoken */
function tkClean(t){return String(t||"").replace(/\s+/g," ").trim()}
/* SPEECH-PURE-BEGIN */
function tkRms(f32){let s=0;for(let i=0;i<f32.length;i++)s+=f32[i]*f32[i];return Math.sqrt(s/Math.max(1,f32.length))}
function tkDownsample(f32,inRate,outRate){
  if(inRate<=outRate)return f32;
  const ratio=inRate/outRate,n=Math.floor(f32.length/ratio),out=new Float32Array(n);
  for(let i=0;i<n;i++){const a=Math.floor(i*ratio),b=Math.min(f32.length,Math.floor((i+1)*ratio));let t=0;for(let j=a;j<b;j++)t+=f32[j];out[i]=t/Math.max(1,b-a)}
  return out}
function tkWavBytes(samples,rate){                      // 16 bit mono PCM in a WAV container
  const n=samples.length,buf=new ArrayBuffer(44+n*2),v=new DataView(buf),w=(o,t)=>{for(let i=0;i<t.length;i++)v.setUint8(o+i,t.charCodeAt(i))};
  w(0,"RIFF");v.setUint32(4,36+n*2,true);w(8,"WAVE");w(12,"fmt ");v.setUint32(16,16,true);v.setUint16(20,1,true);v.setUint16(22,1,true);
  v.setUint32(24,rate,true);v.setUint32(28,rate*2,true);v.setUint16(32,2,true);v.setUint16(34,16,true);w(36,"data");v.setUint32(40,n*2,true);
  for(let i=0;i<n;i++){const x=Math.max(-1,Math.min(1,samples[i]));v.setInt16(44+i*2,x<0?x*0x8000:x*0x7fff,true)}
  return new Uint8Array(buf)}
/* What is read aloud is not what is shown: ONE cleanup step for the reply as it streams in and for the finished reply (so both are spoken the same way). The text on the screen is
   never changed. Formatting marks, code blocks, raw addresses and decorative symbols are dropped; link labels, words inside brackets, numbers, task ids, names and "not" stay.
   final=false: the end of the text is still arriving, so a half-written link at the end is held back instead of being read out. A code block that is not closed is code, too. */
function tkSpeechText(text,final){
  let t=String(text).replace(/\r/g,"");
  t=t.replace(/```[\s\S]*?```/g," ").replace(/~~~[\s\S]*?~~~/g," ").replace(/(```|~~~)[\s\S]*$/,"");
  t=t.replace(/!\[([^\]]*)\]\([^)]*\)/g,"$1").replace(/\[([^\]]+)\]\([^)\s]*(?:\s+"[^"]*")?\)/g,"$1");
  if(!final)t=t.replace(/!?\[[^\]\n]*\]\([^)\n]*$/,"").replace(/!?\[[^\]\n]*$/,"");
  t=t.replace(/(?:https?:\/\/|www\.)[^\s)>\]]+/gi,"");
  t=t.replace(/(?<![\w.:])(?:[A-Za-z]:)?(?:[\\/][\w.\-]+){2,}[\\/]?/g,m=>{const p=m.split(/[\\/]/).filter(Boolean);return p[p.length-1]||""});
  t=t.replace(/`([^`\n]+)`/g,"$1").replace(/`+/g,"");
  t=t.replace(/^[ \t]*[|:\-\s]*-[|:\-\s]*$/gm,"").replace(/^[ \t]*\|/gm,"").replace(/\|[ \t]*$/gm,"").replace(/\|/g,", ");
  t=t.replace(/^[ \t]*#{1,6}[ \t]*/gm,"").replace(/^[ \t]*>[ \t]?/gm,"").replace(/^[ \t]*(?:[-*+•]|\d{1,3}[.)])[ \t]+/gm,"");
  t=t.replace(/(\*\*|__)(.+?)\1/g,"$2").replace(/(^|[^\w*])\*(?!\s)([^*\n]+?)\*(?![\w*])/g,"$1$2").replace(/(^|[^\w])_(?!\s)([^_\n]+?)_(?![\w])/g,"$1$2").replace(/\*+/g,"");
  t=t.replace(/[\u{1F000}-\u{1FAFF}\u{2190}-\u{21FF}\u{2300}-\u{23FF}\u{2600}-\u{27BF}\u{2B00}-\u{2BFF}\u{FE0F}\u{200D}]/gu,"");
  t=t.replace(/([^.!?:;,…\s])[ \t]*\n+[ \t]*/g,"$1. ").replace(/\s+/g," ");
  if(!final)t=t.replace(/\s*\([^()]{0,200}$/,"");                                      // a bracket still open at the end: wait for it to close, or it would be read differently than the finished reply
  t=t.replace(/\s*\(([^()]*)\)/g,", $1,").replace(/[()]/g," ");
  t=t.replace(/(,\s*){2,}/g,", ").replace(/\s+([,.!?…])/g,"$1").replace(/,\s*([.!?…])/g,"$1").replace(/^[\s,.]+/,"").replace(/\.{2,}(?!\.)/g,".").replace(/\s+/g," ");
  return t.trim()}
/* The spoken sentences of a reply: the cleaned text cut at . ! ? (not inside 3.5 or v1.2). While streaming, the last piece may still be growing, so the caller speaks all but the last. */
function tkSpeechParts(text,final){return tkSpeechText(text,final).split(/(?<=[.!?…])\s+/).map(x=>x.trim()).filter(x=>/[\p{L}\p{N}]/u.test(x))}
function tkSplitSentences(t){                           // the reply is spoken sentence by sentence: the first sentence starts at once and the voice can be cut between sentences
  const parts=String(t).replace(/\s+/g," ").trim().match(/[^.!?\u2026]+[.!?\u2026]*(\s|$)/g)||[String(t)];return parts.map(x=>x.trim()).filter(Boolean)}
function tkReplyLang(text,fallback){                    // the language of the reply, so the voice matches it
  if(/[\u0400-\u04FF]/.test(text))return"mk";
  if(/[\u00eb\u00e7\u00cb\u00c7]|\b(\u00ebsht\u00eb|dhe|nuk|p\u00ebr|nj\u00eb|q\u00eb|jam|mir\u00eb|faleminderit)\b/i.test(text))return"sq";
  return !fallback||fallback==="auto"?"en":String(fallback).split("-")[0].toLowerCase()}
function tkPickVoice(voices,code){return(voices||[]).find(v=>String(v.lang).toLowerCase().startsWith(code))||null}
/* The voice for a language; when Windows has none for it, an English one reads it (and the owner is told once), so a reply is never silent while voices exist. */
function tkVoicePick(voices,code){const exact=tkPickVoice(voices,code);return exact?{voice:exact,exact:true}:{voice:tkPickVoice(voices,"en")||(voices||[])[0]||null,exact:false}}
function tkVadNew(floor){                               // floor: the room's noise level from earlier, so the next sentence needs no new calibration
  return floor?{total:0.4,noise:[],floor,started:false,quiet:0,speech:0}:{total:0,noise:[],floor:0.015,started:false,quiet:0,speech:0}}
function tkVadStep(st,rms,seconds){                      // returns "wait", "end" (spoke, then paused), "nospeech" or "max"
  st.total+=seconds;
  if(st.total<=0.4&&!st.started&&st.noise){st.noise.push(rms);st.floor=Math.max(0.015,3*st.noise.reduce((a,b)=>a+b,0)/st.noise.length);return"wait"}
  if(rms>st.floor){st.started=true;st.quiet=0;st.speech+=seconds}else if(st.started)st.quiet+=seconds;
  if(st.started&&st.quiet>=0.9)return"end";
  if(!st.started&&st.total>8)return"nospeech";
  if(st.total>25)return"max";
  return"wait"}
/* SPEECH-PURE-END */
async function tkSttStatus(){
  const lang=TK.lang;let r=null;try{r=await get("/api/speech/status?lang="+encodeURIComponent(lang))}catch(e){}
  if(lang!==TK.lang)return;TK.stt=r&&r.ok?r:undefined;tkEngineNote()}      // a failed request is tried again on the next Talk press
function tkEngineNote(){
  const n=$("#tk-note");if(!n||!TK.stt)return;const st=TK.stt,l=(st.languages||[]).join(", ");
  const base="Your words go to the AI you choose below, the same as anything else you ask it. ";
  const tip=st.whisper&&st.whisper.installed?" Tip: hold Space (with the cursor outside the text box) to talk and let go to send; your words show while you hold it, and the AI's voice stops when you press. ":"";
  n.textContent=base+tip+(st.ready&&st.engine==="whisper"?"Press Talk once and just speak: each sentence is sent when you pause (a second or two to understand it). Listening uses Whisper, which runs on this computer.":
    st.ready?"Press Talk once and just speak: your words appear as you say them and are sent when you pause. Listening uses the speech recognizer built into Windows, offline.":
    st.whisperCanServe&&st.whisper&&!st.whisper.installed?"Windows cannot understand this language. Press Talk to set up Whisper (about "+Math.round(st.whisper.downloadBytes/1048576)+" MB, once), which runs on this computer.":
    l?"Windows can listen in "+l+", not in this language: pick that one, or type (Windows+H also dictates into the box).":
    tkSupported()?"Talk uses this window's speech service if it has one.":"Voice input is not available here: type, or press Windows+H to dictate into the box.")}
async function tkListen(){
  if(TK.listening){tkStop();tkSay("");return}
  if(TK.stt===undefined)await tkSttStatus();
  const st=TK.stt||{};
  if(st.ready&&st.engine==="whisper")return tkWhisperStart();
  if(st.ready)return tkLiveStart();
  if(!st.ready&&st.whisperCanServe&&st.whisper&&!st.whisper.installed)return tkOfferWhisper();
  if(tkSupported()&&!TK.webBroken){TK.mode="web";TK.loop=true;return tkListenWeb()}
  const l=((TK.stt||{}).languages||[]).join(", ");
  tkSay(l?"Windows can listen in "+l+", not in this language. Pick that language, or type (Windows+H also dictates into the box).":"Voice input is not available in this window. Type in the box, or press Windows+H to dictate into it.","bad");
  $("#tk-text").focus()}
async function tkLiveStart(){
  tkCancelVoice();
  let r;try{r=await post("/api/speech/live/start",{lang:TK.lang})}catch(e){r={ok:false,error:e.message}}
  if(!r.ok){tkSay(r.error||"Could not start listening.","bad");return}
  TK.mode="live";TK.live={n:0,quiet:0};TK.pending=[];TK.listening=true;tkMic();
  tkSay("Listening… just talk. I send it when you pause.","mute");
  clearInterval(TK.pollTimer);TK.pollTimer=setInterval(tkPoll,250)}
async function tkPoll(){
  if(TK.polling||!TK.live)return;
  if(typeof TAB!=="undefined"&&TAB!=="plan"||PL.kind!=="talk"){tkStop();return}        // never leave the microphone open on another tab
  TK.polling=true;
  const live=TK.live;                                                          // the session this request belongs to
  try{
    const r=await get("/api/speech/live/events?since="+live.n);
    if(TK.live!==live)return;                                                  // stopped (or restarted) meanwhile: old words must not reach the new session
    live.n=r.next;
    for(const ev of r.events)tkLiveEvent(ev);
    if(!r.running&&TK.listening&&TK.mode==="live"){tkStop();tkSay("Listening stopped. Press Talk to start again.","mute")}
  }catch(e){}finally{TK.polling=false}}
function tkLiveEvent(ev){
  const box=$("#tk-text");if(!box)return;
  if(ev.t==="error"){const m={"no-recognizer":"Windows has no speech recognizer for this language."};tkStop();
    tkSay(m[ev.code]||("Listening failed: "+(ev.message||"unknown error")+". If it mentions the microphone, switch on Settings > Privacy & security > Microphone > Let desktop apps access your microphone."),"bad");return}
  if(TK.speaking||Date.now()<TK.muteUntil)return;                                          // the AI is talking: do not hear it
  if(ev.t==="hyp"){if(!TK.busy)box.value=tkClean(ev.text);return}
  if(ev.t==="final"){
    const t=tkClean(ev.text);if(!t)return;
    if(TK.busy){TK.pending.push(t);box.value=tkClean(TK.pending.join(" "));return}          // said while the AI was still answering: sent next
    box.value=t;tkSend()}}
async function tkOfferWhisper(){
  const st=TK.stt||{},w=st.whisper||{},mb=Math.round((w.downloadBytes||0)/1048576),name=((TK_LANGS.find(l=>l[0]===TK.lang)||[])[1])||TK.lang;
  const files=(w.files||[]).map(f=>"• "+f.name+" ("+(f.bytes/1048576).toFixed(1)+" MB) from "+new URL(f.url).hostname).join("\n");
  const ok=await RelayDialog.ask({heading:"Set up speech for "+name+"?",action:"Download and set up",
    detail:"Windows cannot understand this language. Agent Relay can use Whisper instead, a speech model that runs on this computer, so nothing you say leaves it.\n\nOne-time download, about "+mb+" MB:\n"+files+"\n\nEach file is checked against a fixed checksum, and nothing is installed if it does not match. It takes a minute or two."});
  if(!ok)return;
  tkSay("Starting the download…","mute");
  let r;try{r=await post("/api/speech/whisper/install",{})}catch(e){r={ok:false,error:e.message}}
  if(!r.ok){tkSay(r.error||"Could not start the download.","bad");return}
  for(;;){
    await sleep(1000);let w2=null;try{w2=await get("/api/speech/whisper")}catch(e){}
    if(!w2||!w2.ok)continue;const i=w2.install||{};
    if(i.state==="error"){tkSay("Setup failed: "+i.error,"bad");return}
    if(i.state==="done"||w2.installed)break;
    tkSay((i.step||"Working")+(i.total?" … "+Math.round(i.done/1048576)+" of "+Math.round(i.total/1048576)+" MB":"…"),"mute")}
  TK.stt=undefined;await tkSttStatus();tkSay("Speech is set up. Press Talk.","ok")}
async function tkWhisperStart(){
  if(!navigator.mediaDevices||!navigator.mediaDevices.getUserMedia){tkSay("This window cannot use the microphone. Type instead.","bad");return}
  tkCancelVoice();
  let stream;try{stream=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true}})}catch(e){tkSay(tkMicError(e),"bad");return}
  const AC=window.AudioContext||window.webkitAudioContext,ctx=new AC(),src=ctx.createMediaStreamSource(stream),proc=ctx.createScriptProcessor(4096,1,1),mute=ctx.createGain();
  mute.gain.value=0;let chunks=[],st=tkVadNew();const lang=TK.lang;TK.pending=[];
  const send=async(parts,speechSeconds)=>{
    if(speechSeconds<0.3)return;                                              // a cough or a click is not a sentence
    const total=parts.reduce((a,c)=>a+c.length,0),all=new Float32Array(total);let o=0;for(const c of parts){all.set(c,o);o+=c.length}
    const wav=tkWavBytes(tkDownsample(all,ctx.sampleRate,16000),Math.min(16000,ctx.sampleRate));
    tkSay("Understanding…","mute");
    let r;try{const res=await fetch("/api/speech/transcribe?lang="+encodeURIComponent(lang),{method:"POST",headers:{"Content-Type":"audio/wav"},body:wav});r=await res.json()}catch(e){r={ok:false,error:e.message}}
    if(TK.mode!=="whisper")return;
    if(!r.ok){if(r.code==="no-speech"){tkSay("Listening… just talk. I send it when you pause.","mute");return}tkSay(r.error||"Could not understand that.","bad");return}
    tkSay("Listening… just talk. I send it when you pause.","mute");
    const t=tkClean(r.text),box=$("#tk-text");if(!t||!box)return;
    if(TK.busy){TK.pending.push(t);box.value=tkClean(TK.pending.join(" "));return}
    box.value=t;tkSend()};
  proc.onaudioprocess=e=>{
    if(TK.mode!=="whisper")return;
    const d=new Float32Array(e.inputBuffer.getChannelData(0));
    if(TK.speaking||Date.now()<TK.muteUntil){chunks=[];st=tkVadNew(st.floor);return}        // the AI is talking: do not hear it
    const r=tkVadStep(st,tkRms(d),d.length/ctx.sampleRate);
    chunks.push(d);if(!st.started&&chunks.length>3)chunks.shift();                            // keep a little before the first word
    if(r==="end"||r==="max"){const parts=chunks,sp=st.speech;chunks=[];st=tkVadNew(st.floor);send(parts,sp)}
    else if(r==="nospeech"){chunks=[];st=tkVadNew(st.floor)}
    else if(st.started&&!TK.whisperHeard){TK.whisperHeard=true;tkSay("Listening… hearing you.","mute")}
    if(!st.started)TK.whisperHeard=false};
  src.connect(proc);proc.connect(mute);mute.connect(ctx.destination);
  TK.wh={stop:()=>{try{proc.onaudioprocess=null;proc.disconnect();src.disconnect();stream.getTracks().forEach(t=>t.stop());ctx.close()}catch(e){}}};
  TK.mode="whisper";TK.listening=true;tkMic();tkSay("Listening… just talk. I send it when you pause.","mute");
  clearInterval(TK.pollTimer);TK.pollTimer=setInterval(()=>{if(typeof TAB!=="undefined"&&TAB!=="plan"||PL.kind!=="talk")tkStop()},1000)}
function tkFlushPending(){
  if(TK.busy||!TK.pending||!TK.pending.length)return;
  const box=$("#tk-text");if(!box)return;box.value=tkClean(TK.pending.join(" "));TK.pending=[];tkSend()}
function tkVoice(code){return tkVoicePick((window.speechSynthesis&&speechSynthesis.getVoices())||[],code)}
function tkVoiceTell(code,haveAny){
  if(TK.noVoiceTold)return;TK.noVoiceTold=true;const name={sq:"Albanian",mk:"Macedonian"}[code]||code;
  tkSay(haveAny?"No "+name+" voice is installed in Windows, so replies are read with an English voice and the pronunciation will be off. Add one in Settings > Time & language > Speech.":"Windows reports no voices at all, so replies cannot be read aloud. Add one in Settings > Time & language > Speech.","warn")}
function tkSpeak(text,done){
  if(!TK.speak||!window.speechSynthesis){done&&done();return}
  const code=tkReplyLang(text,TK.lang),pick=tkVoice(code),voice=pick.voice;
  if(!voice||!pick.exact)tkVoiceTell(code,!!voice);
  if(!voice){done&&done();return}
  const parts=tkSpeechParts(text,true);let i=0,ended=false;
  TK.speaking=true;if(TK.mode==="live")post("/api/speech/live/mute",{on:true}).catch(()=>{});
  const finish=()=>{if(ended)return;ended=true;TK.speaking=false;TK.muteUntil=Date.now()+2200;if(TK.mode==="live")post("/api/speech/live/mute",{on:false}).catch(()=>{});done&&done()};
  const next=()=>{if(!TK.speaking||i>=parts.length){finish();return}
    const u=new SpeechSynthesisUtterance(parts[i++]);u.voice=voice;u.lang=voice.lang;u.rate=0.95;u.onend=next;u.onerror=finish;speechSynthesis.speak(u)};
  next()}
/* The AI's reply arrives as it is written: it grows in its bubble, and each sentence that is finished is spoken while the rest is still coming. */
function tkSayQueue(sentence){
  if(tkAzureOn()){tkAzureSay(sentence);return}
  if(!TK.speak||!window.speechSynthesis||!sentence)return;
  TK.sq=TK.sq||{q:[],busy:false};TK.sq.q.push(sentence);if(!TK.sq.busy)tkSayNext()}
function tkSayNext(){
  const sq=TK.sq;if(!sq)return;
  if(!sq.q.length){sq.busy=false;if(TK.speaking){TK.speaking=false;TK.muteUntil=Date.now()+2200;if(TK.mode==="live")post("/api/speech/live/mute",{on:false}).catch(()=>{});sq.after&&sq.after();sq.after=null}return}
  const s=sq.q.shift(),code=tkReplyLang(s,TK.lang),pick=tkVoice(code),voice=pick.voice;
  if(!voice||!pick.exact)tkVoiceTell(code,!!voice);
  if(!voice){tkSayNext();return}
  if(!TK.speaking){TK.speaking=true;if(TK.mode==="live")post("/api/speech/live/mute",{on:true}).catch(()=>{})}
  sq.busy=true;const u=new SpeechSynthesisUtterance(s);u.voice=voice;u.lang=voice.lang;u.rate=0.95;
  u.onstart=()=>{if(TK.tm&&TK.tm.spokenMs===null){TK.tm.spokenMs=performance.now()-TK.tm.t0;tkTimingSend()}};
  u.onend=u.onerror=()=>{if(!TK.speaking){sq.q=[];sq.busy=false;return}tkSayNext()};speechSynthesis.speak(u)}
function tkTimingSend(){const m=TK.tm;if(!m||m.sent||m.textMs===null)return;m.sent=true;post("/api/talk/timing",{ai:m.ai,textMs:m.textMs,spokenMs:m.spokenMs,chars:m.chars,speak:m.spokenMs!==null}).catch(()=>{})}
function tkStopSpeaking(){TK.speaking=false;if(TK.sq){TK.sq.q=[];TK.sq.busy=false;TK.sq.after=null}tkCancelVoice()}
async function tkSend(){
  const n=$("#tk-text");if(!n||TK.busy)return;const text=n.value.trim();if(!text)return;
  n.value="";TK.busy=true;const t0=performance.now();TK.msgs.push({role:"owner",text});tkLog();tkSay("");
  let st;try{st=await post("/api/council/talk/start",{id:TK.id,text,ai:(PL.form||{}).drafter||""})}catch(e){st={ok:false,error:e.message}}
  if(!st.ok){TK.busy=false;tkLog();tkSay(st.error||"The AI did not answer.","bad");if(TK.mode==="live")tkFlushPending();return}
  TK.id=st.id;const bubble={role:"ai",text:"",ai:st.ai,streaming:true};TK.msgs.push(bubble);tkLog();
  TK.tm={t0,ai:st.ai||"",textMs:null,spokenMs:null,chars:0,sent:false};         // the time from sending what was said to the first words and the first spoken word, for the Talk timing log
  let spoken=0,j=null,lost=0;const speakingOn=tkCanSpeak();
  const step=r=>{j=r;                                             // one answer from the AI: shows it, speaks the finished sentences; true when it is over
    if(!j.ok&&!j.done){j.done=true}                                 // an explicit failure is final; only a failed request is retried
    if(j.text&&j.text!==bubble.text){if(TK.tm&&TK.tm.textMs===null)TK.tm.textMs=performance.now()-TK.tm.t0;bubble.text=j.text;tkLog()}
    if(j.text&&j.ok&&speakingOn){const parts=tkSpeechParts(j.text,!!(j.done||j.complete)),complete=(j.done||j.complete)?parts.length:parts.length-1;       // the last sentence may still be growing; checked on every answer, the closing marker can arrive alone
      for(;spoken<complete;spoken++)tkSayQueue(parts[spoken])}
    return !!j.done};
  let over=false;
  if(window.EventSource&&!TK.noStream)over=await new Promise(res=>{                  // the reply as it is written (server-sent events); if that fails, ask again and again below
    let es,got=false;try{es=new EventSource("/api/council/talk/stream?job="+encodeURIComponent(st.job))}catch(e){res(false);return}
    es.onmessage=ev=>{let d;try{d=JSON.parse(ev.data)}catch(e){return}got=true;if(step(d)){es.close();res(true)}};
    es.onerror=()=>{es.close();if(!got)TK.noStream=true;res(false)}});
  while(!over){
    await sleep(350);
    let r;try{r=await get("/api/council/talk/poll?job="+encodeURIComponent(st.job));lost=0}catch(e){if(++lost>=20){r={ok:false,done:true,error:"The app stopped answering while the reply was being written."};step(r);break}continue}
    over=step(r)}
  TK.busy=false;delete bubble.streaming;if(TK.tm)TK.tm.chars=(j.text||"").length;if(!speakingOn)tkTimingSend();
  if(!j.ok){TK.msgs.splice(TK.msgs.indexOf(bubble),1);tkLog();tkSay(j.error||"The AI did not answer.","bad");if(j.id)TK.id=j.id;if(TK.mode==="live")tkFlushPending();return}
  if(speakingOn){const parts=tkSpeechParts(j.text,true);for(;spoken<parts.length;spoken++)tkSayQueue(parts[spoken])}
  tkLog();tkPast();
  const again=()=>{
    if(TK.mode==="live")tkFlushPending();
    else if(TK.mode==="web"&&TK.loop&&PL.kind==="talk"&&TAB==="plan"&&!TK.listening)tkListenWeb()};
  if(speakingOn&&tkVoiceBusy())tkVoiceAfter(again);else again()}
/* ------------------------------------------------------------ Azure neural voices (#53): the person's own Azure Speech resource. Opt-in. Nothing else steps in when it cannot speak: the reply stays as text. */
const AZ={status:null,q:[],busy:false,audio:null,gen:0,failed:"",open:false,msg:"",msgCls:"mute",testing:false};
function tkAzureOn(){return TK.voice==="azure"}
function tkCanSpeak(){return !!TK.speak&&(tkAzureOn()||!!window.speechSynthesis)}
function tkVoiceBusy(){return tkAzureOn()?(AZ.busy||AZ.q.length>0):!!(TK.sq&&(TK.sq.busy||TK.sq.q.length))}
function tkVoiceAfter(fn){if(tkAzureOn())AZ.after=fn;else if(TK.sq)TK.sq.after=fn}
function tkCancelVoice(){if(window.speechSynthesis)speechSynthesis.cancel();tkAzureCancel()}
function tkAzureCancel(){AZ.gen++;AZ.q=[];AZ.busy=false;AZ.after=null;if(AZ.audio){try{AZ.audio.onended=AZ.audio.onerror=null;AZ.audio.pause()}catch(e){}AZ.audio=null}tkVoiceButton()}
function tkVoiceButton(){const b=$("#tk-stopvoice");if(b)b.style.display=(TK.speaking||AZ.busy)?"":"none"}
async function tkAzureStatus(){try{AZ.status=await get("/api/azure/status")}catch(e){AZ.status=null}return AZ.status}
function tkAzureProfile(){const s=AZ.status;return s&&s.profiles.find(p=>p.id===s.active)||null}
function tkAzureLang(sentence){const c=String(tkReplyLang(sentence,TK.lang)||"en").slice(0,2);return ["en","sq","mk"].includes(c)?c:"en"}
function tkAzureFetch(item){                                // asks for the audio of one sentence once; the next sentences are asked for while this one plays
  if(!item.p)item.p=(async()=>{
    const res=await fetch("/api/azure/speak",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({text:item.text,lang:item.lang,id:(AZ.status&&AZ.status.active)||""})});
    if((res.headers.get("Content-Type")||"").startsWith("audio/")){const b=await res.blob();return{ok:true,url:URL.createObjectURL(b),chars:+res.headers.get("X-Azure-Chars")||0,used:+res.headers.get("X-Azure-Used")||0,ms:+res.headers.get("X-Azure-Ms")||0}}
    return await res.json()})().catch(e=>({ok:false,code:"app",error:"The app did not answer: "+e.message}));
  return item.p}
function tkAzureSay(sentence){if(!TK.speak||!sentence||AZ.failed)return;AZ.q.push({text:sentence,lang:tkAzureLang(sentence)});tkAzureNext()}
async function tkAzureNext(){
  if(AZ.busy)return;AZ.busy=true;const gen=AZ.gen;
  while(AZ.q.length&&gen===AZ.gen){
    const item=AZ.q.shift();AZ.q.slice(0,2).forEach(tkAzureFetch);
    const r=await tkAzureFetch(item);if(gen!==AZ.gen)return;
    if(!r.ok){tkAzureFail(r);AZ.q=[];break}
    if(TK.tm&&TK.tm.spokenMs===null){TK.tm.audioMs=r.ms;TK.tm.spokenMs=performance.now()-TK.tm.t0;tkTimingSend()}
    if(!TK.speaking){TK.speaking=true;if(TK.mode==="live")post("/api/speech/live/mute",{on:true}).catch(()=>{})}       // the microphone pauses while the voice talks
    tkVoiceButton();
    await new Promise(res=>{const a=new Audio(r.url);AZ.audio=a;const end=()=>{try{URL.revokeObjectURL(r.url)}catch(e){}res()};a.onended=a.onerror=end;a.play().catch(end)});
    if(gen!==AZ.gen)return}
  if(gen!==AZ.gen)return;AZ.busy=false;AZ.audio=null;tkAzureDone()}
function tkAzureDone(){
  tkVoiceButton();
  if(TK.speaking){TK.speaking=false;TK.muteUntil=Date.now()+2200;if(TK.mode==="live")post("/api/speech/live/mute",{on:false}).catch(()=>{})}
  const f=AZ.after;AZ.after=null;f&&f()}                    // listening resumes cleanly, also after a failure
function tkAzureFail(r){
  AZ.failed=r.code||"error";
  tkSay("Reading aloud paused: "+(r.error||"Azure did not answer")+" The reply is still here as text.","bad");
  tkAzureStatus().then(tkAzureDraw);
  const b=$("#tk-status");if(b&&!$("#tk-azretry")){const btn=document.createElement("button");btn.id="tk-azretry";btn.type="button";btn.textContent="Try again";btn.style.marginLeft="8px";
    btn.onclick=async()=>{const p=tkAzureProfile();if(p)await post("/api/azure/retry",{id:p.id});AZ.failed="";btn.remove();tkSay("Voice ready again. It reads the next reply.","mute");tkAzureStatus().then(tkAzureDraw)};b.appendChild(btn)}
  tkAzureDone()}
const AZ_NOTE="Your replies are spoken by Microsoft Azure AI Speech using your own Azure resource. Each sentence is sent to Azure (not the words you speak). The free F0 tier includes 500,000 characters a month; Agent Relay counts them and stops at the limit you set. If the voice cannot speak, the reply stays as text.";
function tkAzureBar(p){const pct=Math.min(100,Math.round(100*p.used/Math.max(1,p.monthlyLimit)));return `<div style="height:6px;background:var(--line,#ddd);border-radius:3px;margin:4px 0" role="img" aria-label="${pct} percent of the monthly limit used"><div style="height:6px;width:${pct}%;background:${pct>=90?"var(--bad,#c0392b)":"var(--ok,#2e7d32)"};border-radius:3px"></div></div>`}
function tkAzureDraw(){
  const box=$("#tk-azure");if(!box)return;
  if(!tkAzureOn()){box.innerHTML='<p class="mute small" style="margin:6px 0 0">Better voices for English, Albanian and Macedonian: choose <b>Azure neural voice</b> above and connect your own free Azure Speech resource.</p>';return}
  if(!AZ.status){box.innerHTML='<p class="mute small" role="status">Loading…</p>';tkAzureStatus().then(tkAzureDraw);return}
  const st=AZ.status,ps=st.profiles;
  const rows=ps.map(p=>{
    const pause=p.paused?`<div class="warnc small">Paused: ${p.paused.reason==="key"?"Azure did not accept the key.":p.paused.reason==="quota"?"Azure reported a limit.":"Azure was not answering."} <button type="button" data-az="retry" data-id="${esc(p.id)}">Try again</button></div>`:"";
    return `<div class="card" style="margin:6px 0;padding:8px 10px"><b>${esc(p.name)}</b> <span class="mute small">${esc(p.region)}${p.active?" · in use":""}${p.voiceCount?" · "+p.voiceCount+" voices":""}</span>
      <div class="small">${p.used.toLocaleString()} of ${p.monthlyLimit.toLocaleString()} characters used this month (${p.remaining.toLocaleString()} left)</div>${tkAzureBar(p)}${pause}
      <div class="row2" style="margin-top:6px">${p.active?"":`<button type="button" data-az="active" data-id="${esc(p.id)}">Use this one</button>`}<button type="button" data-az="test" data-id="${esc(p.id)}">Test connection</button><button type="button" data-az="edit" data-id="${esc(p.id)}">Change limit or key</button><button type="button" data-az="disconnect" data-id="${esc(p.id)}">Disconnect</button></div></div>`}).join("");
  box.innerHTML=`<details id="tk-azd" ${AZ.open||!ps.length?"open":""} style="margin-top:8px"><summary>Azure voice${ps.length?" — "+ps.length+" connected":" — not connected yet"}</summary>
    <p class="mute small" style="margin:6px 0">${esc(AZ_NOTE)}</p>${rows}
    <form id="tk-azform" class="row2" style="margin-top:6px;align-items:flex-end" autocomplete="off">
      <input type="hidden" id="az-id"><label class="small">Name<br><input id="az-name" type="text" maxlength="40" placeholder="Personal" style="width:110px"></label>
      <label class="small">Region<br><input id="az-region" type="text" maxlength="30" placeholder="westeurope" style="width:110px" autocapitalize="off"></label>
      <label class="small">Key<br><input id="az-key" type="password" autocomplete="new-password" placeholder="KEY 1" style="width:190px" aria-describedby="az-keynote"></label>
      <label class="small">Monthly limit<br><input id="az-limit" type="number" min="1000" step="1000" value="${st.defaultLimit}" style="width:110px"></label>
      <button id="az-save" type="submit" class="pri">Connect and test</button></form>
    <p id="az-keynote" class="mute small" style="margin:4px 0">The key stays on this computer, encrypted for your Windows user. It is never put in a project, a log or an export. Disconnect deletes it.</p>
    <p id="az-msg" class="small ${AZ.msgCls}" role="status">${esc(AZ.msg)}</p>
    <details style="margin-top:4px"><summary>How to get a free Azure Speech resource</summary><ol class="small" style="margin:6px 0;padding-left:20px">
      <li>Sign in to the <a href="https://portal.azure.com" target="_blank" rel="noopener">Azure portal</a> (a free Azure account is enough).</li>
      <li>Create a <b>Speech</b> resource. Choose the pricing tier <b>Free (F0)</b>, and a region close to you.</li>
      <li>Open the resource, then <b>Keys and Endpoint</b>. Copy <b>KEY 1</b> and the <b>Location/Region</b> (for example westeurope).</li>
      <li>Paste them above and press <b>Connect and test</b>. The test only lists the voices; it uses no characters.</li>
      <li>Albanian (Anila, Ilir), Macedonian (Marija, Aleksandar) and English voices are used when your resource offers them.</li></ol>
      <a class="small" href="${esc(st.setupUrl)}" target="_blank" rel="noopener">Microsoft's setup guide</a></details></details>`;
  const msg=(t,c)=>{AZ.msg=t;AZ.msgCls=c||"mute";const n=$("#az-msg");if(n){n.textContent=t;n.className="small "+AZ.msgCls}};
  $("#tk-azd").addEventListener("toggle",e=>{AZ.open=e.target.open});
  $("#tk-azform").onsubmit=async e=>{e.preventDefault();
    const body={id:$("#az-id").value,name:$("#az-name").value,region:$("#az-region").value,key:$("#az-key").value,limit:$("#az-limit").value};
    msg("Saving…");let r;try{r=await post("/api/azure/save",body)}catch(x){r={ok:false,error:x.message}}
    $("#az-key").value="";if(!r.ok){msg(r.error||"Could not save.","bad");return}
    if(!(AZ.status&&AZ.status.active&&AZ.status.profiles.length))await post("/api/azure/active",{id:r.id}).catch(()=>{});
    msg("Testing the connection…");const t=await post("/api/azure/test",{id:r.id}).catch(x=>({ok:false,error:x.message}));
    await tkAzureStatus();AZ.failed="";
    tkAzureDraw();msg(t.ok?"Connected. "+t.voiceCount+" voices are available on this resource"+tkAzureVoices(t)+".":"Saved, but the test failed: "+(t.error||"unknown error"),t.ok?"ok":"bad")};
  box.querySelectorAll("[data-az]").forEach(b=>b.onclick=async()=>{
    const id=b.dataset.id,p=ps.find(x=>x.id===id),act=b.dataset.az;
    if(act==="active"){await post("/api/azure/active",{id});AZ.failed="";await tkAzureStatus();tkAzureDraw()}
    else if(act==="retry"){await post("/api/azure/retry",{id});AZ.failed="";await tkAzureStatus();tkAzureDraw()}
    else if(act==="test"){b.disabled=true;msg("Testing…");const t=await post("/api/azure/test",{id}).catch(x=>({ok:false,error:x.message}));await tkAzureStatus();tkAzureDraw();msg(t.ok?"Connected. "+t.voiceCount+" voices"+tkAzureVoices(t)+".":(t.error||"The test failed."),t.ok?"ok":"bad")}
    else if(act==="edit"){$("#az-id").value=id;$("#az-name").value=p.name;$("#az-region").value=p.region;$("#az-limit").value=p.monthlyLimit;$("#az-key").placeholder="leave empty to keep the stored key";$("#az-name").focus();msg("Change what you need and press Connect and test. An empty key keeps the one stored.")}
    else if(act==="disconnect"){if(!confirm("Disconnect "+p.name+"? Its key and its character count are deleted from this computer. Nothing changes in your Azure account."))return;await post("/api/azure/disconnect",{id});await tkAzureStatus();tkAzureDraw();msg("Disconnected.")}})}
function tkAzureVoices(t){const v=t.voices||{},names={en:"English",sq:"Albanian",mk:"Macedonian"};return "; "+Object.keys(names).map(k=>names[k]+": "+(v[k]&&v[k].voice?v[k].voice.split("-").slice(2).join("-").replace("Neural",""):"none")).join(", ")}

function tkTranscript(){return "## Conversation with the owner (spoken or typed; speech is transcribed and may contain mistakes)\n\n"+TK.msgs.map(m=>(m.role==="owner"?"**Owner:** ":"**AI:** ")+m.text.replace(/\s*\n\s*/g," ")).join("\n\n")+"\n"}
async function startTalkPlan(){
  readPlanForm();const f=PL.form,msg=$("#pl-msg");
  if(!TK.msgs.some(m=>m.role==="ai")){msg.className="small bad";msg.textContent="Talk to the AI first.";return}
  PL.busy=true;$("#pl-start").disabled=true;msg.className="small mute";msg.textContent="Preparing the plan…";
  const goal="Make a plan from the conversation with the owner (in the notes). Keep what they asked for, in their words. Say what is unclear, what the project already has, and what to build first.";
  try{
    const r=await post("/api/council/start",{kind:"plan",source:"project",goal,notes:tkTranscript(),drafter:f.drafter,reviewers:f.reviewers,rounds:f.rounds});
    if(!r.ok){msg.className="small bad";msg.textContent=r.error||"Could not start.";PL.busy=false;$("#pl-start").disabled=false;return}
    if(TK.id)await post("/api/council/talk/link",{id:TK.id,run:r.run}).catch(()=>{});
    PL.run=null;PL.doc=null;PL.docText="";msg.textContent="";PL.busy=false;PL.runId=r.run;await refreshRun();pollRun();tkPast();
  }catch(e){msg.className="small bad";msg.textContent="Could not start: "+e.message;PL.busy=false;$("#pl-start").disabled=false}
}
async function tkPast(){
  const box=$("#tk-past");if(!box)return;let r;try{r=await get("/api/council/talks")}catch(e){return}
  if(!r.ok||!r.talks.length){box.innerHTML="";return}
  box.innerHTML=`<details style="margin-top:10px"><summary>Earlier conversations (${r.talks.length})</summary><ul style="margin:6px 0 0;padding-left:18px">${r.talks.map(t=>`<li><button type="button" data-talk="${esc(t.id)}" style="border:0;padding:2px 0;text-align:left;background:none;text-decoration:underline;cursor:pointer;color:inherit">${esc(t.title||"Conversation")}</button> <span class="mute small">${whenText(t.updated)}, ${t.turns} lines${t.plans&&t.plans.length?", plan made":""}</span></li>`).join("")}</ul></details>`;
  box.querySelectorAll("[data-talk]").forEach(b=>b.onclick=async()=>{const c=await get("/api/council/talk?id="+encodeURIComponent(b.dataset.talk));if(!c.ok)return;tkStop();TK.id=c.id;TK.msgs=c.messages||[];tkLog();tkSay("Continuing "+(c.title||"this conversation")+".","mute")});
}
window.addEventListener("pagehide",()=>{try{if(TK.mode==="live")navigator.sendBeacon("/api/speech/live/stop","{}")}catch(e){}});

/* ------------------------------------------------------------ hold Space to talk: live text while held, the accurate pass on release, the AI's voice stops the moment you press */
const PTT={on:false,starting:false,ctx:null,stream:null,proc:null,src:null,chunks:[],timer:null,inflight:false,seq:0,t0:0};
function tkPttActive(){return typeof TAB!=="undefined"&&TAB==="plan"&&typeof PL!=="undefined"&&PL.kind==="talk"&&!!$("#tk-text")}
function tkPttWav(){
  const total=PTT.chunks.reduce((a,c)=>a+c.length,0),all=new Float32Array(total);let o=0;for(const c of PTT.chunks){all.set(c,o);o+=c.length}
  const rate=PTT.ctx?PTT.ctx.sampleRate:16000;return{wav:tkWavBytes(tkDownsample(all,rate,16000),Math.min(16000,rate)),seconds:total/rate}}
async function tkPttAsk(wav){
  const res=await fetch("/api/speech/transcribe?lang="+encodeURIComponent(TK.lang),{method:"POST",headers:{"Content-Type":"audio/wav"},body:wav});return res.json()}
function tkPttRelease(){                                   // stop the microphone and the timers (not the transcription already asked for)
  clearInterval(PTT.timer);PTT.timer=null;
  try{if(PTT.proc){PTT.proc.onaudioprocess=null;PTT.proc.disconnect()}if(PTT.src)PTT.src.disconnect();if(PTT.stream)PTT.stream.getTracks().forEach(t=>t.stop());if(PTT.ctx)PTT.ctx.close()}catch(e){}
  PTT.proc=PTT.src=PTT.stream=PTT.ctx=null;TK.listening=false;tkMic()}
function tkPttCancel(){PTT.on=false;PTT.starting=false;PTT.chunks=[];PTT.seq++;tkPttRelease()}
async function tkPttDown(){
  if(PTT.on||PTT.starting||TK.listening||TK.busy)return;
  tkStopSpeaking();                                        // interrupts the AI's voice at once
  if(TK.stt===undefined)await tkSttStatus();
  const st=TK.stt||{};
  if(!(st.whisper&&st.whisper.installed&&st.whisperCanServe)){tkSay("Hold Space needs the speech add-on (Whisper). Press Talk once to set it up.","bad");return}
  PTT.starting=true;
  let stream;try{stream=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true}})}catch(e){PTT.starting=false;tkSay(tkMicError(e),"bad");return}
  if(!PTT.starting){stream.getTracks().forEach(t=>t.stop());return}              // Space was released while the microphone was starting
  PTT.starting=false;PTT.on=true;PTT.chunks=[];PTT.t0=Date.now();const mySeq=++PTT.seq;
  const AC=window.AudioContext||window.webkitAudioContext,ctx=new AC(),src=ctx.createMediaStreamSource(stream),proc=ctx.createScriptProcessor(4096,1,1),mute=ctx.createGain();mute.gain.value=0;
  Object.assign(PTT,{ctx,stream,src,proc});
  proc.onaudioprocess=e=>{if(PTT.on)PTT.chunks.push(new Float32Array(e.inputBuffer.getChannelData(0)))};
  src.connect(proc);proc.connect(mute);mute.connect(ctx.destination);
  TK.listening=true;tkMic();tkSay("Hold Space and speak… let go to send.","mute");
  PTT.timer=setInterval(async()=>{                                                  // live text: the sentence so far, again and again while Space is held
    if(!PTT.on||PTT.inflight||mySeq!==PTT.seq)return;const w=tkPttWav();if(w.seconds<0.8)return;
    PTT.inflight=true;let r;try{r=await tkPttAsk(w.wav)}catch(e){r=null}PTT.inflight=false;
    if(r&&PTT.on&&mySeq===PTT.seq&&(r.text||r.heard)){const box=$("#tk-text");if(box)box.value=tkClean(r.text||r.heard)+" …"}},1500)}
async function tkPttUp(){
  if(PTT.starting){PTT.starting=false;return}
  if(!PTT.on)return;PTT.on=false;const w=tkPttWav(),mySeq=++PTT.seq;tkPttRelease();
  const box=$("#tk-text");
  if(w.seconds<0.4){if(box)box.value="";tkSay("Hold Space a little longer while you speak.","mute");return}
  tkSay("Understanding…","mute");
  let r;try{r=await tkPttAsk(w.wav)}catch(e){r={ok:false,error:e.message}}
  if(mySeq!==PTT.seq)return;
  if(r.ok){if(box)box.value=r.text;tkSay("");tkSend();return}
  if(r.code==="low-confidence"){if(box)box.value=r.heard||"";tkSay((r.error||"I did not catch that.")+(r.heard?" I heard: \u201c"+r.heard+"\u201d.":"")+" Hold Space to try again, or fix the text and press Send.","warn");return}
  if(box)box.value="";tkSay(r.error||"I could not understand that.",r.code==="no-speech"?"mute":"bad")}
document.addEventListener("keydown",e=>{
  if(e.code!=="Space"||!tkPttActive())return;const t=e.target;
  if(t&&(/^(INPUT|TEXTAREA|SELECT|BUTTON)$/.test(t.tagName)||t.isContentEditable))return;         // Space still types and presses buttons as usual
  e.preventDefault();if(!e.repeat)tkPttDown()});
document.addEventListener("keyup",e=>{if(e.code==="Space"&&(PTT.on||PTT.starting)){e.preventDefault();tkPttUp()}});
window.addEventListener("blur",()=>{if(PTT.on)tkPttUp()});

/* ---- files for the plan: each is turned into Markdown on this computer and given to the AIs with the project's own files ---- */
const PL_FILE_TYPES=".pdf,.docx,.pptx,.xlsx,.html,.htm,.csv,.tsv,.json,.txt,.md,.markdown,.log";
function plWords(chars){const w=Math.round(chars/6);return w>=1000?(w/1000).toFixed(1)+"k words":w+" words"}
function plDrawFiles(){
  const box=$("#pl-files");if(!box)return;
  const files=PL.files;
  box.innerHTML=`<div class="card" style="margin:0" id="pl-drop"><b>Add files</b> <span class="mute small">(optional)</span>
    <p class="mute small" style="margin:4px 0 8px">PDF, Word, PowerPoint, Excel, web pages, CSV, JSON or text. Each one is turned into a Markdown file and its text is read by the AIs together with the project's files. Nothing is put into your project.</p>
    <div class="row2"><button type="button" id="pl-choose">Choose files…</button><span class="mute small">or drop them here</span><input id="pl-pick" type="file" multiple accept="${PL_FILE_TYPES}" hidden></div>
    <p id="pl-filemsg" class="small ${PL.filesMsg&&PL.filesBad?"bad":"mute"}" role="status" style="margin:6px 0 0">${esc(PL.filesMsg)}</p>
    ${files.map((x,i)=>`<div style="border-top:1px solid var(--line);margin-top:8px;padding-top:6px">
      <div style="display:flex;gap:10px;align-items:center;justify-content:space-between"><span><b>${esc(x.name)}</b> <span class="mute small">${esc(x.kind)} → Markdown · ${plWords(x.chars)}${x.clipped?" · the rest was left out, it is very long":""}</span></span>
      <span class="row2"><button type="button" class="pl-read" data-i="${i}" aria-expanded="${PL.filesOpen===x.id}">${PL.filesOpen===x.id?"Hide":"Read it"}</button><button type="button" class="pl-rmfile" data-i="${i}" aria-label="Remove ${esc(x.name)}">Remove</button></span></div>
      ${PL.filesOpen===x.id?`<pre id="pl-filetext" style="white-space:pre-wrap;font-size:12px;max-height:260px;overflow:auto;margin:6px 0 0">Reading…</pre>`:""}</div>`).join("")}</div>`;
  $("#pl-choose").onclick=()=>$("#pl-pick").click();
  $("#pl-pick").onchange=e=>{plUpload([...e.target.files]);e.target.value=""};
  const drop=$("#pl-drop");
  drop.ondragover=e=>{e.preventDefault()};
  drop.ondrop=e=>{e.preventDefault();plUpload([...(e.dataTransfer?e.dataTransfer.files:[])])};
  box.querySelectorAll(".pl-rmfile").forEach(b=>b.onclick=async()=>{const x=files[+b.dataset.i];await post("/api/plan/upload/remove",{id:x.id});PL.files=PL.files.filter(f=>f.id!==x.id);if(PL.filesOpen===x.id)PL.filesOpen=null;PL.filesMsg="";plDrawFiles()});
  box.querySelectorAll(".pl-read").forEach(b=>b.onclick=()=>{const x=files[+b.dataset.i];PL.filesOpen=PL.filesOpen===x.id?null:x.id;plDrawFiles();if(PL.filesOpen)plLoadText(x.id)});
  if(PL.filesOpen)plLoadText(PL.filesOpen);
}
async function plLoadText(id){
  try{const r=await get("/api/plan/upload/md?id="+encodeURIComponent(id));const pre=$("#pl-filetext");if(pre&&PL.filesOpen===id)pre.textContent=r.ok?r.text:"This file is gone."}catch(e){}
}
async function plUpload(list){
  if(!list.length)return;
  PL.filesBad=false;let added=0,bad=[];
  for(const file of list){
    PL.filesMsg="Reading "+file.name+"…";const m=$("#pl-filemsg");if(m)m.textContent=PL.filesMsg;
    if(file.size>25*1048576){bad.push(file.name+": larger than 25 MB");continue}
    try{
      const res=await fetch("/api/plan/upload?name="+encodeURIComponent(file.name),{method:"POST",headers:{"Content-Type":"application/octet-stream"},body:file});
      const r=await res.json();
      if(r.ok){PL.files.push(r.file);added++}else bad.push(r.error||file.name+": could not be read")
    }catch(e){bad.push(file.name+": could not be sent")}
  }
  PL.filesBad=bad.length>0;
  PL.filesMsg=(added?added+" file"+(added===1?"":"s")+" turned into Markdown. ":"")+bad.join(" ");
  plDrawFiles();
}
