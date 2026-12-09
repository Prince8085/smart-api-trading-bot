/* Trade lane: a 3D ladder of Entry / Stop / Trailing stop / Target with a live price pin, for a setup that is forming, ready,
   running or finished. It only DRAWS what the bot and chart already recorded (positions, plans, recorded exits). It decides nothing. */
(function(){
  const q=s=>document.querySelector(s), G=n=>{try{return (0,eval)(n)}catch(e){return undefined}};
  const num=(v,d=2)=>v==null||isNaN(v)?'—':Number(v).toLocaleString('en-IN',{minimumFractionDigits:d,maximumFractionDigits:d});
  const inr=v=>(v<0?'−':'+')+'₹'+Math.abs(Math.round(v)).toLocaleString('en-IN');
  const STEPS=['Setup ban raha','Entry confirm','Trade chal raha','Exit'];
  const H=300, GAP=46;
  let cur={key:null}, demo=false, demoT=0, demoTimer=null;

  function pick(sym){
    const st=G('ST')||{}, sm=st.summary||{}, sg=(st.signals||{})[sym]||{};
    const pos=(sm.positions||[]).find(p=>p.symbol===sym);
    if(pos) return {mode:'open',pos};
    const tp=sg.trade_plan||{};
    if((sg.signal==='BUY_CE'||sg.signal==='BUY_PE')&&tp.valid&&tp.option_ltp) return {mode:'ready',sg,tp};
    const done=(sm.closed_today||[]).find(t=>t.symbol===sym);
    const lw=window.chartLiveWatch&&window.chartLiveWatch(sym);
    if(lw) return {mode:'watch',lw,done};
    if(done) return {mode:'closed',done};
    return {mode:'idle',sg};
  }
  function demoPos(){   // a clearly-labelled example so the ladder can be seen without waiting for a real trade
    const t=demoT, entry=140, R=36, sl0=entry-R, tgt=entry+4*R;
    const path=[0,.3,.7,1.2,1.0,1.8,2.4,2.0,3.1,3.6,4.1];
    const r=path[Math.min(path.length-1,Math.floor(t/2))];
    const price=entry+r*R, be=r>=1, trail=be?Math.max(sl0,entry+(r-1.0)*R*0.9):sl0;
    return {mode:'open',demo:true,pos:{symbol:'DEMO',tradingsymbol:'NIFTY…CE (example)',entry_price:entry,current_price:price,initial_sl:sl0,stop_loss:Math.max(sl0,trail),target_price:tgt,r_unit:R,
      breakeven_done:be,quantity:65,r_now:r,unrealized:(price-entry)*65,held_min:Math.round(t*3),option_type:'CE',peak_price:price,spot_sl:null,spot_target:null,entry_spot:null}};
  }

  function levelsFor(s){
    if(s.mode==='open'){ const p=s.pos, L=[{k:'tgt',l:'TARGET',p:p.target_price},{k:'ent',l:'ENTRY',p:p.entry_price},{k:'sl',l:p.stop_loss>p.initial_sl+0.01?'TRAILING STOP':'STOP-LOSS',p:p.stop_loss}];
      if(p.stop_loss>p.initial_sl+0.01) L.push({k:'sl0',l:'Pehla stop',p:p.initial_sl,ghost:1}); return L; }
    if(s.mode==='ready'){ const t=s.tp; return [{k:'tgt',l:'TARGET',p:t.premium_target},{k:'ent',l:'ENTRY (plan)',p:t.option_ltp},{k:'sl',l:'STOP-LOSS',p:t.premium_sl}]; }
    return [];
  }
  function layout(L,pin){
    const vals=L.map(x=>x.p).concat(pin==null?[]:[pin]).filter(v=>v!=null), lo=Math.min(...vals), hi=Math.max(...vals), pad=(hi-lo)*.12||1, a=lo-pad, b=hi+pad;
    const y=v=>(b-v)/(b-a)*(H-40)+20;
    const arr=L.map(x=>({...x,y:y(x.p)})).sort((m,n)=>m.y-n.y);
    for(let i=1;i<arr.length;i++) if(arr[i].y-arr[i-1].y<GAP) arr[i].y=arr[i-1].y+GAP;   // slabs must not overlap; the label still shows the real price
    return {arr,y};
  }

  function build(host,s,key){
    const L=levelsFor(s);
    host.innerHTML=`<div class="ln-in"><div class="ln-top"><div><div class="gx-kicker">TRADE LANE ${s.demo?'· DEMO (example numbers, real trade nahi)':''}</div><div class="ln-title" data-t></div></div><button class="btn ghost ln-demo" data-demo>${demo?'Demo band karo':'Demo dikhao'}</button></div>
      <div class="ln-steps">${STEPS.map((t,i)=>`<span class="ln-step" data-i="${i}"><i>${i+1}</i>${t}</span>`).join('<b class="ln-link"></b>')}</div>
      <div class="ln-body">${L.length?`<div class="ln-stage"><div class="ln-tower" style="height:${H}px"><div class="ln-zone ln-zg" data-zg></div><div class="ln-zone ln-zr" data-zr></div>
        ${L.map(x=>`<div class="ln-slab ${x.k}${x.ghost?' ghost':''}" data-k="${x.k}"><span class="ln-l">${x.l}</span><span class="ln-p" data-p></span><span class="ln-d" data-d></span></div>`).join('')}
        <div class="ln-pin" data-pin><i></i><span data-pv></span></div></div></div>`:`<div class="ln-empty" data-empty></div>`}
        <div class="ln-side" data-side></div></div></div>`;
    host.dataset.key=key;
    host.querySelector('[data-demo]').onclick=()=>toggleDemo();
  }

  function update(host,s){
    const T=host.querySelector('[data-t]'), side=host.querySelector('[data-side]');
    const stepOf={idle:-1,watch:0,ready:1,open:2,closed:3}[s.mode];
    host.querySelectorAll('.ln-step').forEach(e=>{ const i=+e.dataset.i; e.classList.toggle('on',i===stepOf); e.classList.toggle('done',i<stepOf||(s.mode==='closed'&&i<=3)); });
    host.dataset.mode=s.mode;
    if(s.mode==='open'){
      const p=s.pos, win=p.current_price>=p.entry_price, trailing=p.stop_loss>p.initial_sl+0.01, L=layout(levelsFor(s),p.current_price);
      host.querySelectorAll('.ln-slab').forEach(e=>{ const x=L.arr.find(m=>m.k===e.dataset.k); if(!x) return; e.style.transform=`translateY(${x.y-17}px)`; e.querySelector('[data-p]').textContent='₹'+num(x.p);
        const base=p.entry_price; e.querySelector('[data-d]').textContent=x.k==='ent'?'':` ${x.p>=base?'+':'−'}${num(Math.abs(x.p-base)/p.r_unit,1)}R`; });
      const py=L.y(p.current_price); const pin=host.querySelector('[data-pin]'); pin.style.transform=`translateY(${py-13}px)`; pin.classList.toggle('win',win); pin.classList.toggle('loss',!win);
      host.querySelector('[data-pv]').textContent='₹'+num(p.current_price);
      const ey=L.y(p.entry_price), zg=host.querySelector('[data-zg]'), zr=host.querySelector('[data-zr]');
      zg.style.cssText=`top:${Math.min(ey,py)}px;height:${win?Math.abs(py-ey):0}px;opacity:${win?1:0}`; zr.style.cssText=`top:${Math.min(ey,py)}px;height:${win?0:Math.abs(py-ey)}px;opacity:${win?0:1}`;
      const nearT=(p.target_price-p.current_price)/p.r_unit<0.6, nearS=(p.current_price-p.stop_loss)/p.r_unit<0.5;
      host.classList.toggle('hot-t',nearT); host.classList.toggle('hot-s',nearS&&!win);
      T.textContent=`${p.tradingsymbol} · ${win?'profit me':'loss me'} ${num(Math.abs(p.r_now??((p.current_price-p.entry_price)/p.r_unit)),2)}R`;
      const mode=G('SAVED')&&G('SAVED').trail_mode;
      const trailTxt=trailing?`Trailing stop chal raha: stop ab ₹${num(p.stop_loss)} (peak ₹${num(p.peak_price)} se peeche).`:
        (mode==='off'||mode==null?'Trailing stop band hai (Settings me). Stop wahin rahega jab tak target ya stop na lage.':p.breakeven_done?'Trailing shuru hone wala hai.':'Trailing tab shuru hoga jab breakeven hit ho.');
      side.innerHTML=`<div class="ln-pnl ${win?'up':'dn'}">${inr(p.unrealized||0)}<small>abhi ka P&L (charges ke bina)</small></div>
        <div class="ln-kv"><span>Entry</span><b>₹${num(p.entry_price)}</b><span>Abhi</span><b>₹${num(p.current_price)}</b><span>Stop</span><b>₹${num(p.stop_loss)}</b><span>Target</span><b>₹${num(p.target_price)}</b><span>Qty</span><b>${p.quantity}</b><span>Hold</span><b>${p.held_min!=null?Math.round(p.held_min)+' min':'—'}</b></div>
        <div class="ln-note">${trailTxt}</div><div class="ln-note">Stop ya target par bot khud exit karega. Kuch bhi ho square-off time par band.</div>`;
    }else if(s.mode==='ready'){
      const t=s.tp, L=layout(levelsFor(s),t.option_ltp);
      host.querySelectorAll('.ln-slab').forEach(e=>{ const x=L.arr.find(m=>m.k===e.dataset.k); if(!x) return; e.style.transform=`translateY(${x.y-17}px)`; e.querySelector('[data-p]').textContent='₹'+num(x.p); const base=t.option_ltp; e.querySelector('[data-d]').textContent=x.k==='ent'?'':` ${x.p>=base?'+':'−'}${num(Math.abs(x.p-base)/Math.max(0.05,base-t.premium_sl),1)}R`; });
      const pin=host.querySelector('[data-pin]'); pin.style.transform=`translateY(${L.y(t.option_ltp)-13}px)`; pin.classList.add('win'); host.querySelector('[data-pv]').textContent='plan';
      T.textContent=`${s.sg.signal==='BUY_CE'?'CALL':'PUT'} setup confirm: ${t.tradingsymbol}`;
      side.innerHTML=`<div class="ln-note">Setup confirm hua. Entry ke liye bot ${s.sg.auto?'':'(Auto-execute on ho to) '}contract ka taaza quote padhta hai.</div>
        <div class="ln-kv"><span>Entry (plan)</span><b>₹${num(t.option_ltp)}</b><span>Stop</span><b>₹${num(t.premium_sl)}</b><span>Target</span><b>₹${num(t.premium_target)}</b><span>Lots</span><b>${t.num_lots??'—'}</b></div>`;
    }else{
      const e=host.querySelector('[data-empty]'); host.querySelector('.ln-body').classList.add('flat');
      if(s.mode==='watch'){ const lw=s.lw; T.textContent=`${lw.side==='UP'?'Upside':'Downside'} watch: setup ban sakta hai`; if(e) e.innerHTML=`<div class="ln-big">👀</div>`;
        side.innerHTML=`<div class="ln-note">${(lw.reasons||[]).map(x=>x).join('<br>')}</div><div class="ln-note">Ye sirf watch hai. Entry tabhi jab strategy candle band hone par confirm kare.</div>`; }
      else if(s.mode==='closed'){ const d=s.done, win=d.net_pnl>0; T.textContent=`Trade khatam: ${d.tradingsymbol}`; if(e) e.innerHTML=`<div class="ln-big ${win?'up':'dn'}">${win?'🎯':'🛑'}</div>`;
        side.innerHTML=`<div class="ln-pnl ${win?'up':'dn'}">${inr(d.net_pnl)}<small>net (charges ke baad) · ${num(d.r_multiple,2)}R</small></div><div class="ln-kv"><span>Entry</span><b>₹${num(d.entry)}</b><span>Exit</span><b>₹${num(d.exit)}</b></div><div class="ln-note">Wajah: ${d.exit_reason}</div>`; }
      else{ T.textContent='Abhi koi setup nahi'; if(e) e.innerHTML=`<div class="ln-big">⏳</div>`;
        side.innerHTML=`<div class="ln-note">Strategy abhi intezaar me hai. Setup ban-ne par yahan Entry, Stop, Target aur (agar on ho) Trailing stop ki 3D ladder dikhegi, aur trade chalne tak live move karegi.</div>`; }
    }
    // tell the chart where the trade lives, so it can paint the profit / risk zones on the candles
    const p=s.mode==='open'&&!s.demo?s.pos:null;
    window.tradeZone=p&&p.entry_spot&&(p.spot_sl||p.spot_target)?{symbol:p.symbol,entry:p.entry_spot,sl:p.spot_sl,target:p.spot_target,ce:p.option_type==='CE'}:null;
    window.chartZones&&window.chartZones();
  }

  function render(){
    const host=q('#cx-lane'); if(!host) return;
    const sym=(window.chartSymbol&&window.chartSymbol())||G('chartSym')||'NIFTY';
    const s=demo?demoPos():pick(sym);
    const key=s.mode+'|'+sym+'|'+(s.pos?s.pos.id||s.pos.tradingsymbol:'')+'|'+(s.done?s.done.exit_time:'')+(s.demo?'D':'')+'|'+(s.pos&&s.pos.stop_loss>s.pos.initial_sl+.01?'T':'');
    if(host.dataset.key!==key){ build(host,s,key); if(host.dataset.had) host.classList.add('ln-sw'); host.dataset.had=1; host.classList.remove('hidden'); }
    update(host,s);
  }
  function toggleDemo(){ demo=!demo; demoT=0; clearInterval(demoTimer); if(demo) demoTimer=setInterval(()=>{ demoT=(demoT+1)%24; render(); },1100); render(); }
  function install(){ setInterval(()=>{ try{ if(typeof currentView!=='undefined'&&currentView==='chart') render(); }catch(e){} },1500); setTimeout(render,1500); }
  if(document.readyState==='loading') document.addEventListener('DOMContentLoaded',install); else install();
})();
