/* Page menu, the same on every page: one round button in the header opens Markers / Scenes / Performers /
   Feedback, so any page is one tap from any other (← Back still goes to the screen before).
   Put <span data-navmenu></span> where the button goes. */
(function(){
  const sv=p=>`<svg viewBox="0 0 24 24" width="1em" height="1em" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${p}</svg>`;
  const PAGES=[
    ['/','Markers',sv('<path d="M4 5h6v6H4zM14 5h6v6h-6zM4 15h6v4H4zM14 15h6v4h-6z"/>')],
    ['/scenes','Scenes',sv('<rect x="3" y="5" width="18" height="14" rx="2.5"/><path d="M3 9h18M3 15h18M8 5v4M16 5v4M8 15v4M16 15v4"/>')],
    ['/performers','Performers',sv('<circle cx="12" cy="8.5" r="3.8"/><path d="M4.5 20c.8-3.9 3.8-6 7.5-6s6.7 2.1 7.5 6"/>')],
    ['/feedback','Feedback',sv('<path d="M8 9h8"/><path d="M8 13h6"/><path d="M18 4a3 3 0 0 1 3 3v8a3 3 0 0 1 -3 3h-5l-5 3v-3h-2a3 3 0 0 1 -3 -3v-8a3 3 0 0 1 3 -3h12z"/>')],
  ];
  // second group: tools and their prep pages (smaller, under a divider)
  const TOOLS=[['/find','Sprite search'],['/sprites','Sprite search prep'],['/text','Semantic search prep'],['/pairing','Missing tags'],['/help','Help']];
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
        <div class="navpop" hidden>${nu?`<a href="${UPDURL}" class="navupd">${sv('<path d="M12 19V5"/><path d="M6 11l6-6 6 6"/>')}<span>Update to ${upd.latest}</span></a><div class="navdiv"></div>`:''}${(goneOn?[...PAGES,GONE]:PAGES).map(([u,n,i])=>`<a href="${u}" class="${u===here?'cur':''}">${i}<span>${n}</span></a>`).join('')}
          <div class="navdiv"></div>${TOOLS.map(([u,n])=>`<a href="${u}" class="tool ${u===here?'cur':''}"><span>${n}</span></a>`).join('')}</div>`;
      const b=el.querySelector('.navbtn'), pop=el.querySelector('.navpop');
      b.addEventListener('click',e=>{ e.stopPropagation(); pop.hidden=!pop.hidden; b.setAttribute('aria-expanded',String(!pop.hidden)); });
      pop.addEventListener('click',e=>{ const a=e.target.closest('a'); if(a&&a.classList.contains('cur')){ e.preventDefault(); pop.hidden=true; } });
    });
  }
  document.addEventListener('click',e=>{ if(!e.target.closest('.navm')) document.querySelectorAll('.navpop').forEach(p=>{ p.hidden=true; p.previousElementSibling?.setAttribute('aria-expanded','false'); }); });
  function bar(){
    if(!upd||!upd.newer||document.querySelector('.updbar')||/^\/(setup|login)/.test(location.pathname)) return;
    let later=''; try{ later=localStorage.getItem('mc.updLater')||''; }catch(e){}
    if(later===upd.latest) return;
    const d=document.createElement('div'); d.className='updbar'; d.setAttribute('role','status');
    d.innerHTML=`<span>Marker Clusters <b>${upd.latest}</b> is available</span><a class="go" href="${UPDURL}">Update</a><button type="button">Later</button>`;
    const hide=()=>{ try{ localStorage.setItem('mc.updLater',upd.latest); }catch(e){} d.remove(); };
    d.querySelector('button').onclick=hide; d.querySelector('a').onclick=hide;
    document.body.appendChild(d);
  }
  function remount(){ document.querySelectorAll('[data-navmenu]').forEach(el=>{ el.dataset.done=''; }); mount(); }
  if(document.readyState==='loading') document.addEventListener('DOMContentLoaded',()=>{ mount(); bar(); }); else { mount(); bar(); }
  // the Updates box in Settings tells the menu right away what its own check found
  function unbar(){ if(!upd||!upd.newer) document.querySelectorAll('.updbar').forEach(x=>x.remove()); }
  window.mcNavUpdate=o=>{ if(!o) return; upd=o; try{ sessionStorage.setItem('mc.upd',JSON.stringify(o)); }catch(e){} remount(); unbar(); };
  fetch('/api/update/flag',{cache:'no-store'}).then(r=>r.ok?r.json():null).then(o=>{ if(!o) return;
    const was=JSON.stringify(upd); upd=o; try{ sessionStorage.setItem('mc.upd',JSON.stringify(o)); }catch(e){}
    if(JSON.stringify(o)!==was){ remount(); unbar(); bar(); } }).catch(()=>{});
  fetch('/api/gone/state').then(r=>r.ok?r.json():null).then(o=>{ if(!o) return; const on=!!o.on; try{ sessionStorage.setItem('mc.gone',on?'1':'0'); }catch(e){}
    if(on!==goneOn){ goneOn=on; document.querySelectorAll('[data-navmenu]').forEach(el=>{ el.dataset.done=''; }); mount(); } }).catch(()=>{});
})();
