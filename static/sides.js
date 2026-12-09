/* CALL vs PUT card: shown on the Strike picker and the Option chain page. It draws /api/strike_compare; it decides nothing. */
(function(){
  const q=s=>document.querySelector(s);
  const G=n=>{try{return (0,eval)(n)}catch(e){return undefined}};
  const num=(v,d=0)=>v==null||isNaN(v)?'—':Number(v).toLocaleString('en-IN',{minimumFractionDigits:d,maximumFractionDigits:d});
  const inr=v=>'₹'+num(v,0);
  const ICON={stop:'🛑',target:'🎯',time:'⏱',hard:'🔔'};
  const tok={}; let last={};

  function col(s,lean){
    const cls=s.side==='CALL'?'up':'dn';
    if(!s.ok) return `<div class="sd-col ${cls}"><h4>${s.side||''}</h4><div class="gx-note">${esc(s.reason||'Is side ke liye koi strike nahi mila.')}</div></div>`;
    const best=lean===s.side?' best':'';
    return `<div class="sd-col ${cls}${best}"><div class="sd-ch"><h4>${s.side} <span class="grade g-${s.grade}">${s.grade_text}</span>${best?'<span class="sd-lean">jhukav yahan</span>':''}</h4><div class="sd-ctr">${esc(s.contract)}</div></div>
      <div class="sd-kv"><span>Entry</span><b>₹${num(s.entry,2)}</b><span>Reward/Risk</span><b>${s.rr}R</b>
        <span>Target par kamayi</span><b class="up">+${inr(s.profit_lot)}/lot</b><span>Stop par nuksaan</span><b class="dn">−${inr(s.loss_lot)}/lot</b>
        <span>Break-even</span><b>${num(s.breakeven_spot,0)} (${num(Math.abs(s.breakeven_move),0)} pt door)</b><span>Delta / Spread</span><b>${Math.abs(s.delta)} / ${s.spread_pct??'—'}%</b></div>
      <div class="sd-hold"><b>Kab tak hold:</b> ${s.hold_until} tak (≈${s.hold_min} min)</div>
      <ul class="sd-rules">${s.rules.map(r=>`<li class="${r.kind}"><span>${ICON[r.kind]}</span>${esc(r.text)}</li>`).join('')}</ul>
      ${s.warnings.length?`<ul class="sp-warn">${s.warnings.map(w=>`<li>${esc(w)}</li>`).join('')}</ul>`:''}</div>`;
  }
  function card(d){
    const c=d.call_points,p=d.put_points,tot=c+p,pct=tot?Math.round(100*c/tot):50, ch=d.chain||{};
    const strat=d.strategy_now||{}, sig=strat.signal==='BUY_CE'?'CALL setup confirm':strat.signal==='BUY_PE'?'PUT setup confirm':'HOLD (koi confirm setup nahi)';
    return `<div class="sd-h"><div><div class="gx-kicker">CALL vs PUT</div><div class="sd-title">Abhi kis taraf jana zyada theek?</div></div><span class="sd-time">${esc(d.symbol)} · ${esc(d.at)}</span></div>
      <div class="sd-verdict ${d.lean==='CALL'?'up':d.lean==='PUT'?'dn':'eq'}"><div class="sd-vt">${esc(d.verdict)}</div>
        <div class="sd-balance"><span>PUT ${p}</span><div class="sd-bar"><i style="width:${pct}%"></i></div><span>CALL ${c}</span></div></div>
      <div class="sd-strat">Strategy abhi: <b>${sig}</b>${(strat.blocked||[])[0]?` · ${esc(strat.blocked[0])}`:''}${d.entry_window&&!d.entry_window.open?`<br><span class="sd-closed">Bot ka entry window ${esc(d.entry_window.end)} par band ho chuka: abhi naya trade nahi lega. Ye card sirf samajhne ke liye hai.</span>`:''}<br><span class="gx-note">Stop/target ka aadhar: ${esc(d.basis)}.</span></div>
      <div class="sd-cols">${col(d.call,d.lean)}${col(d.put,d.lean)}</div>
      <div class="sd-ft">Option chain ne kya bataya</div>
      <ul class="sd-factors">${d.factors.map(f=>`<li><span class="sd-pt ${f.side==='CALL'?'up':f.side==='PUT'?'dn':'eq'}">${f.side||'–'}</span><b>${esc(f.name)}:</b> ${esc(f.text)}</li>`).join('')}</ul>
      ${ch.available?`<div class="sd-chain"><span>PCR <b>${ch.pcr}</b></span><span>Support <b>${ch.support}</b></span><span>Resistance <b>${ch.resistance}</b></span><span>Max pain <b>${ch.max_pain}</b></span><span>Expiry <b>${esc(ch.expiry)}</b></span></div>`:`<div class="gx-note">Option chain data nahi mila: ${esc(ch.reason||'')}</div>`}
      <div class="gx-note">${esc(d.disclaimer)}</div>
      <div class="sd-foot"><button class="btn ghost" data-sd-ai>AI se samjho</button><div class="sd-ai" data-sd-out></div></div>`;
  }
  function facts(d){
    const side=s=>s.ok?{contract:s.contract,entry:s.entry,reward_risk:s.rr,delta:s.delta,spread_pct:s.spread_pct,breakeven_spot:s.breakeven_spot,hold_until:s.hold_until,theta_cost_over_hold:s.theta_cost,exit_rules:s.rules.map(r=>r.text),warnings:s.warnings,grade:s.grade_text}:{reason:s.reason};
    return {symbol:d.symbol,spot:d.spot,verdict:d.verdict,call_points:d.call_points,put_points:d.put_points,strategy_now:d.strategy_now,chain:d.chain,factors:d.factors,call:side(d.call),put:side(d.put),note:'Lean option chain/trend se hai, strategy signal nahi.'};
  }
  async function draw(host,sym,key){
    const my=tok[key]=(tok[key]||0)+1;
    if(!host.dataset.loaded) host.innerHTML='<div class="sd-skel"><i></i><i></i><i></i></div>';
    try{ const d=await api('/api/strike_compare/'+encodeURIComponent(sym)); if(tok[key]!==my) return;
      last[key]=d; host.dataset.loaded='1'; host.innerHTML=card(d); host.classList.add('on');
      const b=host.querySelector('[data-sd-ai]'); if(b) b.onclick=async()=>{ const out=host.querySelector('[data-sd-out]'); out.textContent='Soch raha hai…'; b.disabled=true;
        try{ const j=await api('/api/page_explain',{page:'strike_compare',facts:facts(d),question:'CALL aur PUT me kaun si taraf zyada theek lag rahi hai aur kyun? Hold aur exit kab? Sirf diye gaye numbers se.'}); out.textContent=j.text; }catch(e){ out.textContent=e.message; } b.disabled=false; };
    }catch(e){ if(tok[key]===my) host.innerHTML=`<div class="gx-note">CALL vs PUT card nahi ban paya: ${esc(e.message)}</div>`; }
  }
  function mount(id,anchorSel,key){
    let host=q('#'+id); if(!host){ const a=q(anchorSel); if(!a) return null; host=document.createElement('div'); host.id=id; host.className='sd-card'; a.insertAdjacentElement('beforebegin',host); }
    return host;
  }
  function wrap(name,fn){ const o=window[name]; if(typeof o!=='function') return; window[name]=async function(...a){ const r=await o.apply(this,a); try{ fn(); }catch(e){ console.warn('sides:',e); } return r; }; }
  function install(){
    wrap('runPicker',()=>{ const sym=(q('#sp-sym').value||'').trim().toUpperCase(); const h=mount('sp-compare','#sp-out','sp'); if(h&&sym){ h.dataset.loaded=''; draw(h,sym,'sp'); } });
    { const b=q('#sp-run'); if(b) b.onclick=window.runPicker; }   // the button held the original function, point it at the wrapped one
    wrap('loadOC',()=>{ const sym=G('ocSym'); const h=mount('oc-compare','#oc-stats','oc'); if(h&&sym){ h.dataset.loaded=''; draw(h,sym,'oc'); } });
    setInterval(()=>{ if(document.hidden) return;
      if(currentView==='oc'&&q('#oc-compare')&&G('ocSym')) draw(q('#oc-compare'),G('ocSym'),'oc');
      if(currentView==='strikes'&&q('#sp-compare')&&q('#sp-sym').value) draw(q('#sp-compare'),q('#sp-sym').value.trim().toUpperCase(),'sp'); },20000);
  }
  if(document.readyState==='loading') document.addEventListener('DOMContentLoaded',install); else install();
})();
