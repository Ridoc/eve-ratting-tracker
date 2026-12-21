
window.DATA=window.INITIAL_DATA;
let DATA=window.DATA;
let timerHandle=null;
let modalCloseHandler=null;
const fmtM=v=>(Number(v||0)/1e6).toFixed(2)+"m";
const $=s=>document.querySelector(s);
const escapeHtml=s=>String(s??"").replace(/[&<>"']/g,m=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#039;"}[m]));
const rawIsk=v=>Number(String(v??"").replace(/[^0-9]/g,"")||0);
const formatIsk=v=>rawIsk(v).toLocaleString("en-US");
function bindIskMask(el){
 if(!el)return;
 const apply=()=>{el.value=el.value?formatIsk(el.value):""};
 el.addEventListener("input",()=>{
   const digits=String(el.value).replace(/[^0-9]/g,"");
   el.value=digits?Number(digits).toLocaleString("en-US"):"";
 });
 el.addEventListener("blur",apply);
 apply();
}

function setStatus(t){$("#saveStatus").textContent=t||"";}
function relativePast(v){
 if(!v)return null;
 const sec=Math.max(0,Math.floor((Date.now()-new Date(v).getTime())/1000));
 if(sec<60)return "just now";
 if(sec<3600)return Math.floor(sec/60)+"m ago";
 if(sec<86400)return Math.floor(sec/3600)+"h ago";
 return Math.floor(sec/86400)+"d ago";
}
function relativeFuture(v){
 if(!v)return null;
 const sec=Math.max(0,Math.floor((new Date(v).getTime()-Date.now())/1000));
 if(sec<60)return "in <1m";
 if(sec<3600)return "in "+Math.ceil(sec/60)+"m";
 return "in "+Math.ceil(sec/3600)+"h";
}
function renderEsiStatus(){
 const e=DATA.esi||{}, pending=Number(e.pending_runs||0);
 const last=e.last_success||e.last_sync;
 if(e.configured===false){
   $("#systemStatus").textContent="ESI: Not configured · Local tracker ready";
   const a=$("#esiAlert");
   a.textContent="";a.title="";a.classList.add("hidden");
   const sync=$("#syncBtn"); if(sync){sync.disabled=true;sync.title="Connect/configure EVE first to use ESI";}
   return;
 }
 const sync=$("#syncBtn"); if(sync){sync.disabled=false;sync.title="";}
 let next=e.next_check;
 if(!next && last){
   const d=new Date(last);d.setMinutes(d.getMinutes()+Number(e.interval_minutes||30));next=d.toISOString();
 }
 const parts=[last?"Synced "+relativePast(last):"Not synced yet",next?"Next check "+relativeFuture(next):"Auto every "+Number(e.interval_minutes||30)+"m",pending+" run"+(pending===1?"":"s")+" pending bounty data"];
 $("#systemStatus").textContent="ESI: "+parts.join(" · ");
 const a=$("#esiAlert");
 if(e.last_error){
   a.textContent="⚠ ESI sync issue — ESI-based values may be stale. Local tracker data is safe.";
   a.title=e.last_error;
   a.classList.remove("hidden");
 }else{
   a.textContent="";a.title="";a.classList.add("hidden");
 }
}
function renderStats(){
 $("#statBounty").textContent=fmtM(DATA.stats.today_isk);
 $("#statEss").textContent=fmtM(DATA.stats.today_ess);
 $("#statSites").textContent=DATA.stats.today_sites;
 $("#statIskHr").textContent=fmtM(DATA.stats.avg_isk_hr);
}
function participantCard(c,selected=true){
 const main=c.role==="main";
 return `<div class="participant-wrap ${main?"main-character":"alt-character"}">
  <label class="participant-card">
   <input type="checkbox" value="${c.id}" ${selected?"checked":""}>
   <img src="${c.portrait}" alt="${escapeHtml(c.name)}">
   <span class="character-copy"><span>${escapeHtml(c.name)}</span><small>${main?"Main character":"Alt"}</small></span>
   <b>✓</b>
  </label>
  <button type="button" class="role-action ${main?"is-main":""}" data-character-id="${c.id}" ${main?"disabled":""}>${main?"★ Main":"Set as main"}</button>
 </div>`;
}
function setupCharacterRoles(){
 document.querySelectorAll(".role-action:not(.is-main)").forEach(btn=>{
  btn.addEventListener("click",async()=>{
   btn.disabled=true;btn.textContent="Saving…";
   try{
    const r=await fetch(`/api/character/${btn.dataset.characterId}/main`,{method:"POST"});
    if(!r.ok)throw new Error("Could not update character role.");
    await refreshDashboard();
   }catch(err){alert(err.message);btn.disabled=false;btn.textContent="Set as main";}
  });
 });
}
function startForm(){
 const opts=DATA.anomalies.map(x=>`<option>${escapeHtml(x)}</option>`).join("");
 const available=new Set(DATA.characters.map(c=>Number(c.id)));
 const remembered=(Array.isArray(DATA.last_participants)?DATA.last_participants:[]).map(Number).filter(id=>available.has(id));
 const selected=remembered.length?new Set(remembered):null;
 return `<div class="start-layout">
 <div class="field"><label>Anomaly</label><select id="anomaly">${opts}</select></div>
 <div class="field"><label>Variant</label><select id="variant"></select><div id="variantHint" class="hint"></div></div>
 <div class="field full"><label>Participants</label><div class="participants">${DATA.characters.map(c=>participantCard(c,!selected||selected.has(Number(c.id)))).join("")}</div></div>
 <div class="start-row"><button id="startBtn" class="start big">▶ Start Site</button></div>
 </div>`;
}
function setupVariants(){
 const a=$("#anomaly"),v=$("#variant"),h=$("#variantHint");
 function update(){
  const list=window.VARIANTS[a.value]||["Default"];
  v.innerHTML=list.map(x=>`<option>${escapeHtml(x)}</option>`).join("");
  const remembered=DATA.last_variants?.[a.value];
  if(remembered&&list.includes(remembered))v.value=remembered;
  h.textContent=window.VARIANT_HINTS[a.value]||"";
 }
 a.addEventListener("change",update);update();
}
function waveRows(w){
 let rareStarted=false,out="";
 for(const r of w[1]){
   if(!rareStarted && (r[0]==="commander" || r[0]==="capital")){
     rareStarted=true;
     out+=`<div class="rare-separator"><span>Possible Rare Spawn</span></div>`;
   }
   out+=`<div class="rat-row ${rareStarted?"rare-row":""}">
     <img class="eve-icon" src="${window.ICON_URLS[r[0]]||window.ICON_URLS.frigate}" alt="">
     <b>${escapeHtml(r[1])}× ${escapeHtml(r[2])}</b>
     <span>${escapeHtml(r[3])}</span>${window.NpcEwar?.rowBadgesHtml(r)||""}
   </div>`;
 }
 return out;
}
let refCache={runId:null,siteTimes:null,corp:null,loaded:false,choice:null},refSeconds=null,refDeltaText="";
const refDur=n=>{n=Math.max(0,Math.round(Number(n)||0));const h=Math.floor(n/3600),m=Math.floor(n%3600/60),sec=n%60;return h?`${h}h ${String(m).padStart(2,"0")}m ${String(sec).padStart(2,"0")}s`:`${m}m ${String(sec).padStart(2,"0")}s`};
const refShipKey=(id,name)=>id?`t:${id}`:name?`n:${name}`:null;
function updateRefDelta(sec){
 const el=$("#refTimeDelta");if(!el)return;
 let t="";
 if(refSeconds>0){const d=Math.abs(Math.round(refSeconds-sec));t=sec<=refSeconds?`${refDur(d)} left to your median`:`${refDur(d)} over your median`}
 if(t!==refDeltaText||el.textContent!==t){refDeltaText=t;el.textContent=t}
}
function renderRefTimes(run){
 const box=$("#refTimeBox");if(!box||refCache.runId!==run.id||!refCache.loaded)return;
 const st=refCache.siteTimes&&refCache.siteTimes.ok?refCache.siteTimes:null,fits=st?.fits||[],overall=st?.overall||null;
 const corp=refCache.corp&&refCache.corp.status==="ok"?refCache.corp:null;
 const mainId=(typeof DATA!=="undefined"?DATA.characters:[])?.[0]?.id;
 const ships=run.ships||[],own=ships.find(x=>x.character_id===mainId)||ships[0]||null;
 const ownKey=own?refShipKey(own.ship_type_id,own.ship):null;
 let def="all",hint="";
 if(ownKey){
  let i=fits.findIndex(f=>f.ship_key===ownKey&&(f.fit_label||null)===(own.fit_label||null));
  if(i<0)i=fits.findIndex(f=>f.ship_key===ownKey);
  if(i>=0)def=String(i);else if(own.ship)hint=`No runs yet with ${own.ship}`;
 }
 let val=refCache.choice!=null&&(refCache.choice==="all"||fits[Number(refCache.choice)])?refCache.choice:def;
 const opts=[`<option value="all"${val==="all"?" selected":""}>All my ships${overall?` (${overall.runs})`:""}</option>`].concat(fits.map((f,i)=>`<option value="${i}"${val===String(i)?" selected":""}>${escapeHtml(f.ship||"Unknown")} · ${escapeHtml(f.fit_label||"no fit label")} (${f.runs})</option>`)).join("");
 const sel=val==="all"?overall:fits[Number(val)];
 const lines=[];
 if(sel)lines.push(`You: median ${refDur(sel.median_seconds)} · best ${refDur(sel.best_seconds)} · ${sel.runs} run${sel.runs===1?"":"s"} (${st.scope==="variant"?"this variant":"all variants"}, ${st.days||90} days)`);
 const cs=(corp?.site_times||[]).find(x=>x.site===run.anomaly);
 if(cs)lines.push(`Corp · this site: median ${refDur(cs.median_duration)} · ${cs.runs} runs · ${cs.pilots} pilots (${corp.days||30} days)`);
 const refFit=val==="all"?(own?{ship_type_id:own.ship_type_id,ship:own.ship}:null):fits[Number(val)];
 const css=refFit?(corp?.ship_sites||[]).find(x=>x.site===run.anomaly&&(refFit.ship_type_id?x.ship_type_id===refFit.ship_type_id:x.ship===refFit.ship)):null;
 if(css)lines.push(`Corp · ${css.ship||"ship"}: avg ${refDur(css.avg_duration)} · ${css.runs} run${css.runs===1?"":"s"}`);
 refSeconds=sel?Number(sel.median_seconds):cs?Number(cs.median_duration):null;
 if(!lines.length){box.innerHTML=`<span class="small-title">Reference time</span><p class="hint">No reference yet. Complete this site to start your own baseline.</p>`;return}
 box.innerHTML=`<div class="helper-head"><div><span class="small-title">Reference time</span></div><span id="refTimeDelta" class="ref-time-delta" aria-live="off"></span></div>
  <label class="ref-time-select">Reference ship <select id="refShipSelect" aria-label="Reference ship">${opts}</select></label>
  ${hint?`<p class="hint">${escapeHtml(hint)}</p>`:""}
  ${lines.map(l=>`<p class="ref-time-line">${escapeHtml(l)}</p>`).join("")}
  <small class="hint">Reference = median of completed runs, not a target.</small>`;
 $("#refShipSelect")?.addEventListener("change",e=>{refCache.choice=e.target.value;refDeltaText="";renderRefTimes(run)});
 refDeltaText="";
}
function loadRefTimes(run){
 if(refCache.runId===run.id){renderRefTimes(run);return}
 refCache={runId:run.id,siteTimes:null,corp:null,loaded:false,choice:null};refSeconds=null;refDeltaText="";
 const id=run.id;
 const j=r=>r.status==="fulfilled"&&r.value.ok?r.value.json().catch(()=>null):Promise.resolve(null);
 Promise.allSettled([fetch(`/api/site-times?anomaly=${encodeURIComponent(run.anomaly)}&variant=${encodeURIComponent(run.variant||"")}`),fetch("/api/corp?days=30")]).then(async rs=>{
  const [a,b]=await Promise.all([j(rs[0]),j(rs[1])]);
  if(refCache.runId!==id)return;
  refCache.siteTimes=a;refCache.corp=b;refCache.loaded=true;renderRefTimes(run);
 }).catch(()=>{});
}
function runningView(run){
 const waves=(window.SITE_DATA[run.anomaly]?.variants||{})[run.variant||"Default"]||[];
 let wave=Number(sessionStorage.getItem("wave_"+window.__BOOTSTRAP__.account.id+"_"+run.id)||0);wave=Math.max(0,Math.min(wave,Math.max(0,waves.length-1)));

 const renderWave=()=>{
  const box=$("#waveBox");if(!box)return;
  if(!waves.length){box.innerHTML=`<div class="helper-card"><div class="helper-head"><div><span class="small-title">Site helper</span><h3>Wave data unavailable</h3></div></div><p class="hint">Detailed waves are intentionally omitted for this unverified variant.</p></div>`;return;}
  const w=waves[wave],note=w[2]||"",isTrigger=note.startsWith("TRIGGER");
  const steps=waves.map((x,i)=>`<button class="wave-step ${i===wave?"current":i<wave?"past":""}" data-wave="${i}" title="${escapeHtml(x[0])}">${i+1}</button>`).join("");
  box.innerHTML=`<div class="wave-progress-card">
    <div class="wave-progress-head"><span>Wave Progress</span><b>Wave ${wave+1} of ${waves.length}</b></div>
    <div class="wave-stepper">${steps}</div>
   </div>
   <div class="wave-detail-grid">
    <div class="helper-card wave-composition">
      <div class="helper-head"><div><span class="small-title">Current wave</span><h3>${escapeHtml(w[0])}</h3></div><b>${wave+1}/${waves.length}</b></div>
      ${window.NpcEwar?.priorityHtml(w[1])||""}
      ${waveRows(w)}
      ${!isTrigger && note?`<div class="wave-note">${escapeHtml(note)}</div>`:""}
    </div>
    <aside class="trigger-card ${isTrigger?"has-trigger":"no-trigger"}">
      <span class="small-title">Trigger</span>
      ${isTrigger?`<b>⚠ ${escapeHtml(note.replace(/^TRIGGER:\s*/,""))}</b><small>Use this trigger instruction for the current wave.</small>`:`<b>No specific trigger</b><small>${note?escapeHtml(note):"Follow the listed wave composition."}</small>`}
    </aside>
   </div>
   <div class="helper-nav wave-nav"><button id="prevWave" ${wave===0?"disabled":""}>← Previous Wave</button><button id="nextWave" class="good" ${wave===waves.length-1?"disabled":""}>${wave===waves.length-1?"Final Wave":"Next Wave →"}</button></div>`;
  box.querySelectorAll(".wave-step").forEach(btn=>btn.addEventListener("click",()=>{wave=Number(btn.dataset.wave);sessionStorage.setItem("wave_"+window.__BOOTSTRAP__.account.id+"_"+run.id,wave);renderWave()}));
  $("#prevWave")?.addEventListener("click",()=>{if(wave>0){wave--;sessionStorage.setItem("wave_"+window.__BOOTSTRAP__.account.id+"_"+run.id,wave);renderWave()}});
  $("#nextWave")?.addEventListener("click",()=>{if(wave<waves.length-1){wave++;sessionStorage.setItem("wave_"+window.__BOOTSTRAP__.account.id+"_"+run.id,wave);renderWave()}});
 };

 $("#trackerContent").innerHTML=`<div class="running-site-card">
  <div class="running-head">
   <div><div class="eyebrow">${escapeHtml(run.system_name||"Unknown system")}</div><h2>${escapeHtml(run.anomaly)} <span>· ${escapeHtml(run.variant||"Default")}</span></h2><span class="status-chip">Running</span></div>
   <div class="timer-block"><span>Current Site Time</span><div id="timer" class="timer">00:00:00</div></div>
  </div>
  <div class="run-actions top-run-actions"><button id="pauseBtn" class="secondary">${run.is_paused?"▶ Resume Timer":"⏸ Pause Timer"}</button><button id="completeBtn" class="complete big">✓ Complete Site</button><button id="cancelBtn" class="danger">Delete Test / Cancel</button></div>
 </div>
 <div id="refTimeBox" class="helper-card ref-time-card"></div>
 <div id="waveBox"></div>`;
 renderWave();loadRefTimes(run);

 if(timerHandle)clearInterval(timerHandle);
 const authoritativeElapsed=()=>Math.max(0,Math.floor(Number(run.duration_seconds||0)));
 let uiElapsed=authoritativeElapsed(),uiAnchor=performance.now(),uiPaused=!!run.is_paused;
 const currentSeconds=()=>uiPaused?uiElapsed:Math.max(0,uiElapsed+Math.floor((performance.now()-uiAnchor)/1000));
 const drawTimer=()=>{const sec=currentSeconds(),timer=$("#timer");if(!timer)return;timer.textContent=[Math.floor(sec/3600),Math.floor(sec%3600/60),sec%60].map(x=>String(x).padStart(2,"0")).join(":");timer.classList.toggle("paused",uiPaused);updateRefDelta(sec)};
 drawTimer();timerHandle=setInterval(drawTimer,250);
 $("#pauseBtn").addEventListener("click",async()=>{
  const b=$("#pauseBtn"),previous={...run},previousElapsed=uiElapsed,previousAnchor=uiAnchor,wasPaused=uiPaused;
  b.disabled=true;
  if(!wasPaused){
   uiElapsed=currentSeconds();uiPaused=true;uiAnchor=performance.now();
   run={...run,is_paused:true,paused_at:new Date().toISOString()};DATA.active=run;b.textContent="▶ Resume Timer";drawTimer();
  }
  try{
   const r=await fetch(`/api/run/${previous.id}/pause`,{method:"POST"}),j=await r.json();
   if(!r.ok)throw new Error(j.error||"Could not update timer.");
   const fallbackElapsed=currentSeconds();
   run=j.run;DATA.active=j.run;
   const serverSeconds=Number(run.duration_seconds);
   uiElapsed=Number.isFinite(serverSeconds)?Math.max(0,Math.floor(serverSeconds)):fallbackElapsed;
   uiPaused=!!run.is_paused;uiAnchor=performance.now();
   b.textContent=uiPaused?"▶ Resume Timer":"⏸ Pause Timer";drawTimer();
  }catch(err){
   run=previous;DATA.active=previous;uiElapsed=previousElapsed;uiAnchor=previousAnchor;uiPaused=wasPaused;
   b.textContent=uiPaused?"▶ Resume Timer":"⏸ Pause Timer";drawTimer();alert(err.message||"Could not update timer.");
  }finally{b.disabled=false;}
 });
 $("#completeBtn").addEventListener("click",()=>completeRun(run.id));
 $("#cancelBtn").addEventListener("click",()=>deleteRunFromTracker(run.id));
}
function renderSession(){
 const host=$("#sessionStrip");
 if(!DATA.session){host.innerHTML="";return;}
 host.innerHTML=`<div class="session-strip"><div><b>Session #${DATA.session.id}</b> · ${DATA.session.sites} completed sites · ${fmtM(DATA.session.bounty)} bounty</div>${!DATA.active?`<button id="endSessionBtn" class="good">End Session · Add Loot & Salvage</button>`:""}</div>`;
 $("#endSessionBtn")?.addEventListener("click",showEndSession);
}
function renderRecent(){
 const h=$("#recentRuns");
 if(!DATA.recent.length){h.innerHTML='<div class="empty">No completed runs yet.</div>';return;}
 h.innerHTML=`<div class="recent-grid">${DATA.recent.slice(0,8).map(r=>`<div class="recent-card">
 <div><b>${escapeHtml(r.anomaly)}</b><small>${escapeHtml(r.variant||"")}</small></div>
 <div class="recent-meta"><span>${escapeHtml(r.system_name||"—")}</span><span>${r.duration_label}</span><span>${fmtM(r.combined_bounty)}</span></div>
 </div>`).join("")}</div>`;
}
function render(){
 renderStats();renderSession();renderRecent();renderEsiStatus();
 if(DATA.active)runningView(DATA.active);
 else{$("#trackerContent").innerHTML=startForm();setupVariants();setupCharacterRoles();$("#startBtn").addEventListener("click",startRun);queueMicrotask(()=>window.SITE_PICKER?.refresh?.());}
}
async function refreshDashboard(){
 const r=await fetch("/api/dashboard"); if(r.ok){DATA=await r.json();render();}
}
async function refreshBackgroundStatus(){
 try{
  const r=await fetch("/api/dashboard");if(!r.ok)return;
  const fresh=await r.json();
  DATA.esi=fresh.esi;DATA.stats=fresh.stats;DATA.recent=fresh.recent;DATA.session=fresh.session;
  renderStats();renderRecent();renderSession();renderEsiStatus();
 }catch{}
}
function startingView(payload){
 if(timerHandle)clearInterval(timerHandle);
 $("#trackerContent").innerHTML=`<div class="running-head"><div><div class="eyebrow">Starting site…</div><h2>${escapeHtml(payload.anomaly)} <span>· ${escapeHtml(payload.variant||"Default")}</span></h2></div><div id="timer" class="timer">00:00:00</div></div>
 <div class="starting-cloud"><span class="pulse-dot"></span><div><b>Timer started locally</b><small>Saving the site start to the cloud…</small></div></div>
 <div class="run-actions"><button class="secondary" disabled>Saving start…</button></div>`;
 const started=performance.now();
 const tick=()=>{
  const sec=Math.max(0,Math.floor((performance.now()-started)/1000));
  const timer=$("#timer");if(timer)timer.textContent=[Math.floor(sec/3600),Math.floor(sec%3600/60),sec%60].map(x=>String(x).padStart(2,"0")).join(":");
 };
 tick();timerHandle=setInterval(tick,250);
}

