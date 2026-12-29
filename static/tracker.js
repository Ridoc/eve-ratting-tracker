
window.DATA=window.INITIAL_DATA;
let DATA=window.DATA;
let timerHandle=null;
let modalCloseHandler=null;
const fmtM=v=>(Number(v||0)/1e6).toFixed(2)+"m";
const confWord=n=>(window.eveConfidence?window.eveConfidence(n):{word:n>=10?"high confidence":"too few"}).word;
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
   $("#systemStatus").textContent="ESI not configured";$("#systemStatus").title="Local tracker ready";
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
 $("#systemStatus").textContent=e.last_error?"ESI sync issue":last?"Synced "+relativePast(last):"Not synced yet";$("#systemStatus").title=parts.join(" · ");
 const a=$("#esiAlert");
 if(e.last_error){
   a.textContent="⚠ ESI sync issue — ESI-based values may be stale. Local tracker data is safe.";
   a.title=e.last_error;
   a.classList.remove("hidden");
 }else{
   a.textContent="";a.title="";a.classList.add("hidden");
 }
}
const TRUST_TITLES={pending:"Waiting for ESI wallet data",est:"Estimated from your confirmed runs of this variant",confirmed:"Matched to your ESI wallet"};
function trustBadge(state,title){
 const k=state==="confirmed"?"confirmed":state==="est"?"est":"pending";
 title=title||TRUST_TITLES[k];
 return `<span class="trust-badge is-${k}"${title?` title="${escapeHtml(title)}"`:""}>${k==="est"?"est.":k}</span>`;
}
function renderStats(){
 $("#statBounty").textContent=fmtM(DATA.stats.today_isk);
 $("#statEss").textContent=fmtM(DATA.stats.today_ess);
 $("#statSites").textContent=DATA.stats.today_sites;
 $("#statIskHr").textContent=fmtM(DATA.stats.avg_isk_hr);
 const sub=$("#statBountySub"),np=DATA.stats.today_pending_runs||0;
 if(sub){sub.textContent=np>0?`ESI wallet total · ${np} of today's runs not matched yet`:"";sub.classList.toggle("hidden",!(np>0));}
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
 ${repeatLastHtml(remembered)}
 <div class="field"><label>Anomaly</label><select id="anomaly">${opts}</select></div>
 <div class="field"><label id="variantLabel">Variant</label><div id="variantCards" class="variant-cards" role="radiogroup" aria-labelledby="variantLabel"></div><div class="variant-native"><select id="variant" tabindex="-1" aria-hidden="true"></select></div><div id="variantHint" class="hint"></div></div>
 <div id="siteRefStrip" class="field full site-ref-strip"></div>
 <div class="field full"><label>Participants</label><div class="participants">${DATA.characters.map(c=>participantCard(c,!selected||selected.has(Number(c.id)))).join("")}</div></div>
 <div class="start-row"><button id="startBtn" class="start big">▶ Start</button></div>
 </div>`;
}
// Shown only when the remembered site is still offered and a remembered pilot is still connected.
// The variant that will really start: stored one if still listed, else the site's first variant (matches setupVariants).
function repeatVariant(site){
 const list=(window.VARIANTS||{})[site]||["Default"],stored=DATA.last_variants?.[site];
 return list.includes(stored)?stored:list[0];
}
function repeatLastHtml(pilots){
 const site=DATA.last_site;
 if(!site||!pilots.length||!(DATA.anomalies||[]).includes(site))return "";
 const variant=repeatVariant(site);
 const n=pilots.length;
 return `<div class="field full repeat-last"><button type="button" id="repeatLastBtn" class="secondary" aria-describedby="repeatLastSummary"><span aria-hidden="true">↻</span> Run same as last time</button> <span id="repeatLastSummary" class="muted">${escapeHtml(site)} · ${escapeHtml(variant)} · ${n} pilot${n===1?"":"s"}</span></div>`;
}
function repeatLast(){
 const site=DATA.last_site,a=$("#anomaly");
 a.value=site;a.dispatchEvent(new Event("change",{bubbles:true}));
 const v=$("#variant"),want=repeatVariant(site);
 if([...v.options].some(o=>o.value===want))v.value=want;
 const ids=new Set((DATA.last_participants||[]).map(Number));
 document.querySelectorAll(".participant-card input").forEach(x=>{x.checked=ids.has(Number(x.value))});
 startRun();
}
function setupVariants(){
 const a=$("#anomaly"),v=$("#variant"),h=$("#variantHint"),box=$("#variantCards");
 // The native select stays in the DOM (visually hidden) as the payload source for startRun.
 function paintCards(){
  const cur=v.value;
  box.querySelectorAll(".variant-card").forEach(b=>{const on=b.dataset.variant===cur;b.setAttribute("aria-checked",on?"true":"false");b.tabIndex=on?0:-1});
 }
 function choose(name,focus){
  v.value=name;v.dispatchEvent(new Event("change",{bubbles:true}));paintCards();
  if(focus)box.querySelector(`.variant-card[data-variant="${CSS.escape(name)}"]`)?.focus();
  refreshSiteStrip();
 }
 function update(){
  const list=window.VARIANTS[a.value]||["Default"];
  v.innerHTML=list.map(x=>`<option>${escapeHtml(x)}</option>`).join("");
  const remembered=DATA.last_variants?.[a.value];
  if(remembered&&list.includes(remembered))v.value=remembered;
  h.textContent=window.VARIANT_HINTS[a.value]||"";
  box.innerHTML=list.map(x=>`<button type="button" class="variant-card" role="radio" aria-checked="false" tabindex="-1" data-variant="${escapeHtml(x)}">${escapeHtml(x)}</button>`).join("");
  box.querySelectorAll(".variant-card").forEach(b=>b.addEventListener("click",()=>choose(b.dataset.variant,false)));
  paintCards();refreshSiteStrip();
 }
 box.addEventListener("keydown",e=>{
  const keys={ArrowRight:1,ArrowDown:1,ArrowLeft:-1,ArrowUp:-1};
  if(!(e.key in keys)||e.altKey||e.ctrlKey||e.metaKey)return;
  const names=[...box.querySelectorAll(".variant-card")].map(b=>b.dataset.variant);if(!names.length)return;
  e.preventDefault();choose(names[(names.indexOf(v.value)+keys[e.key]+names.length)%names.length],true);
 });
 a.addEventListener("change",update);update();
 document.querySelector(".participants")?.addEventListener("change",refreshSiteStrip);
}
// One /api/corp request per page load, shared by the start-form strip and the running screen (30-day data, stale-safe).
let corpOnce=null,corpAt=0;
const corpFetch=()=>{if(corpOnce&&Date.now()-corpAt>600000)corpOnce=null;if(!corpOnce){corpAt=Date.now();corpOnce=fetch("/api/corp?days=30").then(r=>{if(!r.ok)corpOnce=null;return r});corpOnce.catch(()=>{corpOnce=null})}return corpOnce.then(r=>r.clone())};
const siteTimesCache=new Map();
function siteTimesFor(site,variant){
 const k=site+"\u0000"+variant;
 if(!siteTimesCache.has(k)){
  const p=fetch(`/api/site-times?anomaly=${encodeURIComponent(site)}&variant=${encodeURIComponent(variant)}`).then(r=>r.ok?r.json():null).catch(()=>null);
  siteTimesCache.set(k,p);p.then(x=>{if(!x||!x.ok)siteTimesCache.delete(k)});
 }
 return siteTimesCache.get(k);
}
function siteStripHtml(site,variant,st,corp,failed){
 const est=st?.estimate||null,ready=!!est?.ready,min=est?.min_runs||3;
 const row=(label,body)=>`<p class="pace-row"><span>${label}</span><b>${body}</b></p>`;
 const ch=DATA.characters||[],checked=[...document.querySelectorAll(".participant-card input:checked")].map(x=>Number(x.value));
 const pilot=ch.find(x=>x.id===checked[0])||ch.find(x=>x.role==="main")||ch[0]||null;
 const pp=pilot?(est?.per_pilot||[]).find(x=>x.character_id===pilot.id):null;
 const fleet=failed?row("Your average · whole fleet","Estimate unavailable. Select the variant again to retry."):ready
  ?row("Your average · whole fleet",`~${fmtM(est.avg_bounty)}/run · ~${fmtM(est.avg_isk_hr)}/h, ${confWord(est.runs)} ${paceBadge("est","Estimated from your confirmed runs of this variant")}`)
  :row("Your average · whole fleet",`${paceBadge("pending","Needs confirmed runs of this variant")} <small>${est?.runs||0} of ${min}</small>`);
 const name=pilot?.name||"you";
 const own=failed?row(`You · ${escapeHtml(name)} · per pilot`,"Estimate unavailable")
  :pp?.ready?row(`You · ${escapeHtml(name)} · per pilot`,`~${fmtM(pp.avg_bounty)}/run · ~${fmtM(pp.avg_isk_hr)}/h, ${confWord(pp.runs)} ${paceBadge("est","Estimated from your confirmed runs of this variant")}`)
  :row(`You · ${escapeHtml(name)} · per pilot`,`${paceBadge("pending","Needs confirmed runs of this variant")}${pp?` <small>${pp.runs} of ${min}</small>`:""}`);
 const usual=st?.fits?.[0]||null,days=corp?.days||30;
 const css=usual&&corp?(corp.ship_sites||[]).find(x=>x.site===site&&(usual.ship_type_id?x.ship_type_id===usual.ship_type_id:x.ship===usual.ship)):null;
 const label=`Corp · ${escapeHtml((css?.ship||usual?.ship)||"your usual ship")} · per pilot, all variants, ${days} days`;
 const cr=css?row(label,`~${fmtM(css.avg_isk)}/run · ~${fmtM(css.avg_isk_hr)}/h · ${css.runs} run${css.runs===1?"":"s"}, ${confWord(css.runs)}`)
  /* failed or corp off */:row(label,failed?"Estimate unavailable":corp===null?"Corp data unavailable":usual?"No corp data for this ship":"Run this variant once to see your usual ship");
 // The whole-fleet line is deliberately not adjacent to the per-pilot corp line: different units, never a comparison.
 return `<span class="small-title">${escapeHtml(site)} · ${escapeHtml(variant)}</span>${fleet}<div class="site-ref-pilot">${own}${cr}</div>`;
}
let siteStripSeq=0;
async function refreshSiteStrip(){
 const box=$("#siteRefStrip"),a=$("#anomaly"),v=$("#variant");if(!box||!a||!v)return;
 const site=a.value,variant=v.value,seq=++siteStripSeq;
 box.innerHTML=`<span class="hint">Loading your averages for ${escapeHtml(site)} · ${escapeHtml(variant)}…</span>`;
 const [st,corp]=await Promise.all([siteTimesFor(site,variant),corpFetch().then(r=>r.ok?r.json():null).catch(()=>null)]);
 if(seq!==siteStripSeq||!$("#siteRefStrip"))return;
 box.innerHTML=siteStripHtml(site,variant,st&&st.ok?st:null,corp&&corp.status==="ok"?corp:null,!(st&&st.ok));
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
let paceElapsed=0,paceRefSec=0;
const paceBadge=(k,t)=>`<span class="trust-badge is-${k}" title="${escapeHtml(t)}">${k==="est"?"est.":k}</span>`;
function paceSyncText(){
 const e=DATA.esi||{},last=e.last_success||e.last_sync,t=last?Date.parse(last):NaN;
 if(!last||Number.isNaN(t))return "ESI not synced yet";
 const m=Math.max(0,Math.floor((Date.now()-t)/60000));return m<1?"ESI last sync just now":`ESI last sync ${m} min ago`;
}
function updatePace(sec){
 paceElapsed=sec;
 const bar=$("#finishProgress");
 if(bar&&paceRefSec>0){
  const over=sec>paceRefSec,txt=over?`+${refDur(sec-paceRefSec)} over usual`:`${refDur(paceRefSec-sec)} to usual finish`,fill=bar.querySelector(".finish-fill"),t=bar.querySelector(".finish-text");
  bar.classList.toggle("is-over",over);bar.setAttribute("aria-valuenow",String(Math.min(Math.round(sec),Math.round(paceRefSec))));
  // Bar scale is 125% of the usual finish so the marker sits at 80% and over-time stays visible.
  fill.style.width=Math.min(100,sec/(paceRefSec*1.25)*100)+"%";
  if(t.textContent!==txt)t.textContent=txt;
 }
 const sy=$("#paceSync"),st=paceSyncText();if(sy&&sy.textContent!==st)sy.textContent=st;
}
function renderPace(run,c){
 const box=$("#paceBox");if(!box)return;
 const est=c.st?.estimate||null,ready=!!est?.ready,min=est?.min_runs||3;
 const pace=c.siteFailed?`<span class="pace-label">Couldn't load your estimate. Reopen the Tracker to retry.</span>`:ready?`<b class="pace-figure">~${fmtM(est.avg_isk_hr)}/h</b> ${paceBadge("est","Estimated from your confirmed runs of this variant")} <span class="pace-label">whole fleet</span> <span class="pace-label">typical, from your past runs</span>`
  :`${paceBadge("pending","Needs confirmed runs of this variant")} <span class="pace-label">Needs ${min} confirmed runs of this variant (you have ${est?.runs||0})</span>`;
 let ref=null;
 if(ready&&Number(est.median_seconds)>0)ref={sec:Number(est.median_seconds),label:"usual finish · your confirmed runs, this variant"};
 else if(c.overall&&Number(c.overall.median_seconds)>0)ref={sec:Number(c.overall.median_seconds),label:`usual finish · your runs, ${c.st?.scope==="variant"?"this variant":"all variants"}`};
 paceRefSec=ref?ref.sec:0;
 const progress=ref?`<div id="finishProgress" class="finish-progress" role="progressbar" aria-label="Progress to usual finish" aria-valuemin="0" aria-valuemax="${Math.round(ref.sec)}" aria-valuenow="0"><div class="finish-track"><div class="finish-fill"></div><i class="finish-marker" style="left:80%"></i></div><div class="finish-meta"><span class="finish-text"></span><span class="finish-label">${escapeHtml(ref.label)}</span></div></div>`:"";
 const avg=ready?`<p><b>~${fmtM(est.avg_bounty)}</b>/run · <b>~${fmtM(est.avg_isk_hr)}</b>/h ${paceBadge("est","Estimated from your confirmed runs of this variant")}</p><small>median ${refDur(est.median_seconds)} · ${est.runs} runs, ${confWord(est.runs)} · ${est.days||90} days</small>`
  :`<p>${paceBadge("pending","Needs confirmed runs of this variant")} ${est?.runs||0} of ${min} confirmed runs</p>`;
 const ch=(typeof DATA!=="undefined"?DATA.characters:[])||[],pn=c.own?(ch.find(x=>x.id===c.own.character_id)?.name||"you"):"you";
 const pp=c.own?(est?.per_pilot||[]).find(x=>x.character_id===c.own.character_id):null;
 const ownRow=pp?.ready?`<p class="pace-row"><span>You · ${escapeHtml(pn)} · per pilot, any ship, this variant, 90 days</span><b>~${fmtM(pp.avg_bounty)}/run · ~${fmtM(pp.avg_isk_hr)}/h, ${confWord(pp.runs)}</b> ${paceBadge("est","Estimated from your confirmed runs of this variant")}</p>`
  :`<p class="pace-row"><span>You · ${escapeHtml(pn)} · per pilot, any ship, this variant</span>${paceBadge("pending","Needs confirmed runs of this variant")}${pp?` <small>${pp.runs} of ${min}</small>`:""}</p>`;
 const css=c.css;
 const corpRow=css?`<p class="pace-row"><span>Corp · ${escapeHtml(css.ship||"ship")} · per pilot, all variants, ${c.corp?.days||30} days</span><b>~${fmtM(css.avg_isk)}/run · ~${fmtM(css.avg_isk_hr)}/h · avg ${refDur(css.avg_duration)} · ${css.runs} run${css.runs===1?"":"s"}, ${confWord(css.runs)}</b></p>`:`<p class="pace-row"><span>Corp · per pilot</span><b>${c.corpFailed?"Corp data unavailable":"No corp data for this ship"}</b></p>`;
 box.innerHTML=`<div class="pace-head"><span class="small-title">Typical pace</span><div class="pace-line">${pace}</div></div>${progress}
  <div class="pace-cards">
   <article class="pace-card" id="paceAvgCard"><span class="small-title">Your average · whole fleet</span>${avg}</article>
   <article class="pace-card" id="paceShipCard"><span class="small-title">Per pilot: you vs corp${(css?.ship||c.own?.ship)?" in "+escapeHtml(css?.ship||c.own.ship):""}</span>${ownRow}${corpRow}</article>
   <article class="pace-card" id="paceBountyCard"><span class="small-title">Bounty</span><p>${paceBadge("pending","Waiting for ESI wallet data")} <span class="hint">awaits ESI</span></p><small>This run's bounty appears after ESI sync. "Confirmed" = matched to your ESI wallet.</small><small id="paceSync"></small></article>
  </div>`;
 updatePace(paceElapsed);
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
 renderPace(run,{st,overall,own,css,corp,siteFailed:!refCache.siteTimes,corpFailed:!refCache.corp});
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
 refCache={runId:run.id,siteTimes:null,corp:null,loaded:false,choice:null};refSeconds=null;refDeltaText="";paceElapsed=0;paceRefSec=0;
 const id=run.id;
 const j=r=>r.status==="fulfilled"&&r.value.ok?r.value.json().catch(()=>null):Promise.resolve(null);
 Promise.allSettled([fetch(`/api/site-times?anomaly=${encodeURIComponent(run.anomaly)}&variant=${encodeURIComponent(run.variant||"")}`),corpFetch()]).then(async rs=>{
  const [a,b]=await Promise.all([j(rs[0]),j(rs[1])]);
  if(refCache.runId!==id)return;
  refCache.siteTimes=a;refCache.corp=b;refCache.loaded=true;renderRefTimes(run);
 }).catch(()=>{});
}
// Optional wave timing: records exist only after the stepper was moved; nothing is sent to the server.
const waveTimeKey=run=>"wavet_"+window.__BOOTSTRAP__.account.id+"_"+run.id;
function waveRecords(run){try{const r=JSON.parse(sessionStorage.getItem(waveTimeKey(run))||"[]");return Array.isArray(r)?r.filter(x=>Number.isFinite(x.wave)&&Number.isFinite(x.at_seconds)):[]}catch{return[]}}
const waveClock=n=>{n=Math.max(0,Math.round(n));return `${Math.floor(n/60)}m ${String(n%60).padStart(2,"0")}s`};
function waveSplitsHtml(run){
 const recs=waveRecords(run);if(!recs.length)return "";
 const rows=[];let wave=0,at=0;
 for(const r of recs){rows.push([wave,Math.max(0,r.at_seconds-at)]);wave=r.wave;at=r.at_seconds}
 rows.push([wave,Math.max(0,Number(run.duration_seconds||0)-at)]);
 return `<details id="waveSplits" class="wave-splits"><summary>Wave splits</summary><ol>${rows.map(([w,s])=>`<li><span>Wave ${w+1}</span><b>${waveClock(s)}</b></li>`).join("")}</ol></details>`;
}
function runningView(run){
 const waves=(window.SITE_DATA[run.anomaly]?.variants||{})[run.variant||"Default"]||[];
 let wave=Number(sessionStorage.getItem("wave_"+window.__BOOTSTRAP__.account.id+"_"+run.id)||0);wave=Math.max(0,Math.min(wave,Math.max(0,waves.length-1)));

 const moveWave=n=>{
  if(n===wave)return;
  wave=n;sessionStorage.setItem("wave_"+window.__BOOTSTRAP__.account.id+"_"+run.id,wave);
  const recs=waveRecords(run);recs.push({wave:n,at_seconds:currentSeconds()});
  sessionStorage.setItem(waveTimeKey(run),JSON.stringify(recs));renderWave();drawTimer();
 };
 const renderWave=()=>{
  const box=$("#waveBox");if(!box)return;
  if(!waves.length){box.innerHTML=`<div class="helper-card"><div class="helper-head"><div><span class="small-title">Site helper</span><h3>Wave data unavailable</h3></div></div><p class="hint">Detailed waves are intentionally omitted for this unverified variant.</p></div>`;return;}
  const w=waves[wave],note=w[2]||"",isTrigger=note.startsWith("TRIGGER");
  const steps=waves.map((x,i)=>`<button class="wave-step ${i===wave?"current":i<wave?"past":""}" data-wave="${i}" title="${escapeHtml(x[0])}">${i+1}</button>`).join("");
  box.innerHTML=`<div class="wave-progress-card">
    <div class="wave-progress-head"><span>Wave Progress</span>${waveRecords(run).length?`<span id="waveNow" class="wave-now">This wave: <b>0m 00s</b></span>`:""}<b>Wave ${wave+1} of ${waves.length}</b></div>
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
  box.querySelectorAll(".wave-step").forEach(btn=>btn.addEventListener("click",()=>{moveWave(Number(btn.dataset.wave))}));
  $("#prevWave")?.addEventListener("click",()=>{if(wave>0)moveWave(wave-1)});
  $("#nextWave")?.addEventListener("click",()=>{if(wave<waves.length-1)moveWave(wave+1)});
 };

 $("#trackerContent").innerHTML=`<div class="running-site-card">
  <div class="running-head">
   <div><div class="eyebrow">${escapeHtml(run.system_name||"Unknown system")}</div><h2>${escapeHtml(run.anomaly)} <span>· ${escapeHtml(run.variant||"Default")}</span></h2><span class="status-chip">Running</span></div>
   <div class="timer-block"><span>Current Site Time</span><div id="timer" class="timer">00:00:00</div></div>
  </div>
  <div class="run-actions top-run-actions"><button id="pauseBtn" class="secondary">${run.is_paused?"▶ Resume":"⏸ Pause"}</button><button id="completeBtn" class="complete big">✓ Complete</button><button id="cancelBtn" class="danger">Discard</button></div>
 </div>
 <section id="paceBox" class="helper-card pace-box"><span class="hint">Loading estimate…</span></section>
 <div id="refTimeBox" class="helper-card ref-time-card"></div>
 <div id="waveBox"></div>`;
 renderWave();loadRefTimes(run);

 if(timerHandle)clearInterval(timerHandle);
 const authoritativeElapsed=()=>Math.max(0,Math.floor(Number(run.duration_seconds||0)));
 let uiElapsed=authoritativeElapsed(),uiAnchor=performance.now(),uiPaused=!!run.is_paused;
 const currentSeconds=()=>uiPaused?uiElapsed:Math.max(0,uiElapsed+Math.floor((performance.now()-uiAnchor)/1000));
 const drawTimer=()=>{const sec=currentSeconds(),timer=$("#timer");if(!timer)return;timer.textContent=[Math.floor(sec/3600),Math.floor(sec%3600/60),sec%60].map(x=>String(x).padStart(2,"0")).join(":");timer.classList.toggle("paused",uiPaused);updateRefDelta(sec);updatePace(sec);const wn=$("#waveNow b");if(wn){const rs=waveRecords(run);wn.textContent=waveClock(sec-(rs.length?rs[rs.length-1].at_seconds:0))}};
 drawTimer();timerHandle=setInterval(drawTimer,250);
 $("#pauseBtn").addEventListener("click",async()=>{
  const b=$("#pauseBtn"),previous={...run},previousElapsed=uiElapsed,previousAnchor=uiAnchor,wasPaused=uiPaused;
  b.disabled=true;
  if(!wasPaused){
   uiElapsed=currentSeconds();uiPaused=true;uiAnchor=performance.now();
   run={...run,is_paused:true,paused_at:new Date().toISOString()};DATA.active=run;b.textContent="▶ Resume";drawTimer();
  }
  try{
   const r=await fetch(`/api/run/${previous.id}/pause`,{method:"POST"}),j=await r.json();
   if(!r.ok)throw new Error(j.error||"Could not update timer.");
   const fallbackElapsed=currentSeconds();
   run=j.run;DATA.active=j.run;
   const serverSeconds=Number(run.duration_seconds);
   uiElapsed=Number.isFinite(serverSeconds)?Math.max(0,Math.floor(serverSeconds)):fallbackElapsed;
   uiPaused=!!run.is_paused;uiAnchor=performance.now();
   b.textContent=uiPaused?"▶ Resume":"⏸ Pause";drawTimer();
  }catch(err){
   run=previous;DATA.active=previous;uiElapsed=previousElapsed;uiAnchor=previousAnchor;uiPaused=wasPaused;
   b.textContent=uiPaused?"▶ Resume":"⏸ Pause";drawTimer();alert(err.message||"Could not update timer.");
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
 <div class="recent-meta"><span>${escapeHtml(r.system_name||"—")}</span><span>${r.duration_label}</span><span>${r.bounty_state==="confirmed"?fmtM(r.combined_bounty):"—"}${trustBadge(r.bounty_state)}</span></div>
 </div>`).join("")}</div>`;
}
function render(){
 renderStats();renderSession();renderRecent();renderEsiStatus();
 if(DATA.active)runningView(DATA.active);
 else{$("#trackerContent").innerHTML=startForm();setupVariants();setupCharacterRoles();$("#startBtn").addEventListener("click",startRun);$("#repeatLastBtn")?.addEventListener("click",repeatLast);queueMicrotask(()=>window.SITE_PICKER?.refresh?.());}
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
  showQuickResult(j.run,j.escalations,j.bounty_pending,j.estimate);
 }catch(err){
  alert(err.message||"Could not prepare completion.");
  if(btn)btn.disabled=false;
  setStatus("");
 }
}
// Completion dialog corp reference: per pilot only (own per-pilot estimate next to the corp per-pilot average), never beside the whole-fleet figure.
async function fillCorpRefLine(run,pilots,estimate){
 const p=pilots.find(x=>x.ship);if(!p||!$("#corpRefLine"))return;
 const corp=await corpFetch().then(r=>r.ok?r.json():null).catch(()=>null);
 const el=$("#corpRefLine");if(!el||!corp||corp.status!=="ok")return;
 const row=(corp.ship_sites||[]).find(x=>x.site===run.anomaly&&(p.ship_type_id?x.ship_type_id===p.ship_type_id:x.ship===p.ship));
 const pp=((estimate&&estimate.per_pilot)||[]).find(x=>x.character_id===p.character_id);
 const own=pp&&pp.ready?`You · ${p.name} · per pilot: ~${fmtM(pp.avg_bounty)}/run, ${confWord(pp.runs)} (this variant). `:"";
 el.textContent=row?`${own}Corp · ${p.ship} · per pilot, this site, all variants, ${corp.days||30} days: ~${fmtM(row.avg_isk)}/run · ${row.runs} run${row.runs===1?"":"s"}, ${confWord(row.runs)}`:`No corp data for ${p.ship} at this site.`;
 el.hidden=false;
}
async function showQuickResult(run,escalations,bountyPending,estimate){
 const m=$("#modalContent"), esc=escalations.map(x=>`<option>${escapeHtml(x)}</option>`).join("");
 const est=estimate&&estimate.ready?estimate:null, secs=run.duration_seconds||0;
 let bountyCell,iskHrCell,noteText;
 if(!bountyPending){
  bountyCell=`${fmtM(run.combined_bounty)}${trustBadge("confirmed")}`;iskHrCell=`${fmtM(run.isk_hr)}${trustBadge("confirmed")}`;noteText="Bounty is already confirmed by ESI.";
 }else if(est){
  bountyCell=`~${fmtM(est.avg_bounty)}${trustBadge("pending")}`;
  iskHrCell=secs>0?`~${fmtM(est.avg_bounty/secs*3600)}/h${trustBadge("est")}`:trustBadge("pending");
  noteText=`Whole-fleet estimate from your ${est.runs} confirmed runs, ${confWord(est.runs)}, of ${run.anomaly} · ${est.variant} (${est.days} days). Bounty is confirmed when ESI syncs.`;
 }else{
  bountyCell=trustBadge("pending");iskHrCell=trustBadge("pending");
  const n=estimate?estimate.runs:0,mn=estimate?estimate.min_runs:3;
  noteText=`Not enough confirmed runs of this variant for an estimate yet (${n} of ${mn}). Bounty is confirmed when ESI syncs.`;
 }
 m.innerHTML=`<div class="modal-head"><div><span class="eyebrow">Site complete</span><h2>${escapeHtml(run.anomaly)}</h2></div><button id="closeResult" class="icon-btn">×</button></div>
 <div class="result-summary"><div><span>Time</span><b>${run.duration_label}</b></div><div><span>Bounty</span><b>${bountyCell}</b></div><div><span>Bounty ISK/hr</span><b>${iskHrCell}</b></div></div>
 <p id="estimateNote" class="hint">${escapeHtml(noteText)}</p>
 ${waveSplitsHtml(run)}
 <div id="shipFitsBox" class="ship-fits-box"><div class="ship-fits-loading muted">Loading ships & fits…</div></div>
 <p id="corpRefLine" class="hint corp-ref-line" hidden></p>
 <p class="hint">Escalation and rare-spawn fields appear when you tick them.</p>
 <div class="quick-options">
  <label class="toggle-row"><input id="gotEsc" type="checkbox"><span>Escalation received</span></label>
  <div id="escFields" class="conditional hidden"><select id="escName"><option value="">Select escalation</option>${esc}</select><select id="escStatus"><option>Pending</option><option>Sold</option><option>Ran Myself</option><option>Expired</option></select></div>
  <label id="escValueRow" class="conditional-value hidden"><span id="escValueLabel">Escalation sale value</span><input id="escValue" class="isk-input" inputmode="numeric" value=""></label>
  <details id="runLootRow" class="run-loot-row"><summary>+ Add loot &amp; salvage value (optional)</summary>
   <div class="details-grid"><label>Loot value (ISK)<input id="runLoot" class="isk-input" inputmode="numeric" value=""></label><label>Salvage value (ISK)<input id="runSalvage" class="isk-input" inputmode="numeric" value=""></label></div>
   <p class="hint">Ordinary site loot and salvage only; escalation and rare-spawn drops go in their own fields. Added to this site's total and counted in Ratting ISK/h (Bounty ISK/h is not affected). Leave empty if you add loot when you end the session.</p></details>
  <label class="toggle-row"><input id="gotRare" type="checkbox"><span>Commander / rare spawn</span></label>
  <div id="rareFields" class="conditional hidden"><select id="rareType"><option>Commander</option><option>Dreadnought</option><option>Titan</option><option>Other</option></select>
    <label class="mini-toggle"><input id="gotRareLoot" type="checkbox"><span>Rare drop / loot value</span></label>
    <label id="rareNameRow" class="rare-name-row">Rare NPC / note <input id="rareName" placeholder="Optional" maxlength="120"></label></div>
  <label id="rareValueRow" class="conditional-value hidden">Rare loot / value<input id="rareValue" class="isk-input" inputmode="numeric" value=""></label>
 </div>
 <label class="result-note">Note <span class="muted">(optional)</span><input id="bonusNote"></label>
 <p class="completion-cancel-note">ⓘ Back to run returns to the timer without saving.</p>
 <div class="modal-actions completion-actions"><button id="cancelCompletion" class="secondary big">Back to run</button><button id="saveNext" class="good big">Save and next site</button></div>`;
 bindIskMask($("#escValue")); bindIskMask($("#rareValue")); bindIskMask($("#runLoot")); bindIskMask($("#runSalvage"));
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
 if(!escalations.length){const gr=$("#gotEsc").closest(".toggle-row");if(gr)gr.style.display="none";$("#gotEsc").checked=false}
 updateFields();showModal(cancel,"completion-modal");

 const [pilots,knownShips]=await Promise.all([fetchPilots(run.id),fetchKnownShips()]);
 if(!$("#shipFitsBox"))return;
 renderShipFits(pilots||[],knownShips);
 fillCorpRefLine(run,pilots||[],estimate);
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
  if(cancelBtn){cancelBtn.disabled=false;cancelBtn.textContent="Back to run";}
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
  rare_spawn_name:$("#gotRare").checked?$("#rareName").value.trim():"",
  rare_spawn_value:$("#gotRare").checked && $("#gotRareLoot").checked?rawIsk($("#rareValue").value):0,
  notes:$("#bonusNote").value||""
 };
 // Only send keys the user filled so an empty row never overwrites a stored value.
 const lootRaw=$("#runLoot").value.trim(),salvRaw=$("#runSalvage").value.trim();
 if(lootRaw)payload.loot_value=rawIsk(lootRaw);
 if(salvRaw)payload.salvage_value=rawIsk(salvRaw);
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
  if(btn){btn.disabled=false;btn.textContent="Save and next site";}
  if(cancelBtn)cancelBtn.disabled=false;
 }
}
function showEndSession(){
 const m=$("#modalContent");
 m.innerHTML=`<div class="modal-head"><div><span class="eyebrow">Finish session</span><h2>Loot & Salvage</h2></div><button id="closeSession" class="icon-btn">×</button></div>
 <p class="hint">Value of everything not yet entered per site.</p>
 ${(()=>{const s=DATA.session||{},l=+s.run_loot||0,v=+s.run_salvage||0;return (l||v)?`<p id="endSessionCounted" class="hint">Already entered per site this session: ${fmtM(l)} loot, ${fmtM(v)} salvage. Add only what is not counted yet.</p>`:""})()}
 <div class="details-grid"><label>Loot value (ISK)<input id="lootValue" class="isk-input" inputmode="numeric" value=""></label><label>Salvage value (ISK)<input id="salvageValue" class="isk-input" inputmode="numeric" value=""></label><label class="full">Session note<input id="sessionNote"></label></div>
 <div class="modal-actions"><button id="finishSession" class="good big">Complete Session</button></div>`;
 bindIskMask($("#lootValue")); bindIskMask($("#salvageValue"));
 $("#closeSession").onclick=hideModal;$("#finishSession").onclick=endSession;showModal();
}
async function endSession(){
 const fin=$("#finishSession");if(fin.disabled)return;fin.disabled=true;
 try{await endSessionRequest()}finally{fin.disabled=false}
}
async function endSessionRequest(){
 const payload={loot_value:rawIsk($("#lootValue").value),salvage_value:rawIsk($("#salvageValue").value),notes:$("#sessionNote").value||"",session_id:DATA.session?.id??null};
 const r=await fetch("/api/session/end",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
 if(r.ok){hideModal();await refreshDashboard();setStatus("Local session saved ✓ · ESI pending");return}
 // Keep the dialog and the typed values: the server explains what to fix (bad amount, session already closed).
 const j=await r.json().catch(()=>({}));
 let err=$("#endSessionError");
 if(!err){err=document.createElement("p");err.id="endSessionError";err.className="hint error";err.style.color="#ff9d83";err.setAttribute("role","alert");$("#finishSession").parentNode.before(err)}
 err.textContent=j.error||"Could not end this session.";
}
async function deleteRunFromTracker(id){
 if(!confirm("Discard this run? Nothing is saved to History."))return;
 const r=await fetch(`/api/run/${id}`,{method:"DELETE"});
 if(r.ok){if(timerHandle)clearInterval(timerHandle);sessionStorage.removeItem("wave_"+window.__BOOTSTRAP__.account.id+"_"+id);await refreshDashboard();}
 else{const j=await r.json().catch(()=>({}));alert(j.error||"Could not discard this run.");if(r.status===404)await refreshDashboard();}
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

