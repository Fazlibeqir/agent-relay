/* The Tests tab: how the project's checks are doing, read from files the relay and the check scripts leave behind. Uses $, get, esc and showTab from index.html. */
const TS={timer:null,data:null};

function tsDuration(s){s=Math.round(s||0);if(s<60)return s+" s";const m=Math.floor(s/60);return m<60?m+" min "+(s%60)+" s":Math.floor(m/60)+" h "+(m%60)+" min"}
function tsAgo(sec){if(sec==null)return"never";if(sec<90)return"just now";if(sec<5400)return Math.round(sec/60)+" min ago";if(sec<129600)return Math.round(sec/3600)+" h ago";return Math.round(sec/86400)+" days ago"}

async function drawTestsTab(){
  const box=$("#tab-tests");if(!box)return;
  clearTimeout(TS.timer);
  if(!TS.data)box.innerHTML='<p class="mute" role="status">Loading…</p>';
  let d;try{d=await get("/api/tests")}catch(e){box.innerHTML='<p class="bad" role="alert">Could not read the test results.</p>';return}
  TS.data=d;
  if(TAB!=="tests")return;
  if(!d.project){box.innerHTML='<div class="card"><p style="margin:0">Choose a project first. This page shows how its tests are doing.</p></div>';return}
  if(!d.hasData){box.innerHTML='<div class="card"><p style="margin:0"><b>No test results yet.</b></p><p class="mute small" style="margin:6px 0 0">When the relay runs this project\'s tests, the results and how long they took appear here.</p></div>';return}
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
  ${g?`<div class="card"><b>Last Godot test run</b>
    <p style="margin:6px 0 0">${g.ok?'<span class="ok">Passed</span>':'<span class="bad">Failed'+(g.failed?': '+esc(g.failed):'')+'</span>'} in ${tsDuration(g.seconds)}: ${g.ran} of ${g.tests} ran, ${g.skipped} skipped${g.audited?`, ${g.audited} re-run as a spot check`:""}, ${g.jobs} at a time.</p></div>`:""}
  <div class="card"><b>Slowest in the latest run</b>
    ${slowest.length?`<table class="tbl" style="width:100%;margin-top:6px"><caption class="sr">Slowest tests and checks</caption><thead><tr><th scope="col" style="text-align:left">Name</th><th scope="col" style="text-align:right">Time</th></tr></thead><tbody>
      ${slowest.map(x=>`<tr><td>${esc(x.name)}${x.slow?' <span class="bad small">slow</span>':""}</td><td style="text-align:right">${tsDuration(x.seconds)}</td></tr>`).join("")}</tbody></table>`
      :'<p class="mute small" style="margin:6px 0 0">Nothing ran in the latest run: every test was remembered.</p>'}</div>
  ${(d.days||[]).length?`<div class="card"><b>Time spent testing, by day</b>
    <ul style="list-style:none;margin:8px 0 0;padding:0">${d.days.map(x=>`<li style="display:flex;gap:10px;align-items:center;margin:3px 0"><span class="mute small" style="width:84px">${esc(x.day)}</span>
      <span style="flex:1;background:var(--line);border-radius:4px;height:10px" aria-hidden="true"><span style="display:block;height:10px;border-radius:4px;background:var(--accent,#4c8dff);width:${Math.max(2,Math.round(100*x.seconds/maxDay))}%"></span></span>
      <span class="small" style="width:210px">${tsDuration(x.seconds)} · ${x.ran} ran, ${x.remembered} skipped</span></li>`).join("")}</ul></div>`:""}
  ${(d.logTail||[]).length?`<details class="card"><summary>End of the last test output</summary><pre style="white-space:pre-wrap;font-size:12px;margin:8px 0 0">${esc(d.logTail.join("\n"))}</pre></details>`:""}`;
  TS.timer=setTimeout(()=>{if(TAB==="tests")drawTestsTab()},15000);
}
