/* The Tests tab for the open project: run its tests (all, or one), and see how they have been doing. Everything on the page belongs to the project that is
   open: switching project starts it over. Uses $, get, post, esc and TAB from index.html. */
const TS={path:null,results:null,opts:null,run:null,timer:null,poll:null,pick:{open:false,q:""}};

function tsDuration(s){s=Math.round(s||0);if(s<60)return s+" s";const m=Math.floor(s/60);return m<60?m+" min "+(s%60)+" s":Math.floor(m/60)+" h "+(m%60)+" min"}
function tsAgo(sec){if(sec==null)return"never";if(sec<90)return"just now";if(sec<5400)return Math.round(sec/60)+" min ago";if(sec<129600)return Math.round(sec/3600)+" h ago";return Math.round(sec/86400)+" days ago"}

async function drawTestsTab(){
  const box=$("#tab-tests");if(!box)return;
  clearTimeout(TS.timer);
  let d;try{d=await get("/api/tests")}catch(e){box.innerHTML='<p class="bad" role="alert">Could not read the test results.</p>';return}
  if(TAB!=="tests")return;
  if(!d.project){TS.path=null;box.innerHTML='<div class="card"><p style="margin:0">Choose a project first. This page runs that project\'s tests and shows how they are doing.</p></div>';return}
  if(TS.path!==d.path){                                   /* another project: nothing from the last one stays */
    TS.path=d.path;TS.opts=null;TS.run=null;TS.pick={open:false,q:""};clearTimeout(TS.poll);
    box.innerHTML='<h2 id="ts-title" style="margin:0 0 10px;font-size:16px"></h2><div id="ts-run"></div><div id="ts-results"></div>';
    try{TS.opts=await get("/api/tests/options")}catch(e){TS.opts={project:true,config:{all:"",one:""},tests:[]}}
  }
  $("#ts-title").textContent="Tests for "+d.name;
  TS.results=d;
  await tsPollRun(false);
  tsDrawResults(d);
  TS.timer=setTimeout(()=>{if(TAB==="tests")drawTestsTab()},15000);
}

async function tsPollRun(force){
  let r;try{r=await get("/api/tests/run")}catch(e){return}
  if(TS.path!==(TS.results&&TS.results.path))return;
  const was=TS.run&&TS.run.state;TS.run=r;
  const out=$("#ts-out");
  if(!force&&out&&was===r.state){out.textContent=tsPrinted(r.output);out.scrollTop=out.scrollHeight;const t=$("#ts-clock");if(t)t.textContent=tsDuration(r.seconds);}
  else tsDrawRun();
  clearTimeout(TS.poll);
  if(r.state==="running")TS.poll=setTimeout(()=>{if(TAB==="tests")tsPollRun(false)},2000);
}

/* A test's file name as words: t77_first_touch_trial_test.gd -> "t77 first touch trial"; a path keeps its folder as small text. */
function tsTitle(name){const base=name.split("/").pop().replace(/\.[a-z]+$/i,"").replace(/^test_/,"").replace(/_(test|spec)$/,"").replace(/\.(test|spec)$/,"").replace(/[_-]+/g," ");return base||name}
/* What a run printed, without the first line, which is the command that was run (the page shows buttons, not commands). */
function tsPrinted(output){const text=output||"";return text.startsWith("$ ")?text.slice(text.indexOf(String.fromCharCode(10))+1):text}
function tsFolder(name){const i=name.lastIndexOf("/");return i>0?name.slice(0,i):""}

async function tsStart(mode,test){
  const res=await post("/api/tests/start",{mode,test:test||""});
  const hint=$("#ts-hint");
  if(!res.ok){if(hint){hint.textContent=res.error||"Could not start.";hint.className="bad small"}return}
  TS.pick.open=false;await tsPollRun(true);
}

function tsDrawList(){
  const box=$("#ts-list");if(!box)return;
  const q=TS.pick.q.trim().toLowerCase(),all=TS.opts.tests||[];
  const hits=all.filter(n=>!q||n.toLowerCase().includes(q)||tsTitle(n).includes(q)).slice(0,80);
  box.innerHTML=hits.length?hits.map((n,i)=>`<button type="button" class="ts-item" data-i="${i}" title="${esc(n)}" style="display:flex;width:100%;justify-content:space-between;align-items:center;gap:10px;text-align:left;margin:2px 0">
      <span>${esc(tsTitle(n))}${tsFolder(n)?` <span class="mute small">${esc(tsFolder(n))}</span>`:""}</span><span class="mute small">Run</span></button>`).join("")
    :`<p class="mute small" style="margin:6px 0">${all.length?"No test matches that.":"No tests were found in this project. Run all the tests instead, or open Settings to say where they are."}</p>`;
  box.querySelectorAll(".ts-item").forEach(b=>b.onclick=()=>tsStart("one",hits[+b.dataset.i]));
  const more=all.length>80&&!q?`<p class="mute small" style="margin:6px 0">Showing 80 of ${all.length}. Search to find the others.</p>`:"";
  box.insertAdjacentHTML("beforeend",more);
}

