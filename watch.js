/* Feedback buttons, shared by every page that shows a marker, a scene or a performer.
   👍 up = Liked (worth coming back to); 👎 down = Disliked (not wanted, to clear out later); one of the two per item,
   tapping the lit one takes it off. 💬 opens the comment sheet: the item's comments, newest last, and a box to add one.
   A comment alone puts the item on Feedback too, with no thumb (neutral). None of these is ever a vote.
   wlButtons(k, id, {comment: true}) -> 👍 👎 (💬) HTML; wlComment(k, id) -> just 💬. k = "m" (marker), "s" (scene) or "p" (performer).
   An ancestor with data-wltitle names the item in the sheet. Pages may define toast(msg). Listed on /feedback. */
const WL=new Map();   // "m:123" -> {v: "up" | "down" | null, n: comment count}
const WL_ICONS={up:'<path d="M7 11v8a1 1 0 0 1 -1 1h-2a1 1 0 0 1 -1 -1v-7a1 1 0 0 1 1 -1h3a4 4 0 0 0 4 -4v-1a2 2 0 0 1 4 0v5h3a2 2 0 0 1 2 2l-1 5a2 3 0 0 1 -2 2h-7a3 3 0 0 1 -3 -3" />',
  down:'<path d="M7 13v-8a1 1 0 0 0 -1 -1h-2a1 1 0 0 0 -1 1v7a1 1 0 0 0 1 1h3a4 4 0 0 1 4 4v1a2 2 0 0 0 4 0v-5h3a2 2 0 0 0 2 -2l-1 -5a2 3 0 0 0 -2 -2h-7a3 3 0 0 0 -3 3" />',
  cm:'<path d="M8 9h8" /><path d="M8 13h6" /><path d="M18 4a3 3 0 0 1 3 3v8a3 3 0 0 1 -3 3h-5l-5 3v-3h-2a3 3 0 0 1 -3 -3v-8a3 3 0 0 1 3 -3h12z" />'};
const wlSvg=v=>`<svg viewBox="0 0 24 24" width="1em" height="1em" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${WL_ICONS[v]}</svg>`;
const wlEsc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function wlComment(k,id){
  const key=k+':'+id, n=WL.get(key)?.n||0;
  return `<button class="wlb cm ${n?'has':''}" data-wlc="${key}" aria-label="Comments" title="Comments (not a vote)">${wlSvg('cm')}<span class="wln">${n||''}</span></button>`;
}
function wlButtons(k,id,o={}){
  const key=k+':'+id, cur=WL.get(key)?.v;
  return ['up','down'].map(v=>`<button class="wlb ${v} ${cur===v?'on':''}" data-wl="${key}" data-v="${v}" aria-label="${v==='up'?'Liked':'Disliked'}" title="${v==='up'?'👍 Liked: worth coming back to':'👎 Disliked: not wanted, to clear out later'} (tap again to take it off; not a vote)">${wlSvg(v)}</button>`).join('')
    +(o.comment===false?'':wlComment(k,id));
}
function wlPaint(){
  document.querySelectorAll('[data-wl]').forEach(b=>b.classList.toggle('on',WL.get(b.dataset.wl)?.v===b.dataset.v));
  document.querySelectorAll('[data-wlc]').forEach(b=>{ const n=WL.get(b.dataset.wlc)?.n||0; b.classList.toggle('has',!!n); const s=b.querySelector('.wln'); if(s) s.textContent=n||''; });
}
fetch('/api/watch?brief=1').then(r=>r.json()).then(j=>{ for(const x of j.items||[]) WL.set(x.k+':'+x.id,{v:x.v,n:x.n}); wlPaint(); }).catch(()=>{});
const wlSay=m=>{ if(typeof toast==='function') toast(m); };
document.addEventListener('click',async e=>{
  const b=e.target.closest('[data-wl],[data-wlc]'); if(!b) return; e.preventDefault(); e.stopPropagation();
  if(b.dataset.wlc){ wlOpen(b.dataset.wlc, b.closest('[data-wltitle]')?.dataset.wltitle||''); return; }
  const key=b.dataset.wl, k=key.slice(0,1), id=key.slice(2), cur=WL.get(key)||{v:null,n:0}, v=cur.v===b.dataset.v?null:b.dataset.v;
  try{ const r=await fetch('/api/watch',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({k,id,v})}); if(!r.ok) throw 0;
    WL.set(key,{...cur,v}); wlPaint();
    if(typeof onFeedbackChange==='function') onFeedbackChange(k,id,null);
    wlSay(v==='up'?'👍 Liked':v==='down'?'👎 Disliked':'Thumb taken off');
  }catch(_){ wlSay('Could not save that'); }
},true);

