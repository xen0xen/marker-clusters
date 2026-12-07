/* 🔍 by performer names (marker, scene and performer details): look things up on the sites set in Settings →
   Web search, e.g. to read about works not in the library. The menu asks what to look up (performer, title,
   studio code, studio: whichever the details have), then which performer if there are several, then the site.
   Steps with one choice are skipped: one performer, nothing else and one site opens the site at once.
   Each site is an address with {name} where the words go; the server puts them in, in the encoding chosen for
   that site (UTF-8, EUC-JP …), and sends the window on to the site (/api/plinks/go).
   mcPSearch.btn({performer:[names], title, code, studio}) (or just an array of performer names) makes a button;
   it shows only once at least one site is set. */
(function(){
  let links=null;
  const KINDS=[['performer','Performer'],['title','Title'],['code','Studio code'],['studio','Studio']];
  const esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const sv=p=>`<svg viewBox="0 0 24 24" width="1em" height="1em" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${p}</svg>`;
  const icon=sv('<path d="M10 10m-7 0a7 7 0 1 0 14 0a7 7 0 1 0 -14 0"/><path d="M21 21l-6 -6"/>');
  const chev=sv('<path d="M9 6l6 6l-6 6"/>'), back=sv('<path d="M15 6l-6 6l6 6"/>');
  function load(){ return fetch('/api/plinks',{cache:'no-store'}).then(r=>r.ok?r.json():{links:[]}).then(j=>{ links=j.links||[];
    document.documentElement.classList.toggle('has-plinks',links.length>0); return links; }).catch(()=>{ links=[]; return links; }); }
  function go(i,words){
    const w=window.open(`/api/plinks/go?i=${i}&name=${encodeURIComponent(words)}`,'_blank','popup=yes,width=1100,height=820');   // a window of its own on a computer, a new tab on a phone
    if(w) try{ w.opener=null; }catch(e){}
  }
  function close(){ document.querySelectorAll('.pspop').forEach(p=>p.remove()); }
  function spec(btn){ try{ const o=JSON.parse(btn.dataset.psearch||'{}'); return Array.isArray(o)?{performer:o}:o; }catch(e){ return {}; } }
  function kinds(sp){ return KINDS.filter(([k])=>k==='performer'?(sp.performer||[]).filter(Boolean).length:String(sp[k]||'').trim()); }
  function place(p,btn){
    const r=btn.getBoundingClientRect(), w=Math.min(270,window.innerWidth-16);
    p.style.width=w+'px'; p.style.left=Math.max(8,Math.min(r.left,window.innerWidth-w-8))+'px';
    const below=r.bottom+6, h=p.offsetHeight; p.style.top=(below+h<window.innerHeight-8?below:Math.max(8,r.top-h-6))+'px';
  }
  // step 1: what to look up (skipped when there is one thing); step 2: the performer (when several) and the site
  function menu(btn,sp,kind,many){
    close();
    const p=document.createElement('div'); p.className='pspop'; p.setAttribute('role','menu');
    if(!kind){
      p.innerHTML=kinds(sp).map(([k,l])=>`<button type="button" data-psk="${k}"><span class="pskl">${l}</span><span class="pskv">${esc(k==='performer'?(sp.performer.length>1?sp.performer.length+' people':sp.performer[0]):sp[k])}</span>${chev}</button>`).join('');
    } else {
      const words=kind==='performer'?sp.performer.filter(Boolean):[String(sp[kind])];
      p.innerHTML=(many?`<button type="button" class="psback" data-psback>${back}<span>${esc(KINDS.find(x=>x[0]===kind)[1])}</span></button>`:'')
        +(words.length>1?`<select aria-label="Performer">${words.map(n=>`<option>${esc(n)}</option>`).join('')}</select>`:`<div class="psname">${esc(words[0])}</div>`)
        +links.map((l,i)=>`<button type="button" data-psl="${i}">${icon}<span>${esc(l.name)}</span></button>`).join('');
      p.dataset.words=JSON.stringify(words);
    }
    document.body.appendChild(p); place(p,btn);
    p.addEventListener('click',e=>{
      const k=e.target.closest('[data-psk]'); if(k){ pick(btn,sp,k.dataset.psk,true); return; }
      if(e.target.closest('[data-psback]')){ menu(btn,sp,null,true); return; }
      const b=e.target.closest('[data-psl]'); if(!b) return;
      const sel=p.querySelector('select'); go(+b.dataset.psl, sel?sel.value:JSON.parse(p.dataset.words)[0]); close(); });
  }
  function pick(btn,sp,kind,many){
    const words=kind==='performer'?sp.performer.filter(Boolean):[String(sp[kind])];
    if(words.length===1&&links.length===1){ close(); go(0,words[0]); return; }
    menu(btn,sp,kind,many);
  }
  async function open(btn){
    if(!links) await load();
    const sp=spec(btn), ks=kinds(sp);
    if(!ks.length||!links.length) return;
    if(ks.length===1) pick(btn,sp,ks[0][0],false); else menu(btn,sp,null,true);
  }
  document.addEventListener('click',e=>{
    const b=e.target.closest('[data-psearch]');
    if(b){ e.preventDefault(); e.stopPropagation(); open(b); return; }
    if(!e.target.closest('.pspop')) close();
  },true);
  window.addEventListener('scroll',close,{passive:true,capture:true});
  window.mcPSearch={
    btn:what=>{ const sp=Array.isArray(what)?{performer:what}:(what||{}); if(!kinds(sp).length) return '';
      return `<button type="button" class="psbtn" data-psearch="${esc(JSON.stringify(sp))}" aria-label="Look up on the web" title="Look up on the web (Settings → Web search)">${icon}</button>`; },
    reload:load,
  };
  load();
})();