function tsDrawRun(){
  const box=$("#ts-run");if(!box||!TS.opts)return;
  const keep=box.querySelector("#ts-cmd-all")?{all:$("#ts-cmd-all").value,cmdOne:$("#ts-cmd-one").value,open:$("#ts-settings").open}:null;
  const c=TS.opts.config,r=TS.run||{state:"none"},running=r.state==="running";
  const canAll=!!c.all.trim(),canOne=(c.one||"").includes("{test}");
  const status={passed:`<span class="ok">Passed</span>`,failed:`<span class="bad">Failed</span>`,stopped:`<span class="mute">Stopped</span>`,timeout:`<span class="bad">Ended: a Godot run may only take so long (godotTimeoutMinutes in relay.settings.json, 30 by default)</span>`,lost:`<span class="mute">Ended without a result (the app was restarted)</span>`,running:`<span>Running…</span>`}[r.state]||"";
  box.innerHTML=`<div class="card">
    <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center">
      <button class="go" id="ts-all" ${running||!canAll?"disabled":""}>Run all tests</button>
      <button id="ts-pick" aria-expanded="${TS.pick.open}" aria-controls="ts-picker" ${running||!canOne?"disabled":""}>Run one test…</button>
      <button id="ts-stop" ${running?"":"hidden"}>Stop</button>
    </div>
    <p class="mute small" id="ts-hint" role="status" style="margin:8px 0 0">${running?"":!canAll?"Agent Relay does not know how to run this project's tests yet. Open Settings to tell it.":!canOne?"Running one test needs a setting for this project: open Settings.":"Runs in this project's folder, one run at a time. While the relay is working here, runs wait."}</p>
    <div id="ts-picker" ${TS.pick.open&&canOne&&!running?"":"hidden"} style="margin-top:10px">
      <label class="l" for="ts-search" style="margin-top:0">Pick a test to run</label>
      <input id="ts-search" type="search" placeholder="Search by a word in its name" value="${esc(TS.pick.q)}" style="width:100%" autocomplete="off">
      <div id="ts-list" style="max-height:260px;overflow:auto;margin-top:6px"></div></div>
    ${r.state!=="none"?`<div style="margin-top:12px"><b>${esc(r.label.startsWith("One test: ")?"One test: "+tsTitle(r.label.slice(10)):r.label)}</b> · ${status} · <span id="ts-clock">${tsDuration(r.seconds)}</span>
      <details id="ts-details" ${r.state==="failed"?"open":""} style="margin-top:4px"><summary class="small">Show what it printed</summary>
        <pre id="ts-out" tabindex="0" aria-label="Output of the run" style="white-space:pre-wrap;max-height:300px;overflow:auto;font-size:12px;margin:6px 0 0">${esc(tsPrinted(r.output))}</pre></details></div>`:""}
    <details id="ts-settings" ${!canAll?"open":""} style="margin-top:12px"><summary class="small">Settings${c.suggested&&(c.all||c.one)?' <span class="mute">(set up automatically from the project)</span>':""}</summary>
      <p class="mute small" style="margin:6px 0 0">How this project's tests are run. Only change this if the buttons above do not work for ${esc(TS.results?TS.results.name:"this project")}. It is saved for this project only.</p>
      <label class="l" for="ts-cmd-all">Command that runs all the tests</label>
      <input id="ts-cmd-all" type="text" value="${esc(c.all)}" style="width:100%" autocomplete="off" spellcheck="false">
      <label class="l" for="ts-cmd-one">Command that runs one test <span class="mute small" style="font-weight:400">(write {test} where the test's name goes)</span></label>
      <input id="ts-cmd-one" type="text" value="${esc(c.one)}" style="width:100%" autocomplete="off" spellcheck="false">
      <div class="row2" style="margin-top:8px"><button id="ts-save">Save</button><span id="ts-saved" class="mute small" role="status"></span></div></details></div>`;
  if(keep){$("#ts-cmd-all").value=keep.all;$("#ts-cmd-one").value=keep.cmdOne;$("#ts-settings").open=keep.open}
  const out=$("#ts-out");if(out)out.scrollTop=out.scrollHeight;
  tsDrawList();
  $("#ts-all").onclick=()=>tsStart("all");
  $("#ts-pick").onclick=()=>{TS.pick.open=!TS.pick.open;tsDrawRun();if(TS.pick.open)$("#ts-search").focus()};
  $("#ts-search").oninput=e=>{TS.pick.q=e.target.value;tsDrawList()};
  $("#ts-stop").onclick=async()=>{const res=await post("/api/tests/stop",{});if(!res.ok){$("#ts-hint").textContent=res.error||"Could not stop.";return}await tsPollRun(true)};
  $("#ts-save").onclick=async()=>{
    const res=await post("/api/tests/config",{all:$("#ts-cmd-all").value,one:$("#ts-cmd-one").value});
    if(!res.ok){$("#ts-saved").textContent=res.error||"Could not save.";$("#ts-saved").className="bad small";return}
    TS.opts.config=res;const open=true;tsDrawRun();$("#ts-settings").open=open;$("#ts-saved").textContent="Saved."};
}

