/* Page menu, the same on every page: one round button in the header opens Markers / Scenes / Performers /
   Feedback, so any page is one tap from any other (← Back still goes to the screen before).
   Put <span data-navmenu></span> where the button goes. */
(function(){
  /* Opened from Stash's player (Marker Maker's MC button adds from=stash, and opens in the player's own tab): on Scene
     details and Sprite the links to a scene in Stash stay in this tab too, so tabs don't pile up, and ← Back goes to the
     player. Kept for this tab until another page of Marker Clusters is opened. queue: that scene's queue in Stash (the
     q… parts of its address), put back on the links to the same scene. */
  const FROM='mc.fromStash', QUEUE='mc.stashQueue', LP=new URLSearchParams(location.search), onScene=/^\/scenes?(\.html)?$/.test(location.pathname), landed=onScene&&LP.get('from')==='stash';
  try{
    if(landed){ sessionStorage.setItem(FROM,'1');
      const q=(LP.get('queue')||'').split('&').filter(x=>/^(q[a-z]*|continue)=[^#]*$/.test(x)).join('&');
      if(q) sessionStorage.setItem(QUEUE,JSON.stringify({id:LP.get('open')||LP.get('id'),q})); else sessionStorage.removeItem(QUEUE);
    }else if(!onScene){ sessionStorage.removeItem(FROM); sessionStorage.removeItem(QUEUE); }
  }catch(e){}
  const toStash=a=>a&&a.origin!==location.origin&&/^https?:$/.test(a.protocol)&&/^\/scenes\/\d+$/.test(a.pathname);
  function addQueue(a){ try{ const k=JSON.parse(sessionStorage.getItem(QUEUE)||'null');
    if(k&&a.pathname==='/scenes/'+k.id&&!/[?&]q[a-z]*=/.test(a.search)) a.search=(a.search?a.search+'&':'?')+k.q; }catch(e){} }
  if(onScene) document.addEventListener('pointerdown',e=>{ const a=e.target.closest&&e.target.closest('a'); if(toStash(a)) addQueue(a); },true);   // also for a long press or a middle click
  if(onScene) document.addEventListener('click',e=>{
    const a=e.target.closest&&e.target.closest('a'); if(toStash(a)) addQueue(a);
    if(!a||e.ctrlKey||e.metaKey||e.shiftKey) return;
    if(a.id==='back'&&landed&&history.length>1){ e.preventDefault(); e.stopPropagation(); history.back(); return; }
    let on=false; try{ on=sessionStorage.getItem(FROM)==='1'; }catch(er){}
    if(on&&toStash(a)) a.removeAttribute('target');
  },true);
  /* Toast, the same on every page: window.mcToast(msg, undo, kind). undo: a function → an Undo button (it stays longer);
     kind: done / held / bad (guessed from the words when left out). Pages keep their own toast() as a short name for it.
     The page needs <div class="toast" id="toast"></div> (made here when missing); a page with a bar at the bottom
     sets --toast-y on body (the gap above the bottom edge). */
  window.mcToast=(msg,undo,kind)=>{
    let t=document.getElementById('toast'); if(!t){ t=document.createElement('div'); t.id='toast'; t.className='toast'; document.body.appendChild(t); }
    msg=String(msg??''); t.textContent=msg; t.setAttribute('role','status');
    t.dataset.kind=kind||(/(could ?n.t|couldn|failed|refused|error|not saved|restart)/i.test(msg)?'bad':'done');
    if(undo){ const b=document.createElement('button'); b.textContent='Undo'; b.className='tundo';
      b.onclick=e=>{ e.stopPropagation(); t.classList.remove('on'); undo(); }; t.append(b); }
    t.classList.add('on'); clearTimeout(t._h);
    t._h=setTimeout(()=>t.classList.remove('on'),undo?5500:Math.min(6000,Math.max(2200,msg.length*45)));   // long messages stay longer
  };
  /* Covering progress with a bar, for waits the server can't measure (re-cluster, restart, update): the bar runs
     against how long the same kind of wait took last time on this device (kept per kind), slows down near the end
     and fills when done() is called. window.mcProgress(label, kind) → {label(t), done(), close()} */
  window.mcProgress=(text,kind)=>{
    const key='mc.dur.'+kind, guess={cluster:8000,restart:6000,update:25000}[kind]||8000;
    let exp=guess; try{ exp=+localStorage.getItem(key)||guess; }catch(e){}
    const el=document.createElement('div'); el.className='mcprog'; el.setAttribute('role','progressbar');
    el.innerHTML='<div><p></p><div class="bar"><i></i></div></div>'; document.body.appendChild(el);
    const p=el.querySelector('p'), bar=el.querySelector('i'), t0=Date.now(); p.textContent=text;
    const tick=()=>{ const x=(Date.now()-t0)/exp;   // straight to 90 % at the usual time, then creeping toward 99 %
      bar.style.width=(x<1?90*x:90+9*(1-Math.exp(-(x-1)*2)))+'%'; };
    tick(); const iv=setInterval(tick,250);
    return { label(t){ p.textContent=t; },
      done(){ clearInterval(iv); bar.style.width='100%'; try{ localStorage.setItem(key,String(Math.max(500,Date.now()-t0))); }catch(e){} setTimeout(()=>el.remove(),300); },
      close(){ clearInterval(iv); el.remove(); } };
  };
  const sv=p=>`<svg viewBox="0 0 24 24" width="1em" height="1em" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${p}</svg>`;
  const I=n=>sv((typeof MC_ICONS==="object"?MC_ICONS:{})[n]||'');   // icons.js: the same drawings as on the pages
  const PAGES=[['/','Markers',I('marker')],['/scenes','Scenes',I('scenes')],['/performers','Performers',I('user')],['/feedback','Feedback',I('feedback')]];
  // second group: tools and their prep pages (smaller, under a divider)
  const TOOLS=[['/?view=tags','Tags for clustering'],['/find','Sprite search'],['/sprites','Sprite search prep'],['/text','Semantic search prep'],['/pairing','Missing tags'],['/help','Help']];
  // Gone (what was deleted in Stash) is listed only when it is turned on in Settings
  let goneOn=false; try{ goneOn=sessionStorage.getItem('mc.gone')==='1'; }catch(e){}
  const GONE=['/gone','Gone',I('gone')];
  // a newer release (found by the server's daily check): a dot on the menu button, an entry at the top of the menu,
  // and once per release a slim bar at the bottom (Later hides it for that release)
  let upd=null; try{ upd=JSON.parse(sessionStorage.getItem('mc.upd')||'null'); }catch(e){}
  // Settings: the last page entry, after Gone (a view of the Markers page)
  const SETTINGS=['/?view=settings','Settings',I('settings')];
  const UPDURL='/?view=settings&box=updBox';
  const here=location.pathname.replace(/\.html$/,'').replace(/\/index$/,'/')||'/';
  function mount(){
    document.querySelectorAll('[data-navmenu]').forEach(el=>{
      if(el.dataset.done) return; el.dataset.done=1;
      el.classList.add('navm');
      const nu=upd&&upd.newer;
      el.innerHTML=`<button class="navbtn" aria-label="Go to${nu?' (an update is available)':''}" aria-haspopup="true" aria-expanded="false" title="Go to another page">${I('menu')}${nu?'<span class="navdot"></span>':''}</button>
        <div class="navpop" hidden>${nu?`<a href="${UPDURL}" class="navupd" data-updnow>${I('arrow-up')}<span>Update to ${upd.latest}</span></a><div class="navdiv"></div>`:''}${[...PAGES,...(goneOn?[GONE]:[]),SETTINGS].map(([u,n,i])=>`<a href="${u}" class="${u===here?'cur':''}">${i}<span>${n}</span></a>`).join('')}
          <div class="navdiv"></div>${TOOLS.map(([u,n])=>`<a href="${u}" class="tool ${u===here?'cur':''}"><span>${n}</span></a>`).join('')}</div>`;
      const b=el.querySelector('.navbtn'), pop=el.querySelector('.navpop');
      b.addEventListener('click',e=>{ e.stopPropagation(); pop.hidden=!pop.hidden; b.setAttribute('aria-expanded',String(!pop.hidden));
        if(!pop.hidden) pop.style.maxHeight=Math.max(120,innerHeight-pop.getBoundingClientRect().top-8)+'px'; });   // a low screen (phone on its side): the menu scrolls
      pop.addEventListener('click',e=>{ const a=e.target.closest('a'); if(a&&a.classList.contains('cur')){ e.preventDefault(); pop.hidden=true; } });
    });
    fsel(); document.dispatchEvent(new CustomEvent('mc:navmount'));   // the menu was (re)drawn: anything that adds entries adds them again
  }
  /* Filter boxes (one look on every page, see dev/design/PATTERNS.md): <select data-fsel="icon"> becomes a small icon
     button with the select lying over it (a tap opens the full list). A choice other than the first / "all" lights it
     with a funnel; data-fsel-sort keeps a sort unlit. The chosen ones, and the sort, are listed with their icons in
     the page's [data-fnote] (only the boxes on show: a hidden tab's don't count). Values set by code are picked up too. */
  const FI=n=>((typeof MC_ICONS==="object"?MC_ICONS:{})[n]?sv(MC_ICONS[n]):'');
  const fOn=el=>!!el.value&&el.value!=='all'&&!el.disabled;
  let fK=0;   // keys that tie a chip to its box (data-fk)
  function fsel(){
    document.querySelectorAll('.ic-slot:empty').forEach(x=>x.innerHTML=FI(x.dataset.ic));
    document.querySelectorAll('select[data-fsel]').forEach(el=>{
      let b=el.parentElement;
      if(!b.classList.contains('fsel')){ b=document.createElement('span'); b.className='fsel'; el.before(b); b.append(el);
        b.insertAdjacentHTML('afterbegin',FI(el.dataset.fsel)+(el.hasAttribute('data-fsel-sort')?'':'<span class="pf">'+FI('filter')+'</span>')); }
      b.classList.toggle('on',!el.hasAttribute('data-fsel-sort')&&fOn(el)); b.title=el.selectedOptions[0]?.text||''; });
    /* [data-fnote] = the sort as text and the filters as chips; data-fnote="text" = all as text (a summary line far
       from the boxes, e.g. Markers' sticky header); data-fnote="chips" = the filters of its own tab as chips only,
       placed under that tab's boxes (empty = nothing shown) */
    document.querySelectorAll('[data-fnote]').forEach(n=>{
      const esc=t=>t.replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
      const mode=n.dataset.fnote, view=mode==='chips'?n.closest('.view'):null;
      const parts=[...(view||document).querySelectorAll('select[data-fsel]')].filter(el=>!el.closest('.view:not(.on)')&&!el.disabled&&(mode==='chips'?!el.hasAttribute('data-fsel-sort')&&fOn(el):el.hasAttribute('data-fsel-sort')||fOn(el)))
        .map(el=>{ const t=esc(el.selectedOptions[0]?.text||'');
          if(el.hasAttribute('data-fsel-sort')||mode==='text') return `<span class="fn">${FI(el.dataset.fsel)} ${t}</span>`;   // a sort is never "on": text only
          el.dataset.fk||=String(++fK);   // the chip finds its box by this key
          const what=esc(el.getAttribute('aria-label')||'Filter');
          return `<button type="button" class="fchip" data-fclear="${el.dataset.fk}" aria-label="Remove filter: ${what} ${t}" title="Remove">${FI(el.dataset.fsel)} ${t} <span aria-hidden="true">×</span></button>`; });
      const h=!parts.length?'':mode==='chips'?parts.join(''):' · '+parts.join(mode==='text'?' · ':' ');
      if(n._fh!==h){ n._fh=h; n.innerHTML=h; } });   // compare with what was written (innerHTML reads attributes back differently)
  }
  /* The chosen filters as chips: × puts that one box back to its first / All choice, as if picked in its list.
     (Removable chips after Mantine's Pill and affectUI's Filter Menu, both MIT; written here, no code taken.) */
  const fOff=el=>[...el.options].find(o=>o.value===''||o.value==='all')||el.options[0];
  document.addEventListener('click',e=>{
    const c=e.target.closest?.('[data-fclear]'); if(!c) return;
    e.preventDefault(); e.stopImmediatePropagation();   // the pages' own click handlers never see it
    document.querySelectorAll('.navpop').forEach(p=>p.hidden=true);
    const el=document.querySelector(`select[data-fk="${c.dataset.fclear}"]`), off=el&&fOff(el);
    const n=c.closest('[data-fnote]'), chips=n?[...n.querySelectorAll('[data-fclear]')]:[], i=chips.indexOf(c);
    if(!el||!off||el.disabled) return;
    if(el.value!==off.value){ el.value=off.value; el.dispatchEvent(new Event('change',{bubbles:true})); }   // the page reacts as to a pick
    fsel();
    if(n&&e.detail===0&&!c.isConnected){   // keyboard (Enter / Space): go on to the next chip, or back to the box
      const rest=[...n.querySelectorAll('[data-fclear]')]; (rest[Math.min(i,rest.length-1)]||el).focus(); }
  });
  window.mcFsel=fsel;
  document.addEventListener('change',e=>{ if(e.target.matches?.('select[data-fsel]')) fsel(); });
  let fLast='';   // code that sets a value (links, saved filters) fires no event: a light check twice a second
  setInterval(()=>{ const k=[...document.querySelectorAll('select[data-fsel]')].map(el=>el.value+(el.disabled?'-':'')+(el.closest('.view:not(.on)')?'':'v')+el.options.length).join('|'); if(k!==fLast){ fLast=k; fsel(); } },500);
  document.addEventListener('click',e=>{ if(!e.target.closest('.navm')) document.querySelectorAll('.navpop').forEach(p=>{ p.hidden=true; p.previousElementSibling?.setAttribute('aria-expanded','false'); }); });
  function bar(){
    if(!upd||!upd.newer||document.querySelector('.updbar')||/^\/(setup|login)/.test(location.pathname)) return;
    let later=''; try{ later=localStorage.getItem('mc.updLater')||''; }catch(e){}
    if(later===upd.latest) return;
    const d=document.createElement('div'); d.className='updbar'; d.setAttribute('role','status');
    d.innerHTML=`<span>Marker Clusters <b>${upd.latest}</b> is available</span><a class="go" href="${UPDURL}" data-updnow>Update</a><button type="button">Later</button>`;
    const hide=()=>{ try{ localStorage.setItem('mc.updLater',upd.latest); }catch(e){} d.remove(); };
    d.querySelector('button').onclick=hide;
    document.body.appendChild(d);
  }
  function remount(){ document.querySelectorAll('[data-navmenu]').forEach(el=>{ el.dataset.done=''; }); mount(); }
  if(document.readyState==='loading') document.addEventListener('DOMContentLoaded',()=>{ mount(); bar(); }); else { mount(); bar(); }
  // the Updates box in Settings tells the menu right away what its own check found
  // Update from anywhere: the menu entry, the note and Settings → Updates all run this. Downloads and installs on
  // the server, restarts it and reloads the page; a covering panel shows how far it got.
  let prog=null;
  function panel(t){ if(!prog) prog=window.mcProgress(t,'update'); else prog.label(t); return prog; }
  window.mcUpdateNow=async latest=>{
    if(!confirm(`Update Marker Clusters to ${latest||'the newest release'}? The server restarts when it is done.`)) return;
    let r, j; try{ r=await fetch('/api/update/apply',{method:'POST'}); j=await r.json(); }catch(e){ alert('Could not start the update: '+e.message); return; }
    if(!r.ok){ alert(j.error||'Could not start the update'); return; }
    document.querySelectorAll('.updbar').forEach(x=>x.remove()); panel('Updating');
    const done=msg=>{ try{ sessionStorage.removeItem('mc.upd'); }catch(e){} alert(msg); location.reload(); };
    (async function poll(){
      let st; try{ st=await (await fetch('/api/update/state',{cache:'no-store'})).json(); }catch(e){ return setTimeout(poll,1000); }
      if(st.phase==='Failed'){ prog&&prog.close(); prog=null; alert('Update failed: '+st.error); return; }
      if(st.phase!=='Done'){ panel(st.phase.split(' ')[0]); return setTimeout(poll,800); }
      const d=st.done||{}; let msg=`Updated to ${d.to}.`;
      if(d.packages==='failed') msg+=' New Python packages could not be installed: run setup again.';
      if(d.plugin_changed) msg+=' The Stash plugin changed too: update it in Stash (Settings → Plugins).';
      if(d.manual_restart||!st.restartable){ prog&&prog.close(); prog=null;
        alert(msg+' Close the server window and start serve again to use the new version.'); return; }
      prog.done(); prog=window.mcProgress('Restarting','restart');
      await fetch('/api/restart',{method:'POST'}).catch(()=>{});
      setTimeout(async function wait(){ try{ const x=await fetch('/api/state',{cache:'no-store'}); if(x.ok){ prog.done(); return done(msg); } }catch(e){} setTimeout(wait,1000); },2500);
    })();
  };
  document.addEventListener('click',e=>{ const a=e.target.closest('[data-updnow]'); if(!a) return; e.preventDefault();
    document.querySelectorAll('.navpop').forEach(p=>{ p.hidden=true; }); window.mcUpdateNow(upd&&upd.latest); });
  /* Text shortened with … : the full text in a small box. A mouse gets the browser's own tooltip. On a touch screen
     plain text opens with a tap; inside something that does its own thing on a tap (a button, a battle card) with a
     long press, which is then not a tap. data-tip="…" gives the text and opens even when nothing is cut. */
  let tip=null, tipFor=null, wasFor=null, tapOn=null, lp=0, at=null, eat=false;
  const cut=el=>{ for(let n=0;el&&el!==document.body&&n<5;el=el.parentElement,n++){
      if(el.dataset.tip) return el;
      const c=getComputedStyle(el);
      if(c.textOverflow==='ellipsis'&&el.scrollWidth>el.clientWidth+1&&!/^(INPUT|SELECT)$/.test(el.tagName)) return el;
      if(+c.webkitLineClamp>0&&el.scrollHeight>el.clientHeight+1) return el; } return null; };
  const acts=el=>el.closest('a,button,select,input,textarea,label,summary')||getComputedStyle(el).cursor==='pointer';
  const full=el=>(el.dataset.tip||el.innerText||'').trim();
  function hideTip(){ if(tip) tip.remove(); tip=tipFor=null; }
  function showTip(el){ hideTip(); const t=full(el); if(!t) return;
    tip=document.createElement('div'); tip.className='mctip'; tip.setAttribute('role','tooltip'); tip.textContent=t; document.body.appendChild(tip); tipFor=el;
    const r=el.getBoundingClientRect(), w=tip.offsetWidth, h=tip.offsetHeight;
    tip.style.left=Math.max(12,Math.min(r.left,innerWidth-w-12))+'px';
    tip.style.top=(r.bottom+6+h<innerHeight?r.bottom+6:Math.max(8,r.top-h-6))+'px'; }
  document.addEventListener('pointerdown',e=>{ eat=false; clearTimeout(lp); at=tapOn=null; if(tip&&tip.contains(e.target)) return;
    wasFor=tipFor; hideTip();
    if(e.pointerType==='mouse'||!(e.target instanceof Element)||e.target.closest('a')) return;
    const el=cut(e.target); if(!el) return;
    at=[e.clientX,e.clientY]; if(!acts(e.target)){ tapOn=el; return; }
    lp=setTimeout(()=>{ if(el.isConnected){ showTip(el); eat=!!tip; } },500); },true);
  document.addEventListener('pointermove',e=>{ if(at&&Math.hypot(e.clientX-at[0],e.clientY-at[1])>10){ clearTimeout(lp); tapOn=null; } },true);
  document.addEventListener('pointercancel',()=>{ clearTimeout(lp); tapOn=null; },true);   // it became a scroll
  document.addEventListener('pointerup',()=>{ clearTimeout(lp); const el=tapOn; tapOn=null;   // not click: iOS does not pass a tap on plain text up to the document
    if(el&&el.isConnected&&el!==wasFor) showTip(el); },true);
  document.addEventListener('contextmenu',e=>{ if(eat) e.preventDefault(); });
  window.addEventListener('click',e=>{ if(eat){ eat=false; e.preventDefault(); e.stopImmediatePropagation(); } },true);
  document.addEventListener('scroll',e=>{ if(e.target!==tip) hideTip(); },true); addEventListener('resize',hideTip);
  document.addEventListener('mouseover',e=>{ if(!(e.target instanceof Element)||!matchMedia('(hover:hover)').matches) return;
    const el=cut(e.target); if(el&&(!el.title||el.dataset.autotip)&&!el.closest('[title]:not([data-autotip])')){ el.title=full(el); el.dataset.autotip=1; } });
  function unbar(){ if(!upd||!upd.newer) document.querySelectorAll('.updbar').forEach(x=>x.remove()); }
  window.mcNavUpdate=o=>{ if(!o) return; upd=o; try{ sessionStorage.setItem('mc.upd',JSON.stringify(o)); }catch(e){} remount(); unbar(); };
  fetch('/api/update/flag',{cache:'no-store'}).then(r=>r.ok?r.json():null).then(o=>{ if(!o) return;
    const was=JSON.stringify(upd); upd=o; try{ sessionStorage.setItem('mc.upd',JSON.stringify(o)); }catch(e){}
    if(JSON.stringify(o)!==was){ remount(); unbar(); bar(); } }).catch(()=>{});
  fetch('/api/gone/state').then(r=>r.ok?r.json():null).then(o=>{ if(!o) return; const on=!!o.on; try{ sessionStorage.setItem('mc.gone',on?'1':'0'); }catch(e){}
    if(on!==goneOn){ goneOn=on; document.querySelectorAll('[data-navmenu]').forEach(el=>{ el.dataset.done=''; }); mount(); } }).catch(()=>{});
})();
