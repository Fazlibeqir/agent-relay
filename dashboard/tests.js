/* The Tests tab for the open project: run its tests (all, or one), and see how they have been doing. Everything on the page belongs to the project that is
   open: switching project starts it over. Uses $, get, post, esc and TAB from index.html. */
const TS={path:null,results:null,opts:null,run:null,timer:null,poll:null,runShown:""};

function tsDuration(s){s=Math.round(s||0);if(s<60)return s+" s";const m=Math.floor(s/60);return m<60?m+" min "+(s%60)+" s":Math.floor(m/60)+" h "+(m%60)+" min"}
function tsAgo(sec){if(sec==null)return"never";if(sec<90)return"just now";if(sec<5400)return Math.round(sec/60)+" min ago";if(sec<129600)return Math.round(sec/3600)+" h ago";return Math.round(sec/86400)+" days ago"}

async function drawTestsTab(){
  const box=$("#tab-tests");if(!box)return;
  clearTimeout(TS.timer);
  let d;try{d=await get("/api/tests")}catch(e){box.innerHTML='<p class="bad" role="alert">Could not read the test results.</p>';return}
  if(TAB!=="tests")return;
  if(!d.project){TS.path=null;box.innerHTML='<div class="card"><p style="margin:0">Choose a project first. This page runs that project\'s tests and shows how they are doing.</p></div>';return}
  if(TS.path!==d.path){                                   /* another project: nothing from the last one stays */
    TS.path=d.path;TS.opts=null;TS.run=null;TS.runShown="";clearTimeout(TS.poll);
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
  if(!force&&out&&was===r.state){out.textContent=r.output||"";out.scrollTop=out.scrollHeight;const t=$("#ts-clock");if(t)t.textContent=tsDuration(r.seconds);}
  else tsDrawRun();
  clearTimeout(TS.poll);
  if(r.state==="running")TS.poll=setTimeout(()=>{if(TAB==="tests")tsPollRun(false)},2000);
}

function tsDrawRun(){
  const box=$("#ts-run");if(!box||!TS.opts)return;
  const keep=box.querySelector("#ts-one")?{one:$("#ts-one").value,all:$("#ts-cmd-all").value,cmdOne:$("#ts-cmd-one").value,open:box.querySelector("details").open}:null;
  const c=TS.opts.config,r=TS.run||{state:"none"},running=r.state==="running";
  const note={passed:'<span class="ok">Passed</span>',failed:'<span class="bad">Failed'+(r.exitCode!=null?" (exit code "+r.exitCode+")":"")+"</span>",stopped:'<span class="mute">Stopped</span>',lost:'<span class="mute">Ended without a result (the app was restarted)</span>',running:'<span>Running</span>'}[r.state]||"";
  box.innerHTML=`<div class="card">
    <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center">
      <button class="go" id="ts-all" ${running||!c.all.trim()?"disabled":""}>Run all tests</button>
      <span class="mute small">or one:</span>
      <input id="ts-one" type="text" list="ts-names" placeholder="name of a test" aria-label="Name of the test to run" style="flex:1;min-width:180px;max-width:360px" autocomplete="off">
      <datalist id="ts-names">${(TS.opts.tests||[]).slice(0,600).map(n=>`<option value="${esc(n)}">`).join("")}</datalist>
      <button id="ts-run1" ${running||!(c.one||"").includes("{test}")?"disabled":""}>Run this test</button>
      <button id="ts-stop" ${running?"":"hidden"}>Stop</button>
    </div>
    <p class="mute small" id="ts-hint" role="status" style="margin:8px 0 0">${running?"":!c.all.trim()&&!(c.one||"").trim()?"Write the commands that run this project's tests (under Commands) to turn the buttons on.":!c.all.trim()?"Write the command that runs all the tests (under Commands).":!(c.one||"").includes("{test}")?"To run one test, write its command under Commands. It needs {test} where the name goes.":"Runs in this project's folder, one run at a time. While the relay is working in this project, runs are refused."}</p>
    ${r.state!=="none"?`<div style="margin-top:10px"><b>${esc(r.label)}</b> · ${note} · <span id="ts-clock">${tsDuration(r.seconds)}</span>
      <pre id="ts-out" tabindex="0" aria-label="Output of the run" style="white-space:pre-wrap;max-height:300px;overflow:auto;font-size:12px;margin:6px 0 0">${esc(r.output||"")}</pre></div>`:""}
    <details style="margin-top:10px"><summary>Commands${TS.opts.config.suggested&&(c.all||c.one)?' <span class="mute small">(guessed from the project: check them)</span>':""}</summary>
      <label class="l" for="ts-cmd-all">Runs all the tests</label>
      <input id="ts-cmd-all" type="text" value="${esc(c.all)}" style="width:100%" autocomplete="off" spellcheck="false">
      <label class="l" for="ts-cmd-one">Runs one test <span class="mute small" style="font-weight:400">(write {test} where its name goes)</span></label>
      <input id="ts-cmd-one" type="text" value="${esc(c.one)}" style="width:100%" autocomplete="off" spellcheck="false">
      <div class="row2" style="margin-top:8px"><button id="ts-save">Save for this project</button><span id="ts-saved" class="mute small" role="status"></span></div>
      <p class="mute small" style="margin:6px 0 0">Saved for ${esc(TS.results?TS.results.name:"this project")} only, in its .relay folder; other projects keep their own. The commands run in the project's folder.</p>
    </details></div>`;
  if(keep){$("#ts-one").value=keep.one;$("#ts-cmd-all").value=keep.all;$("#ts-cmd-one").value=keep.cmdOne;box.querySelector("details").open=keep.open}
  const out=$("#ts-out");if(out)out.scrollTop=out.scrollHeight;
  const start=async(mode)=>{
    const test=$("#ts-one").value.trim();
    const res=await post("/api/tests/start",{mode,test});
    if(!res.ok){$("#ts-hint").textContent=res.error||"Could not start.";$("#ts-hint").className="bad small";return}
    await tsPollRun(true)};
  $("#ts-all").onclick=()=>start("all");
  $("#ts-run1").onclick=()=>start("one");
  $("#ts-one").onkeydown=e=>{if(e.key==="Enter"&&!$("#ts-run1").disabled)start("one")};
  $("#ts-stop").onclick=async()=>{const res=await post("/api/tests/stop",{});if(!res.ok){$("#ts-hint").textContent=res.error||"Could not stop.";return}await tsPollRun(true)};
  $("#ts-save").onclick=async()=>{
    const res=await post("/api/tests/config",{all:$("#ts-cmd-all").value,one:$("#ts-cmd-one").value});
    if(!res.ok){$("#ts-saved").textContent=res.error||"Could not save.";$("#ts-saved").className="bad small";return}
    TS.opts.config=res;tsDrawRun();$("#ts-saved").textContent="Saved.";box.querySelector("details").open=true};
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
    ${slowest.length?`<table class="tbl" style="width:100%;margin-top:6px"><caption class="sr">Slowest tests and checks</caption><thead><tr><th scope="col" style="text-align:left">Name</th><th scope="col" style="text-align:right">Time</th></tr></thead><tbody>
      ${slowest.map(x=>`<tr><td>${esc(x.name)}${x.slow?' <span class="bad small">slow</span>':""}</td><td style="text-align:right">${tsDuration(x.seconds)}</td></tr>`).join("")}</tbody></table>`
      :'<p class="mute small" style="margin:6px 0 0">Nothing ran in the latest run: every test was remembered.</p>'}</div>
  ${(d.days||[]).length?`<div class="card"><b>Time spent testing, by day</b>
    <ul style="list-style:none;margin:8px 0 0;padding:0">${d.days.map(x=>`<li style="display:flex;gap:10px;align-items:center;margin:3px 0"><span class="mute small" style="width:84px">${esc(x.day)}</span>
      <span style="flex:1;background:var(--line);border-radius:4px;height:10px" aria-hidden="true"><span style="display:block;height:10px;border-radius:4px;background:var(--accent,#4c8dff);width:${Math.max(2,Math.round(100*x.seconds/maxDay))}%"></span></span>
      <span class="small" style="width:210px">${tsDuration(x.seconds)} · ${x.ran} ran, ${x.remembered} skipped</span></li>`).join("")}</ul></div>`:""}
  ${(d.logTail||[]).length?`<details class="card"><summary>End of the relay's last test output</summary><pre style="white-space:pre-wrap;font-size:12px;margin:8px 0 0">${esc(d.logTail.join("\n"))}</pre></details>`:""}`;
}