function tsDrawResults(d){
  const box=$("#ts-results");if(!box)return;
  if(!d.hasData){box.innerHTML='<div class="card"><p style="margin:0"><b>No test results yet.</b></p><p class="mute small" style="margin:6px 0 0">When the relay runs this project\'s tests with a runner that records timings, the results and how long they took appear here. Runs from this page show their output above.</p></div>';return}
  const run=d.latestRun,g=d.godot,slowest=d.slowest||[];
  const state=d.fullSuiteNeeded?`<span class="bad">The next check will run the whole suite</span> <span class="mute small">(${esc(d.fullSuiteReason||"an error or an unexpected stop since the last full pass")})</span>`
    :d.lastPass?`<span class="ok">Passed ${esc(tsAgo(d.lastPass.ago))}</span>`:`<span class="mute">No full pass recorded yet</span>`;
  const maxDay=Math.max(1,...(d.days||[]).map(x=>x.seconds));
  box.innerHTML=`
  <div class="grid">
    <div class="card"><div class="mute small">Last full pass</div><div style="font-size:18px;margin:4px 0">${state}</div>
      ${d.result?`<div class="mute small">${esc(d.result)}</div>`:""}</div>
    <div class="card"><div class="mute small">Latest run</div>
      <div style="font-size:18px;margin:4px 0">${run.count?tsDuration(run.wallSeconds):"none yet"}</div>
      <div class="mute small">${run.count?`${run.ran} ran, ${run.remembered} skipped because nothing they depend on changed`:"no timings recorded"}</div></div>
    <div class="card"><div class="mute small">Remembered as passed</div>
      <div style="font-size:18px;margin:4px 0">${d.remembered}</div>
      <div class="mute small">A remembered test is skipped until a file it can touch changes, and starts over each week.</div></div>
  </div>
  ${g?`<div class="card"><b>Last test run with a summary</b>
    <p style="margin:6px 0 0">${g.ok?'<span class="ok">Passed</span>':'<span class="bad">Failed'+(g.failed?': '+esc(g.failed):'')+'</span>'} in ${tsDuration(g.seconds)}: ${g.ran} of ${g.tests} ran, ${g.skipped} skipped${g.audited?`, ${g.audited} re-run as a spot check`:""}, ${g.jobs} at a time.</p></div>`:""}
  <div class="card"><b>Slowest in the latest run</b>
    ${slowest.length?`<table class="tbl" style="width:100%;margin-top:6px"><caption class="sr">Slowest tests and checks</caption><thead><tr><th scope="col" style="text-align:left">Test</th><th scope="col" style="text-align:right">Time</th><th scope="col"><span class="sr">Run</span></th></tr></thead><tbody>
      ${slowest.map((x,i)=>`<tr><td title="${esc(x.name)}">${esc(tsTitle(x.name))}${x.slow?' <span class="bad small">slow</span>':""}</td><td style="text-align:right">${tsDuration(x.seconds)}</td><td style="text-align:right">${x.test&&TS.opts&&(TS.opts.config.one||"").includes("{test}")?`<button type="button" class="ts-rerun" data-i="${i}" aria-label="Run ${esc(tsTitle(x.name))}" ${TS.run&&TS.run.state==="running"?"disabled":""}>Run</button>`:""}</td></tr>`).join("")}</tbody></table>`
      :'<p class="mute small" style="margin:6px 0 0">Nothing ran in the latest run: every test was remembered.</p>'}</div>
  ${"" /* rerun buttons are wired after the page is drawn */}
  ${(d.days||[]).length?`<div class="card"><b>Time spent testing, by day</b>
    <ul style="list-style:none;margin:8px 0 0;padding:0">${d.days.map(x=>`<li style="display:flex;gap:10px;align-items:center;margin:3px 0"><span class="mute small" style="width:84px">${esc(x.day)}</span>
      <span style="flex:1;background:var(--line);border-radius:4px;height:10px" aria-hidden="true"><span style="display:block;height:10px;border-radius:4px;background:var(--accent,#4c8dff);width:${Math.max(2,Math.round(100*x.seconds/maxDay))}%"></span></span>
      <span class="small" style="width:210px">${tsDuration(x.seconds)} · ${x.ran} ran, ${x.remembered} skipped</span></li>`).join("")}</ul></div>`:""}
  ${(d.logTail||[]).length?`<details class="card"><summary>End of the relay's last test output</summary><pre style="white-space:pre-wrap;font-size:12px;margin:8px 0 0">${esc(d.logTail.join("\n"))}</pre></details>`:""}`;
  box.querySelectorAll(".ts-rerun").forEach(b=>b.onclick=()=>{window.scrollTo({top:0,behavior:"smooth"});tsStart("one",slowest[+b.dataset.i].name)});
}