async function startRun(){
 const btn=$("#startBtn");btn.disabled=true;setStatus("Starting…");
 const participants=[...document.querySelectorAll(".participant-card input:checked")].map(x=>Number(x.value));
 const payload={anomaly:$("#anomaly").value,variant:$("#variant").value,participants};
 if(!participants.length){alert("Choose at least one participant.");btn.disabled=false;setStatus("");return;}
 startingView(payload);
 const controller=new AbortController(); const timeout=setTimeout(()=>controller.abort(),60000);
 try{
  const r=await fetch("/api/run/start",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload),signal:controller.signal});
  let j={}; try{j=await r.json()}catch{}
  if(!r.ok)throw new Error(j.error||`Could not start (${r.status})`);
  DATA.last_participants=[...participants];
  DATA.last_variants={...(DATA.last_variants||{}),[payload.anomaly]:payload.variant||"Default"};
  DATA.last_site=payload.anomaly;
  DATA.active=j.run;DATA.session=DATA.session||{id:j.session_id,sites:0,bounty:0};setStatus("Local data saved ✓ · ESI pending");renderSession();runningView(j.run);
  fetch(`/api/run/${j.run.id}/ships/detect`,{method:"POST"}).catch(()=>{});
 }catch(err){
  try{
   const check=await fetch("/api/dashboard");if(check.ok){
    DATA=await check.json();
    if(DATA.active){setStatus("Site start confirmed ✓");render();return;}
   }
  }catch{}
  if(timerHandle)clearInterval(timerHandle);
  alert(err.name==="AbortError"?"The cloud took too long to confirm the site start. No active site was found.":"Could not start site: "+err.message);
  render();setStatus("");
 }finally{clearTimeout(timeout);}
}
let knownShipsCache=null;
async function fetchKnownShips(){
 if(knownShipsCache)return knownShipsCache;
 try{
  const r=await fetch("/api/ships/known");
  if(r.ok){const j=await r.json();knownShipsCache=j.ok?(j.ships||[]):[];return knownShipsCache;}
 }catch{}
 return [];
}
async function fetchPilots(rid){
 try{
  const r=await fetch(`/api/run/${rid}`);
  if(!r.ok)return null;
  const j=await r.json();
  return j.ok?(j.pilots||[]):null;
 }catch{return null;}
}
function shipFitRow(p){
 const name=escapeHtml(p.name||"");
 const hasEft=!!(p.fit_eft&&p.fit_eft.trim());
 return `<div class="ship-fit-row" data-cid="${p.character_id}">
  <span class="ship-fit-name">${name}</span>
  <input class="ship-fit-ship" list="knownShipsList" placeholder="Ship" maxlength="100" aria-label="Ship for ${name}" value="${escapeHtml(p.ship||"")}">
  <input class="ship-fit-label" placeholder="Fit label" maxlength="80" aria-label="Fit label for ${name}" value="${escapeHtml(p.fit_label||"")}">
  <button type="button" class="ship-fit-eft-toggle tiny" aria-expanded="${hasEft}">EFT${hasEft?" ●":""}</button>
  <textarea class="ship-fit-eft${hasEft?"":" hidden"}" placeholder="Paste EFT fit (optional)" aria-label="EFT fit for ${name}">${escapeHtml(p.fit_eft||"")}</textarea>
 </div>`;
}
function renderShipFits(pilots,knownShips){
 const box=$("#shipFitsBox");if(!box)return;
 const options=(knownShips||[]).map(s=>`<option value="${escapeHtml(s.ship||"")}">`).join("");
 box.innerHTML=`<datalist id="knownShipsList">${options}</datalist>
  <div class="ship-fits-head"><span class="eyebrow">Ships & Fits</span></div>
  ${pilots.map(shipFitRow).join("") || '<div class="empty">No pilot data for this run.</div>'}`;
 box.querySelectorAll(".ship-fit-row").forEach(row=>{
  row.querySelector(".ship-fit-ship").addEventListener("input",()=>{row.dataset.dirtyShip="1"});
  row.querySelector(".ship-fit-label").addEventListener("input",()=>{row.dataset.dirtyFitLabel="1"});
  const toggle=row.querySelector(".ship-fit-eft-toggle"),area=row.querySelector(".ship-fit-eft");
  toggle.addEventListener("click",()=>{
   const open=area.classList.toggle("hidden")===false;
   toggle.setAttribute("aria-expanded",String(open));
   toggle.textContent=open||area.value.trim()?"EFT ●":"EFT";
  });
  area.addEventListener("input",()=>{row.dataset.dirtyFitEft="1";toggle.textContent=(!area.classList.contains("hidden")||area.value.trim())?"EFT ●":"EFT";});
 });
}
function refreshUntouchedShipFits(pilots){
 for(const p of pilots||[]){
  const row=document.querySelector(`.ship-fit-row[data-cid="${p.character_id}"]`);
  if(!row)continue;
  if(row.dataset.dirtyShip!=="1"){const el=row.querySelector(".ship-fit-ship");if(el)el.value=p.ship||"";}
  if(row.dataset.dirtyFitLabel!=="1"){const el=row.querySelector(".ship-fit-label");if(el)el.value=p.fit_label||"";}
  if(row.dataset.dirtyFitEft!=="1"){const el=row.querySelector(".ship-fit-eft");if(el)el.value=p.fit_eft||"";}
 }
}
function collectDirtyShipFits(){
 const pilots=[];
 document.querySelectorAll(".ship-fit-row").forEach(row=>{
  const entry={character_id:Number(row.dataset.cid)};let dirty=false;
  if(row.dataset.dirtyShip==="1"){entry.ship_name=row.querySelector(".ship-fit-ship").value;dirty=true;}
  if(row.dataset.dirtyFitLabel==="1"){entry.fit_label=row.querySelector(".ship-fit-label").value;dirty=true;}
  if(row.dataset.dirtyFitEft==="1"){entry.fit_eft=row.querySelector(".ship-fit-eft").value;dirty=true;}
  if(dirty)pilots.push(entry);
 });
 return pilots;
}
async function completeRun(id){
 const btn=$("#completeBtn");if(btn)btn.disabled=true;setStatus("Freezing completion time…");
 try{
  const r=await fetch(`/api/run/${id}/prepare-completion`,{method:"POST"});const j=await r.json();
  if(!r.ok)throw new Error(j.error||"Could not prepare completion.");
  if(timerHandle)clearInterval(timerHandle);
  DATA.active=j.run;
  setStatus("Completion pending · timer frozen");
  showQuickResult(j.run,j.escalations,j.bounty_pending);
 }catch(err){
  alert(err.message||"Could not prepare completion.");
  if(btn)btn.disabled=false;
  setStatus("");
 }
}
async function showQuickResult(run,escalations,bountyPending){
 const m=$("#modalContent"), esc=escalations.map(x=>`<option>${escapeHtml(x)}</option>`).join("");
 m.innerHTML=`<div class="modal-head"><div><span class="eyebrow">Site complete</span><h2>${escapeHtml(run.anomaly)}</h2></div><button id="closeResult" class="icon-btn">×</button></div>
 <div class="result-summary"><div><span>Time</span><b>${run.duration_label}</b></div><div><span>Bounty</span><b>${bountyPending?"Pending ESI sync":fmtM(run.combined_bounty)}</b></div><div><span>Bounty ISK/hr</span><b>${bountyPending?"—":fmtM(run.isk_hr)}</b></div></div>
 <div id="shipFitsBox" class="ship-fits-box"><div class="ship-fits-loading muted">Loading ships & fits…</div></div>
 <p class="hint">Only the details relevant to this result will appear.</p>
 <div class="quick-options">
  <label class="toggle-row"><input id="gotEsc" type="checkbox"><span>Escalation received</span></label>
  <div id="escFields" class="conditional hidden"><select id="escName"><option value="">Select escalation</option>${esc}</select><select id="escStatus"><option>Pending</option><option>Sold</option><option>Ran Myself</option><option>Expired</option></select></div>
  <label id="escValueRow" class="conditional-value hidden"><span id="escValueLabel">Escalation sale value</span><input id="escValue" class="isk-input" inputmode="numeric" value=""></label>
  <label class="toggle-row"><input id="gotRare" type="checkbox"><span>Rare spawn</span></label>
  <div id="rareFields" class="conditional hidden"><select id="rareType"><option>Commander</option><option>Dreadnought</option><option>Titan</option><option>Other</option></select>
    <label class="mini-toggle"><input id="gotRareLoot" type="checkbox"><span>Loot / value dropped</span></label></div>
  <label id="rareValueRow" class="conditional-value hidden">Rare loot / value<input id="rareValue" class="isk-input" inputmode="numeric" value=""></label>
 </div>
 <label class="result-note">Note <span class="muted">(optional)</span><input id="bonusNote"></label>
 <p class="completion-cancel-note">ⓘ Cancel Completion returns you to the active site and resumes the timer without saving completion.</p>
 <div class="modal-actions completion-actions"><button id="cancelCompletion" class="secondary big">Cancel Completion</button><button id="saveNext" class="good big">Save & Next Site</button></div>`;
 bindIskMask($("#escValue")); bindIskMask($("#rareValue"));
 const updateFields=()=>{
  const gotEsc=$("#gotEsc").checked, sold=gotEsc && ["Sold","Ran Myself"].includes($("#escStatus").value);
  const gotRare=$("#gotRare").checked, gotLoot=gotRare && $("#gotRareLoot").checked;
  $("#escFields").classList.toggle("hidden",!gotEsc);
  $("#escValueRow").classList.toggle("hidden",!sold);
  $("#escValueLabel").textContent=$("#escStatus").value==="Ran Myself"?"Drop / Loot Value (ISK)":"Escalation sale value";
  $("#rareFields").classList.toggle("hidden",!gotRare);
  $("#rareValueRow").classList.toggle("hidden",!gotLoot);
 };
 $("#gotEsc").onchange=updateFields;$("#escStatus").onchange=updateFields;
 $("#gotRare").onchange=updateFields;$("#gotRareLoot").onchange=updateFields;
 const cancel=()=>cancelCompletion(run.id);
 $("#closeResult").onclick=cancel;
 $("#cancelCompletion").onclick=cancel;
 $("#saveNext").onclick=()=>finishResult(run.id);
 updateFields();showModal(cancel,"completion-modal");

 const [pilots,knownShips]=await Promise.all([fetchPilots(run.id),fetchKnownShips()]);
 if(!$("#shipFitsBox"))return;
 renderShipFits(pilots||[],knownShips);
 fetch(`/api/run/${run.id}/ships/detect`,{method:"POST"}).catch(()=>{}).then(async()=>{
  const fresh=await fetchPilots(run.id);
  if(fresh && $("#shipFitsBox"))refreshUntouchedShipFits(fresh);
 });
}
async function cancelCompletion(id){
 const cancelBtn=$("#cancelCompletion"),saveBtn=$("#saveNext");
 if(cancelBtn){cancelBtn.disabled=true;cancelBtn.textContent="Resuming…";}
 if(saveBtn)saveBtn.disabled=true;
 try{
  const r=await fetch(`/api/run/${id}/cancel-completion`,{method:"POST"});const j=await r.json();
  if(!r.ok)throw new Error(j.error||"Could not resume the site.");
  DATA.active=j.run;
  hideModal();
  setStatus("Completion canceled · timer resumed");
  runningView(j.run);
 }catch(err){
  alert(err.message||"Could not resume the site.");
  if(cancelBtn){cancelBtn.disabled=false;cancelBtn.textContent="Cancel Completion";}
  if(saveBtn)saveBtn.disabled=false;
 }
}
async function finishResult(id){
 const btn=$("#saveNext"),cancelBtn=$("#cancelCompletion");
 if(btn){btn.disabled=true;btn.textContent="Saving…";}
 if(cancelBtn)cancelBtn.disabled=true;
 const payload={
  escalation_name:$("#gotEsc").checked?$("#escName").value:"",
  escalation_status:$("#gotEsc").checked?$("#escStatus").value:"",
  escalation_sale_value:$("#gotEsc").checked && ["Sold","Ran Myself"].includes($("#escStatus").value)?rawIsk($("#escValue").value):0,
  rare_spawn_type:$("#gotRare").checked?$("#rareType").value:"",
  rare_spawn_value:$("#gotRare").checked && $("#gotRareLoot").checked?rawIsk($("#rareValue").value):0,
  notes:$("#bonusNote").value||""
 };
 try{
  const bonus=await fetch(`/api/run/${id}/bonus`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
  let bonusJson={}; try{bonusJson=await bonus.json()}catch{}
  if(!bonus.ok)throw new Error(bonusJson.error||`Save failed (${bonus.status})`);

  const complete=await fetch(`/api/run/${id}/complete`,{method:"POST"});
  let completeJson={};try{completeJson=await complete.json()}catch{}
  if(!complete.ok)throw new Error(completeJson.error||`Completion failed (${complete.status})`);

  const dirtyShips=collectDirtyShipFits();
  let shipsError=null;
  if(dirtyShips.length){
   try{
    const sr=await fetch(`/api/run/${id}/ships`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({pilots:dirtyShips})});
    if(!sr.ok){const j=await sr.json().catch(()=>({}));shipsError=j.error||`Ships save failed (${sr.status})`;}
   }catch(err){shipsError=err.message||"network error";}
  }

  if(timerHandle)clearInterval(timerHandle);
  sessionStorage.removeItem("wave_"+window.__BOOTSTRAP__.account.id+"_"+id);
  hideModal();
  await refreshDashboard();
  setStatus(shipsError?`⚠ Ships & fits not saved (site data saved ✓): ${shipsError}`:"Local data saved ✓ · ESI pending");
 }catch(err){
  alert("Could not save site result: "+err.message);
  if(btn){btn.disabled=false;btn.textContent="Save & Next Site";}
  if(cancelBtn)cancelBtn.disabled=false;
 }
}
function showEndSession(){
 const m=$("#modalContent");
 m.innerHTML=`<div class="modal-head"><div><span class="eyebrow">Finish session</span><h2>Loot & Salvage</h2></div><button id="closeSession" class="icon-btn">×</button></div>
 <p class="hint">One value for everything you collected after the session.</p>
 <div class="details-grid"><label>Loot value (ISK)<input id="lootValue" class="isk-input" inputmode="numeric" value=""></label><label>Salvage value (ISK)<input id="salvageValue" class="isk-input" inputmode="numeric" value=""></label><label class="full">Session note<input id="sessionNote"></label></div>
 <div class="modal-actions"><button id="finishSession" class="good big">Complete Session</button></div>`;
 bindIskMask($("#lootValue")); bindIskMask($("#salvageValue"));
 $("#closeSession").onclick=hideModal;$("#finishSession").onclick=endSession;showModal();
}
async function endSession(){
 const payload={loot_value:rawIsk($("#lootValue").value),salvage_value:rawIsk($("#salvageValue").value),notes:$("#sessionNote").value||""};
 const r=await fetch("/api/session/end",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
 if(r.ok){hideModal();await refreshDashboard();setStatus("Local session saved ✓ · ESI pending");}
}
async function deleteRunFromTracker(id){
 if(!confirm("Delete/cancel this run? Use this for test runs. This cannot be undone."))return;
 const r=await fetch(`/api/run/${id}`,{method:"DELETE"});if(r.ok){if(timerHandle)clearInterval(timerHandle);sessionStorage.removeItem("wave_"+window.__BOOTSTRAP__.account.id+"_"+id);await refreshDashboard();}
}
function showModal(onClose=null,extraClass=""){
 modalCloseHandler=typeof onClose==="function"?onClose:null;
 const modal=$("#modalContent");
 if(modal)modal.className="modal"+(extraClass?" "+extraClass:"");
 $("#modalBackdrop").classList.remove("hidden");
}
function hideModal(){
 $("#modalBackdrop").classList.add("hidden");
 const modal=$("#modalContent");if(modal)modal.className="modal";
 modalCloseHandler=null;
}
window.TRACKER_MODAL={show:showModal,hide:hideModal};
$("#modalBackdrop").addEventListener("click",e=>{
 if(e.target.id!=="modalBackdrop")return;
 if(modalCloseHandler)modalCloseHandler();else hideModal();
});
$("#syncBtn").addEventListener("click",async()=>{
 const b=$("#syncBtn");b.disabled=true;b.textContent="Syncing ESI…";setStatus("Connecting to ESI… local tracker remains available");
 try{
  const r=await fetch("/api/sync",{method:"POST"});let j={};try{j=await r.json()}catch{}
  if(j.dashboard){DATA=j.dashboard;render();}
  if(!r.ok || j.ok===false){
   setStatus("Local data safe ✓ · ESI sync had errors");
   if(j.errors?.length)console.warn("ESI sync:",j.errors);
  }else setStatus("ESI updated ✓");
 }catch(err){
  setStatus("Local data safe ✓ · ESI unavailable");
 }finally{b.disabled=false;b.textContent="↻ Sync ESI";}
});
render();
if(DATA.esi?.pending_runs) setStatus(`${DATA.esi.pending_runs} completed run${DATA.esi.pending_runs===1?"":"s"} pending ESI sync`);
setInterval(refreshBackgroundStatus,60000);

