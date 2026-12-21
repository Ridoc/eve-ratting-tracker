(function(){
  const esc=s=>String(s??'').replace(/[&<>"']/g,m=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));
  const info=()=>window.EWAR_TAG_INFO||{},table=()=>window.NPC_EWAR_TAGS||{};
  function expandNames(s){
    s=String(s||'').trim();
    if(!s||s.includes('+'))return[];
    const parts=s.split(' / ').map(x=>x.trim()).filter(Boolean);
    if(!parts.length)return[];
    const first=parts[0],words=first.split(/\s+/),prefix=words.slice(0,-1).join(' ');
    const out=[first];
    parts.slice(1).forEach(p=>out.push(prefix?prefix+' '+p:p));
    return[...new Set(out)];
  }
  function entryFor(name){const e=Object.prototype.hasOwnProperty.call(table(),name)?table()[name]:null;return e&&Array.isArray(e.tags)?e:null}
  function validTags(e){return e?e.tags.filter(t=>Object.prototype.hasOwnProperty.call(info(),t)):[]}
  function tagsForName(name){return validTags(entryFor(name))}
  function candidateNames(raw){
    const names=expandNames(raw);
    String(raw||'').split(' / ').slice(1).map(x=>x.trim()).filter(x=>x.split(/\s+/).length>=2).forEach(x=>names.push(x));
    return[...new Set(names)];
  }
  function tagsForRow(row){
    const set=new Set();
    candidateNames(row&&row[3]).forEach(n=>tagsForName(n).forEach(t=>set.add(t)));
    return[...set].sort((a,b)=>info()[a].priority-info()[b].priority);
  }
  function priorityDetail(rows){
    const seen=new Map();
    (rows||[]).forEach(r=>expandNames(r&&r[3]).forEach(n=>{
      const tags=tagsForName(n);
      if(tags.length&&!seen.has(n))seen.set(n,{name:n,tags,min:Math.min(...tags.map(t=>info()[t].priority))});
    }));
    return[...seen.values()].sort((a,b)=>a.min-b.min||(a.name<b.name?-1:a.name>b.name?1:0));
  }
  function priorityList(rows){return priorityDetail(rows).map(x=>x.name)}
  function badges(tags){return tags.map(t=>`<span class="ewar-badge ewar-${esc(t)}" title="${esc(info()[t].title)}">${esc(info()[t].label)}</span>`).join('')}
  function rowBadgesHtml(row){const t=tagsForRow(row);return t.length?`<span class="ewar-badges">${badges(t)}</span>`:''}
  function priorityHtml(rows){
    const list=priorityDetail(rows);
    if(!list.length)return'';
    const hosts=new Map();
    list.forEach(x=>{const src=entryFor(x.name).src;if(typeof src==='string'&&src.startsWith('https://')){try{const h=new URL(src).host;if(!hosts.has(h))hosts.set(h,src)}catch(e){}}});
    const links=[...hosts].map(([h,src])=>`<a href="${esc(src)}" target="_blank" rel="noopener noreferrer">${esc(h)}</a>`).join(', ');
    return`<div class="ewar-priority" role="note"><span class="small-title">Priority targets · kill first</span><ol>${list.map(x=>`<li><b>${esc(x.name)}</b> <span class="ewar-badges">${badges(x.tags)}</span></li>`).join('')}</ol><small class="ewar-source">EWAR data: ${links||'source not linked'} · verify in game</small></div>`;
  }
  window.NpcEwar={expandNames,tagsForName,tagsForRow,priorityList,priorityHtml,rowBadgesHtml};
})();
