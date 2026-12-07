/* Page menu, the same on every page: one round button in the header opens Markers / Scenes / Performers /
   Feedback, so any page is one tap from any other (← Back still goes to the screen before).
   Put <span data-navmenu></span> where the button goes. */
(function(){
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
  const PAGES=[
    ['/','Markers',sv('<path d="M4 5h6v6H4zM14 5h6v6h-6zM4 15h6v4H4zM14 15h6v4h-6z"/>')],
    ['/scenes','Scenes',sv('<rect x="3" y="5" width="18" height="14" rx="2.5"/><path d="M3 9h18M3 15h18M8 5v4M16 5v4M8 15v4M16 15v4"/>')],
    ['/performers','Performers',sv('<circle cx="12" cy="8.5" r="3.8"/><path d="M4.5 20c.8-3.9 3.8-6 7.5-6s6.7 2.1 7.5 6"/>')],
    ['/feedback','Feedback',sv('<path d="M8 9h8"/><path d="M8 13h6"/><path d="M18 4a3 3 0 0 1 3 3v8a3 3 0 0 1 -3 3h-5l-5 3v-3h-2a3 3 0 0 1 -3 -3v-8a3 3 0 0 1 3 -3h12z"/>')],
  ];
  // second group: tools and their prep pages (smaller, under a divider)
  const TOOLS=[['/?view=tags','Tags for clustering'],['/find','Sprite search'],['/sprites','Sprite search prep'],['/text','Semantic search prep'],['/pairing','Missing tags'],['/help','Help']];
  // Gone (what was deleted in Stash) is listed only when it is turned on in Settings
  let goneOn=false; try{ goneOn=sessionStorage.getItem('mc.gone')==='1'; }catch(e){}
  const GONE=['/gone','Gone',sv('<path d="M4 7h16"/><path d="M10 11v6M14 11v6"/><path d="M5 7l1 12a2 2 0 0 0 2 2h8a2 2 0 0 0 2 -2l1 -12"/><path d="M9 7V4h6v3"/>')];
  // a newer release (found by the server's daily check): a dot on the menu button, an entry at the top of the menu,
  // and once per release a slim bar at the bottom (Later hides it for that release)
  let upd=null; try{ upd=JSON.parse(sessionStorage.getItem('mc.upd')||'null'); }catch(e){}
  const UPDURL='/?view=settings&box=updBox';
  const here=location.pathname.replace(/\.html$/,'').replace(/\/index$/,'/')||'/';
  function mount(){
    document.querySelectorAll('[data-navmenu]').forEach(el=>{
      if(el.dataset.done) return; el.dataset.done=1;
      el.classList.add('navm');
      const nu=upd&&upd.newer;
      el.innerHTML=`<button class="navbtn" aria-label="Go to${nu?' (an update is available)':''}" aria-haspopup="true" aria-expanded="false" title="Go to another page">${sv('<path d="M4 6h16M4 12h16M4 18h16"/>')}${nu?'<span class="navdot"></span>':''}</button>
        <div class="navpop" hidden>${nu?`<a href="${UPDURL}" class="navupd" data-updnow>${sv('<path d="M12 19V5"/><path d="M6 11l6-6 6 6"/>')}<span>Update to ${upd.latest}</span></a><div class="navdiv"></div>`:''}${(goneOn?[...PAGES,GONE]:PAGES).map(([u,n,i])=>`<a href="${u}" class="${u===here?'cur':''}">${i}<span>${n}</span></a>`).join('')}
          <div class="navdiv"></div>${TOOLS.map(([u,n])=>`<a href="${u}" class="tool ${u===here?'cur':''}"><span>${n}</span></a>`).join('')}</div>`;
      const b=el.querySelector('.navbtn'), pop=el.querySelector('.navpop');
      b.addEventListener('click',e=>{ e.stopPropagation(); pop.hidden=!pop.hidden; b.setAttribute('aria-expanded',String(!pop.hidden)); });
      pop.addEventListener('click',e=>{ const a=e.target.closest('a'); if(a&&a.classList.contains('cur')){ e.preventDefault(); pop.hidden=true; } });
    });
    document.dispatchEvent(new CustomEvent('mc:navmount'));   // the menu was (re)drawn: anything that adds entries adds them again
  }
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
  function unbar(){ if(!upd||!upd.newer) document.querySelectorAll('.updbar').forEach(x=>x.remove()); }
  window.mcNavUpdate=o=>{ if(!o) return; upd=o; try{ sessionStorage.setItem('mc.upd',JSON.stringify(o)); }catch(e){} remount(); unbar(); };
  fetch('/api/update/flag',{cache:'no-store'}).then(r=>r.ok?r.json():null).then(o=>{ if(!o) return;
    const was=JSON.stringify(upd); upd=o; try{ sessionStorage.setItem('mc.upd',JSON.stringify(o)); }catch(e){}
    if(JSON.stringify(o)!==was){ remount(); unbar(); bar(); } }).catch(()=>{});
  fetch('/api/gone/state').then(r=>r.ok?r.json():null).then(o=>{ if(!o) return; const on=!!o.on; try{ sessionStorage.setItem('mc.gone',on?'1':'0'); }catch(e){}
    if(on!==goneOn){ goneOn=on; document.querySelectorAll('[data-navmenu]').forEach(el=>{ el.dataset.done=''; }); mount(); } }).catch(()=>{});
})();
