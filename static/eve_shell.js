(()=>{
'use strict';
function updateEveClock(){const el=document.querySelector('[data-eve-clock]');if(!el)return;const d=new Date(),hh=String(d.getUTCHours()).padStart(2,'0'),mm=String(d.getUTCMinutes()).padStart(2,'0'),ss=String(d.getUTCSeconds()).padStart(2,'0');el.textContent=`${hh}:${mm}:${ss}`}
function addScript(src,id,done){if(document.getElementById(id)){done?.();return}const s=document.createElement('script');s.id=id;s.src=src;s.onload=()=>done?.();document.body.appendChild(s)}
function apply(){window.applyNextUpdateV2?.()}
addScript('/static/next_update_v2.js?v=prod-ui-4','next-update-v2-js',()=>window.applyNextUpdateV2?.());
updateEveClock();setInterval(updateEveClock,1000);if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',()=>setTimeout(apply,0));else setTimeout(apply,0);new MutationObserver(apply).observe(document.documentElement,{childList:true,subtree:true})
})();