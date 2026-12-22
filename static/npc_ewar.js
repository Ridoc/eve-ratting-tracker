(function(){
  const esc=s=>String(s??'').replace(/[&<>"']/g,m=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));
  const info=()=>window.EWAR_TAG_INFO||{};
  const has=(o,k)=>Object.prototype.hasOwnProperty.call(o||{},k);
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
  // The wiki marks EWAR per spawn row, and the same NPC carries it in one wave but not another, so tags are
  // stamped onto the wave rows themselves (row[4] tags, row[5] source) from WAVE_EWAR[site][variant][wave][row names].
  let stampedFor=null;
  function stamp(){
    const data=window.WAVE_EWAR;
    if(!data||stampedFor===data)return;
    stampedFor=data;
    const src=window.EWAR_SOURCES||{};
    Object.entries(window.SITE_DATA||{}).forEach(([site,s])=>Object.entries(s.variants||{}).forEach(([variant,waves])=>(waves||[]).forEach(w=>{
      const byRow=data[site]&&data[site][variant]&&data[site][variant][w[0]]||{};
      (w[1]||[]).forEach(r=>{
        if(has(byRow,r[3])){r[4]=byRow[r[3]];r[5]=src[site]}
        else{delete r[4];delete r[5]}
      });
    })));
  }
  function tagsForRow(row){
    stamp();
    const t=row&&row[4];
    return(Array.isArray(t)?t:[]).filter(x=>has(info(),x)).sort((a,b)=>info()[a].priority-info()[b].priority);
  }
  // Class-only rows ("Frigate class") have no individual names; the row's own label stands in for them.
  function rowNames(row){const n=expandNames(row&&row[3]);return n.length?n:(row&&row[3]?[String(row[3])]:[])}
  function priorityDetail(rows){
    const seen=new Map();
    (rows||[]).forEach(r=>{
      const tags=tagsForRow(r);
      if(!tags.length)return;
      const min=Math.min(...tags.map(t=>info()[t].priority));
      rowNames(r).forEach(n=>{if(!seen.has(n))seen.set(n,{name:n,tags,min,src:r[5]})});
    });
    return[...seen.values()].sort((a,b)=>a.min-b.min||(a.name<b.name?-1:a.name>b.name?1:0));
  }
  function priorityList(rows){return priorityDetail(rows).map(x=>x.name)}
  function badges(tags){return tags.map(t=>`<span class="ewar-badge ewar-${esc(t)}" title="${esc(info()[t].title)}">${esc(info()[t].label)}</span>`).join('')}
  function rowBadgesHtml(row){const t=tagsForRow(row);return t.length?`<span class="ewar-badges">${badges(t)}</span>`:''}
  function priorityHtml(rows){
    const list=priorityDetail(rows);
    if(!list.length)return'';
    const hosts=new Map();
    list.forEach(x=>{const src=x.src;if(typeof src==='string'&&src.startsWith('https://')){try{const h=new URL(src).host;if(!hosts.has(h))hosts.set(h,src)}catch(e){}}});
    const links=[...hosts].map(([h,src])=>`<a href="${esc(src)}" target="_blank" rel="noopener noreferrer">${esc(h)}</a>`).join(', ');
    return`<div class="ewar-priority" role="note"><span class="small-title">Priority targets · kill first</span><ol>${list.map(x=>`<li><b>${esc(x.name)}</b> <span class="ewar-badges">${badges(x.tags)}</span></li>`).join('')}</ol><small class="ewar-source">EWAR data: ${links||'source not linked'} · verify in game</small></div>`;
  }
  window.NpcEwar={expandNames,tagsForRow,priorityList,priorityHtml,rowBadgesHtml};
})();
