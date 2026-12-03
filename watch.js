/* Liked / Disliked buttons, shared by every page that shows a marker or a scene.
   👍 up = Liked (worth coming back to); 👎 down = Disliked (not wanted, to clear out later). Listed on /likes. One of the two per item;
   tapping the lit one takes it off. Never a vote: the click stops here.
   wlButtons("m" | "s", id) -> the two buttons' HTML. Pages may define toast(msg). */
const WL=new Map();   // "m:123" / "s:45" -> "up" | "down"
const WL_ICONS={up:'<path d="M7 11v8a1 1 0 0 1 -1 1h-2a1 1 0 0 1 -1 -1v-7a1 1 0 0 1 1 -1h3a4 4 0 0 0 4 -4v-1a2 2 0 0 1 4 0v5h3a2 2 0 0 1 2 2l-1 5a2 3 0 0 1 -2 2h-7a3 3 0 0 1 -3 -3" />',
  down:'<path d="M7 13v-8a1 1 0 0 0 -1 -1h-2a1 1 0 0 0 -1 1v7a1 1 0 0 0 1 1h3a4 4 0 0 1 4 4v1a2 2 0 0 0 4 0v-5h3a2 2 0 0 0 2 -2l-1 -5a2 3 0 0 0 -2 -2h-7a3 3 0 0 0 -3 3" />'};
const wlSvg=v=>`<svg viewBox="0 0 24 24" width="1em" height="1em" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${WL_ICONS[v]}</svg>`;
function wlButtons(k,id){
  const key=k+':'+id, cur=WL.get(key);
  return ['up','down'].map(v=>`<button class="wlb ${v} ${cur===v?'on':''}" data-wl="${key}" data-v="${v}" aria-label="${v==='up'?'Liked':'Disliked'}" title="${v==='up'?'👍 Liked: worth coming back to':'👎 Disliked: not wanted, to clear out later'} (tap again to take it off; not a vote)">${wlSvg(v)}</button>`).join('');
}
function wlPaint(){ document.querySelectorAll('[data-wl]').forEach(b=>b.classList.toggle('on',WL.get(b.dataset.wl)===b.dataset.v)); }
fetch('/api/watch').then(r=>r.json()).then(j=>{ for(const x of j.items||[]) WL.set(x.k+':'+x.id,x.v||'up'); wlPaint(); }).catch(()=>{});
document.addEventListener('click',async e=>{
  const b=e.target.closest('[data-wl]'); if(!b) return; e.preventDefault(); e.stopPropagation();
  const key=b.dataset.wl, k=key.slice(0,1), id=key.slice(2), v=WL.get(key)===b.dataset.v?null:b.dataset.v;
  const say=m=>{ if(typeof toast==='function') toast(m); };
  try{ const r=await fetch('/api/watch',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({k,id,v})}); if(!r.ok) throw 0;
    v?WL.set(key,v):WL.delete(key); wlPaint();
    say(v==='up'?'👍 Liked':v==='down'?'👎 Disliked':'Taken off Liked / Disliked');
  }catch(_){ say('Could not save that'); }
},true);