/* ── the comment sheet (built once, on first use) ── */
function wlWhen(t,now){
  const d=Math.max(0,(now||Date.now()/1000)-t);
  if(d<60) return 'just now'; if(d<3600) return `${Math.floor(d/60)} min ago`; if(d<86400) return `${Math.floor(d/3600)} h ago`;
  if(d<7*86400) return `${Math.floor(d/86400)} d ago`;
  return new Date(t*1000).toLocaleDateString(undefined,{year:'numeric',month:'short',day:'numeric'});
}
let wlCur=null;
function wlSheet(){
  let s=document.getElementById('wlSheet'); if(s) return s;
  document.body.insertAdjacentHTML('beforeend',`<div class="wls-bg" id="wlBg" hidden></div>
    <div class="wls" id="wlSheet" role="dialog" aria-modal="true" aria-labelledby="wlTitle" hidden>
      <div class="wls-top"><div class="wls-t" id="wlTitle"></div><button class="wls-x" id="wlClose" aria-label="Close">×</button></div>
      <div class="wls-state" id="wlState"></div>
      <div class="wls-list" id="wlList"></div>
      <form class="wls-add" id="wlForm"><textarea id="wlText" rows="1" maxlength="1000" placeholder="Add a comment"></textarea><button class="wls-send" id="wlSend" type="submit" disabled>Post</button></form>
    </div>`);
  s=document.getElementById('wlSheet');
  const close=()=>{ s.hidden=true; document.getElementById('wlBg').hidden=true; wlCur=null; };
  document.getElementById('wlClose').onclick=close; document.getElementById('wlBg').onclick=close;
  addEventListener('keydown',e=>{ if(e.key==='Escape'&&!s.hidden) close(); });
  const ta=document.getElementById('wlText'), send=document.getElementById('wlSend');
  ta.addEventListener('input',()=>{ send.disabled=!ta.value.trim(); ta.style.height='auto'; ta.style.height=Math.min(ta.scrollHeight,140)+'px'; });
  ta.addEventListener('keydown',e=>{ if(e.key==='Enter'&&(e.metaKey||e.ctrlKey)){ e.preventDefault(); document.getElementById('wlForm').requestSubmit(); } });
  s.addEventListener('keydown',e=>e.stopPropagation());   // typing here must not reach the page (battle keys)
  document.getElementById('wlForm').onsubmit=async e=>{ e.preventDefault(); const text=ta.value.trim(); if(!text||!wlCur) return;
    send.disabled=true;
    try{ const j=await (await fetch('/api/watch/comment',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({k:wlCur.k,id:wlCur.id,text})})).json();
      if(!j.ok) throw new Error(j.error||''); ta.value=''; ta.style.height='';
      WL.set(wlCur.key,{v:j.item.v,n:j.item.comments.length}); wlPaint(); wlFill(j.item,Date.now()/1000);
      if(typeof onFeedbackChange==='function') onFeedbackChange(wlCur.k,wlCur.id,j.item);
    }catch(err){ wlSay('Could not post the comment'); send.disabled=false; } };
  document.getElementById('wlList').addEventListener('click',async e=>{ const d=e.target.closest('[data-drop]'); if(!d||!wlCur) return;
    try{ const j=await (await fetch('/api/watch/comment',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({k:wlCur.k,id:wlCur.id,drop:+d.dataset.drop})})).json();
      const it=j.item||{v:null,comments:[]}; WL.set(wlCur.key,{v:it.v,n:it.comments.length}); wlPaint(); wlFill(it,Date.now()/1000);
      if(typeof onFeedbackChange==='function') onFeedbackChange(wlCur.k,wlCur.id,j.item); wlSay('Comment removed');
    }catch(_){ wlSay('Could not remove the comment'); } });
  return s;
}
function wlFill(it,now){
  const st=document.getElementById('wlState');
  st.innerHTML=it&&it.v?`<span class="wls-th ${it.v}">${wlSvg(it.v)}</span>${it.v==='up'?'Liked':'Disliked'} ${wlEsc(wlWhen(it.vt||it.added,now))}`
    :`<span class="wls-th">${wlSvg('cm')}</span>No thumb, comments only`;
  const cs=(it&&it.comments)||[];
  document.getElementById('wlList').innerHTML=cs.length?cs.map(c=>`<div class="wls-c"><div class="wls-ct">${wlEsc(c.text)}</div>
      <div class="wls-cm">${wlEsc(wlWhen(c.t,now))}<button class="wls-del" data-drop="${c.t}" aria-label="Remove this comment">Remove</button></div></div>`).join('')
    :'<div class="wls-empty">No comments yet. Note why it is worth coming back to, or why not.</div>';
  const l=document.getElementById('wlList'); l.scrollTop=l.scrollHeight;
}
async function wlOpen(key,title){
  const s=wlSheet(), k=key.slice(0,1), id=key.slice(2); wlCur={key,k,id};
  document.getElementById('wlTitle').textContent=title||(k==='m'?'Marker':'Scene')+' '+id;
  document.getElementById('wlList').innerHTML=''; document.getElementById('wlState').textContent='';
  s.hidden=false; document.getElementById('wlBg').hidden=false;
  try{ const j=await (await fetch(`/api/watch?k=${k}&id=${encodeURIComponent(id)}`)).json(); wlFill(j.item,j.now); }catch(_){ wlFill(null); }
  document.getElementById('wlText').focus({preventScroll:true});
}
