/* Chart extras: toggles, merged levels, Fibonacci, watch / setup markers, hover, side panel, session replay.
   Draws what /api/chart calculated; it decides nothing. Uses page globals: chart, cSeries, e9, e21, vw, priceLines, api, esc, $. */
(function(){
  const KEY='chartx.v1';
  const TOGGLES=[['ema','EMA 9/21'],['vwap','VWAP'],['prevday','Kal high/low'],['orange','Opening range'],['trigger','Entry triggers'],
    ['fib','Fib'],['trade','Setup SL/TGT'],['ib','Initial balance'],['noise','Noise area'],['liquidity','Liquidity'],['fib_extra','Fib 23.6/78.6'],['watch_past','Past watches']];
  let state=null, data=null, lines=[], fibLine=null, fibSeries=null, mk=[], date=null;
  const num=(v,d=2)=>v==null?'—':Number(v).toLocaleString('en-IN',{minimumFractionDigits:d,maximumFractionDigits:d});
  const NR='Not recorded';

  function load(defaults){
    if(state) return;
    let saved={}; try{saved=JSON.parse(localStorage.getItem(KEY)||'{}')}catch(e){}
    state={...defaults,...saved};
  }
  function bar(){
    const box=document.getElementById('cx-toggles'); if(!box||!data) return;
    box.innerHTML=TOGGLES.map(([k,l])=>`<button class="cx-t${state[k]?' on':''}" data-cx="${k}">${l}</button>`).join('');
    box.querySelectorAll('button').forEach(b=>b.onclick=()=>{state[b.dataset.cx]=!state[b.dataset.cx];
      try{localStorage.setItem(KEY,JSON.stringify(state))}catch(e){} draw();bar();});
    const s=document.getElementById('cx-session');
    if(s){ s.innerHTML=data.sessions.map(x=>`<option value="${x.date}"${x.date===data.session?' selected':''}>${x.label}</option>`).join('');
      s.onchange=()=>{ date=s.value; window.chartReplay=date!==data.sessions[0].date; window.loadChart&&loadChart(); }; }
  }

  function levelRows(){
    const rows=(data.levels||[]).filter(l=>state[l.group]).sort((a,b)=>b.price-a.price), out=[];
    for(const r of rows){ const last=out[out.length-1];   // same price = one line: "ORL + IBL"
      if(last&&Math.abs(last.price-r.price)<=0.05){ if(!last.names.includes(r.name)) last.names.push(r.name); last.dashed=last.dashed&&r.dashed; }
      else out.push({...r,names:[r.name]}); }
    return out.map(o=>({...o,name:o.names.join(' + ')}));
  }

  /* ---------- levels: one label per cluster, far levels become chips (so they never squash the candles) ---------- */
  const FAR=0.006, PRI=['trigger','prevday','orange','fib','trade','ib','noise','liquidity'];
  function lineRows(){
    const rows=levelRows().map(l=>({price:l.price,name:l.name,color:l.color,dashed:l.dashed?2:0,group:l.group}));
    const f=data.fib;
    if(state.fib&&f) f.levels.filter(x=>x.default||state.fib_extra).forEach(x=>rows.push({price:x.price,name:'Fib '+x.label,color:'#B7791F',dashed:3,group:'fib'}));
    const pl=window.pickerLines; if(pl&&pl.symbol===data.symbol&&!data.replay){ rows.push({price:pl.sl,name:'Picker SL',color:'#f43f5e',dashed:2,group:'trade'}); rows.push({price:pl.tgt,name:'Picker TGT',color:'#10b981',dashed:2,group:'trade'}); }
    return rows;
  }
  function drawLines(){
    lines.forEach(l=>cSeries.removePriceLine(l)); lines=[];
    const last=data.last_price, rows=lineRows(), near=[], far=[];
    rows.forEach(r=>(Math.abs(r.price-last)/last>FAR?far:near).push(r));
    near.sort((a,b)=>a.price-b.price);
    const tol=Math.max(last*0.0004,0.5), clusters=[];
    for(const r of near){ const c=clusters[clusters.length-1]; if(c&&r.price-c[0].price<=tol) c.push(r); else clusters.push([r]); }
    for(const c of clusters){
      const rep=c.slice().sort((a,b)=>Math.abs(a.price-last)-Math.abs(b.price-last))[0];
      const names=[...new Set(c.map(x=>x.name))], title=names.slice(0,3).join(' · ')+(names.length>3?` +${names.length-3}`:'');
      const onPrice=Math.abs(rep.price-last)<tol*0.6;   // the live price label already sits there
      c.forEach(r=>lines.push(cSeries.createPriceLine({price:r.price,color:r.color,lineWidth:1,lineStyle:r.dashed,axisLabelVisible:r===rep&&!onPrice,title:r===rep?title:''})));
    }
    const box=document.getElementById('cx-far'); if(!box) return;
    const groups=[]; far.sort((a,b)=>b.price-a.price).forEach(r=>{ const g=groups[groups.length-1]; if(g&&Math.abs(g.price-r.price)<=tol) g.names.push(r.name); else groups.push({price:r.price,names:[r.name]}); });
    const fh=groups.map(g=>{ const d=g.price-last; return `<span class="cx-fc ${d>0?'up':'dn'}">${d>0?'▲':'▼'} ${esc([...new Set(g.names)].join(' · '))} ${num(g.price,0)} <i>${d>0?'+':''}${num(d,0)} pt</i></span>`; }).join('');
    if(box.dataset.sig!==fh){ box.dataset.sig=fh; box.innerHTML=fh; }
    box.classList.toggle('on',groups.length>0);
  }

  /* ---------- time bands: lunch (no entries), after last entry, previous day ---------- */
  function tsOf(hhmm){ const [h,m]=hhmm.split(':').map(Number), [Y,M,D]=data.session.split('-').map(Number); return Date.UTC(Y,M-1,D,h,m)/1000; }
  function xOf(ts){ const c=data.candles; if(!c.length) return null; const bar=c.length>1?c[1].time-c[0].time:300;
    let lo=0,hi=c.length-1; if(ts>=c[hi].time){ return chart.timeScale().logicalToCoordinate(hi+(ts-c[hi].time)/bar); } if(ts<=c[0].time) return chart.timeScale().logicalToCoordinate((ts-c[0].time)/bar);
    while(hi-lo>1){ const mid=(lo+hi)>>1; if(c[mid].time<=ts) lo=mid; else hi=mid; }
    return chart.timeScale().logicalToCoordinate(lo+(ts-c[lo].time)/(c[hi].time-c[lo].time)); }
  function bands(){
    const host=document.getElementById('chart'); if(!host||!data) return;
    let layer=document.getElementById('cx-bands'); if(!layer){ layer=document.createElement('div'); layer.id='cx-bands'; layer.className='cx-bands'; host.parentNode.appendChild(layer); }
    const r=data.rules, W=host.clientWidth-(chart.priceScale('right').width()||60), H=host.clientHeight-28; layer.style.height=H+'px'; layer.style.width=W+'px';
    const out=[], seg=(a,b,cls,label)=>{ const x1=xOf(a), x2=xOf(b); if(x1==null||x2==null) return; const l=Math.max(0,Math.min(x1,x2)), rr=Math.min(W,Math.max(x1,x2)); if(rr-l<4) return; out.push(`<div class="cx-band ${cls}" style="left:${l}px;width:${rr-l}px"><span>${label}</span></div>`); };
    if(r&&state.sessions!==false){
      if(r.skip_lunch) seg(tsOf('12:00'),tsOf('13:15'),'lunch','Lunch: entry nahi');
      if(r.entry_end) seg(tsOf(r.entry_end),tsOf('15:30'),'late','Entry band');
    }
    const day=data.candles.find(c=>!data.replay&&c.time>=tsOf('09:15'));
    if(day&&day.time!==data.candles[0].time){ const x=xOf(day.time); if(x!=null&&x>0&&x<W) out.push(`<div class="cx-prev" style="left:0;width:${x}px"></div><div class="cx-dayline" style="left:${x}px"><span>Aaj</span></div>`); }
    const bh=out.join('');
    if(layer.dataset.sig!==bh){ layer.dataset.sig=bh; layer.innerHTML=bh; layer.classList.toggle('still',layer.dataset.shown==='1'); layer.dataset.shown='1'; }
  }

  /* ---------- "Aaj ka nichod" card with a range thermometer ---------- */
  function dayCard(){
    const host=document.getElementById('cx-day'); if(!host||!data||!data.day){ if(host) host.innerHTML=''; return; }
    const d=data.day, rng=d.high-d.low||1, pos=Math.max(0,Math.min(100,(d.last-d.low)/rng*100));
    const at=v=>Math.max(0,Math.min(100,(v-d.low)/rng*100));
    const mid=(d.last-d.open)/rng, kind=Math.abs(mid)<0.3?'Range-bound (sideways)':mid>0?'Upar ka jhukav':'Neeche ka jhukav';
    const trig=data.levels.filter(l=>l.group==='trigger'); const call=trig.find(l=>/CALL/.test(l.name)), put=trig.find(l=>/PUT/.test(l.name));
    const tx=(l,s)=>l?`${s} trigger ${num(l.price,0)} (${l.price>d.last?'+':''}${num(l.price-d.last,0)} pt)`:'';
    const why=data.no_confirm?`<div class="cx-day-why">${esc(data.no_confirm)}</div>`:'';
    const html=`<div class="cx-day-in"><div class="cx-day-l"><div class="gx-kicker">Aaj ka nichod ${data.replay?'· '+esc(data.session):''}</div>
      <div class="cx-day-t">${kind}: ${num(d.low,0)} – ${num(d.high,0)} (${num(rng,0)} pt)</div>
      <div class="cx-day-s">Abhi ${num(d.last,1)}, range ke ${Math.round(pos)}% par · open se ${d.last>=d.open?'+':''}${num(d.last-d.open,0)} pt${d.vwap?` · VWAP se ${d.last>=d.vwap?'+':''}${num(d.last-d.vwap,0)} pt`:''}</div>
      <div class="cx-day-s">${[tx(call,'CALL'),tx(put,'PUT')].filter(Boolean).join(' · ')}</div>${why}</div>
      <div class="cx-day-r"><div class="cx-thermo"><i class="fill" style="width:${pos}%"></i>${d.vwap?`<b class="vw" style="left:${at(d.vwap)}%" title="VWAP"></b>`:''}<b class="px" style="left:${pos}%"></b></div>
        <div class="cx-th-l"><span>Low ${num(d.low,0)}<br><small>${esc(d.low_time)}</small></span><span style="text-align:right">High ${num(d.high,0)}<br><small>${esc(d.high_time)}</small></span></div></div></div>`;
    if(host.dataset.sig===html) return;   // same numbers: do not rebuild, so nothing re-animates (that was the blinking)
    const first=!host.dataset.sig; host.dataset.sig=html; host.innerHTML=html; if(!first) host.classList.add('still');
  }

  /* ---------- profit / risk zones of the running trade, painted on the candles ---------- */
  function zones(){
    const host=document.getElementById('chart'); if(!host||!data||!window.cSeries&&typeof cSeries==='undefined') return;
    let L=document.getElementById('cx-zones'); const z=window.tradeZone;
    if(!z||z.symbol!==data.symbol||data.replay){ if(L) L.innerHTML=''; if(L) L.dataset.sig=''; return; }
    if(!L){ L=document.createElement('div'); L.id='cx-zones'; L.className='cx-zones'; host.parentNode.appendChild(L); }
    const W=host.clientWidth-(chart.priceScale('right').width()||60), H=host.clientHeight-28; L.style.width=W+'px'; L.style.height=H+'px';
    const y=v=>v==null?null:cSeries.priceToCoordinate(v), ye=y(z.entry), ys=y(z.sl), yt=y(z.target);
    if(ye==null) return;
    if(!L.dataset.sig){ L.innerHTML='<div class="cz cz-g"><span>PROFIT ZONE</span></div><div class="cz cz-r"><span>RISK ZONE</span></div><div class="cz-line"><span>ENTRY</span></div>'; L.dataset.sig='1'; }
    const set=(el,a,b)=>{ if(a==null||b==null){ el.style.display='none'; return; } el.style.display='block'; el.style.top=Math.min(a,b)+'px'; el.style.height=Math.abs(a-b)+'px'; };
    set(L.querySelector('.cz-g'),ye,yt); set(L.querySelector('.cz-r'),ye,ys);
    const ln=L.querySelector('.cz-line'); ln.style.top=ye+'px';
  }
  window.chartZones=zones; window.chartSymbol=()=>data&&data.symbol; window.chartLiveWatch=sym=>data&&!data.replay&&data.symbol===sym?data.live_watch:null;
  setInterval(()=>{ try{ zones(); }catch(e){} },1000);
  function draw(){
    if(!data) return;
    e9.applyOptions({visible:!!state.ema,lineWidth:1,color:'#6B7FD7'}); e21.applyOptions({visible:!!state.ema,lineWidth:1,color:'#D9A441'});
    vw.applyOptions({visible:!!state.vwap,lineWidth:1,lineStyle:2,color:'#8B5CF6'});
    lines.forEach(l=>cSeries.removePriceLine(l)); lines=[];
    fibLine=[];
    if(fibSeries){ chart.removeSeries(fibSeries); fibSeries=null; }
    const f=data.fib;
    if(state.fib&&f){
      fibSeries=chart.addLineSeries({color:'#B7791F',lineWidth:1,lineStyle:1,priceLineVisible:false,lastValueVisible:false,crosshairMarkerVisible:false});
      const first=data.candles[0].time;
      const pts=[[f.p1.candle_ts,f.p1.price],[f.p2.candle_ts,f.p2.price]].filter(p=>p[0]>=first).map(p=>({time:p[0],value:p[1]}));
      if(pts.length===2) fibSeries.setData(pts);
    }
    mk=(data.markers||[]).filter(m=>m.kind==='confirmed'||state.watch_past).map(m=>({...m}));
    const lw=data.live_watch; if(lw) mk.push(watchMarker(lw));
    mk.sort((a,b)=>a.time-b.time);
    cSeries.setMarkers(mk);
    drawLines(); bands(); dayCard(); zones();
    const info=document.getElementById('cx-status'); if(!info) return;
    const parts=[];
    parts.push(data.replay?`<b>Replay ${esc(data.session)}</b> (live nahi)`:'');
    parts.push(f?`Fib: ${esc(f.text)}`:'Fib: confirm swing jodi abhi nahi');
    if(data.no_confirm) parts.push(`<b>No confirm setup</b> — ${esc(data.no_confirm)}`);
    parts.push(esc(data.vwap_source));
    info.innerHTML=parts.filter(Boolean).join('<br>');
  }
  function watchMarker(lw){
    const up=lw.side==='UP';
    return {time:lw.ts,position:up?'belowBar':'aboveBar',color:'#B7791F',shape:up?'arrowUp':'arrowDown',text:up?'Upside watch':'Downside watch',id:'live-watch',kind:'watch_live'};
  }

  /* ---------- hover + panel ---------- */
  function eventAt(t){ if(!data||t==null) return null;
    if(data.live_watch&&data.live_watch.ts===t) return data.live_watch;
    return (data.events||[]).find(e=>e.ts===t&&(e.kind==='confirmed'||state.watch_past))||null; }
  function tipHtml(e){ return `<b>${esc(e.summary)}</b><br>Candle close ${e.bar_close}`+(e.trigger&&e.trigger.level?` · trigger ${num(e.trigger.level)}`:''); }
  function ensureTip(){ let t=document.getElementById('cx-tip'); if(!t){ t=document.createElement('div'); t.id='cx-tip'; t.className='cx-tip'; t.hidden=true;
      document.getElementById('chart').parentNode.appendChild(t);} return t; }

  function checksTable(cs){ return `<table class="cx-tb">${(cs||[]).map(c=>`<tr class="${c.ok?'ok':'bad'}"><td>${c.ok?'✓':'✗'}</td><td>${esc(c.name)}</td><td>${esc(c.value)}<br><span>${esc(c.rule)}</span></td></tr>`).join('')}</table>`; }
  function swingBlock(s){ if(!s) return `<p class="cx-n">Confirm swing jodi: ${NR}</p>`;
    const row=(l,p)=>`<tr><td>${l}</td><td>${num(p.price)}</td><td>swing candle ${p.candle_time} (band ${p.candle_close})<br><span>confirm hua ${p.confirmed_time} (+${p.confirmed_after_bars} candle baad)</span></td></tr>`;
    return `<table class="cx-tb">${row(s.direction==='up'?'Swing low':'Swing high',s.p1)}${row(s.direction==='up'?'Swing high':'Swing low',s.p2)}</table>`; }
  function recorded(e){ const r=e.recorded||{};
    return `<table class="cx-tb"><tr><td>Candle confirm</td><td>${e.bar_close} par band (${esc(e.bar_time.slice(0,10))})</td></tr>
      <tr><td>Scan khatam</td><td>${esc(r.scan_end||NR)}</td></tr>
      <tr><td>Paper entry</td><td>${esc(r.entry||NR)}</td></tr>
      <tr><td>Option bhav change</td><td>${esc(r.plan_to_entry||NR)}</td></tr></table>`; }

  function openPanel(e){
    const p=document.getElementById('cx-panel'); if(!p) return;
    const conf=e.kind==='confirmed', live=e.kind==='watch_live';
    let h=`<button class="cx-x" id="cx-close" aria-label="Band karo">×</button><h3>${esc(e.summary)}</h3>
      <p class="cx-n">Candle ${e.bar_open}–${e.bar_close}${e.ohlc?` · O ${num(e.ohlc.open)} H ${num(e.ohlc.high)} L ${num(e.ohlc.low)} C ${num(e.ohlc.close)}`:''}</p>`;
    if(e.trigger&&e.trigger.level!=null) h+=`<p><b>Trigger level ${num(e.trigger.level)}</b>${e.trigger.close!=null?` · candle close ${num(e.trigger.close)}`:''}</p>`;
    h+=`<h4>${conf?'Kaun si condition pass hui':live?'Forming candle':'Kya nahi hua (why no trade)'}</h4>`;
    if(e.checks) h+=checksTable(e.checks);
    h+=`<ul class="cx-r">${(e.reasons||[]).map(r=>`<li>${esc(r)}</li>`).join('')}</ul>`;
    if(!live){ h+=`<h4>Swing candle aur confirm time</h4>${swingBlock(e.swing)}`; }
    if(conf){ h+=`<h4>Recorded facts</h4>${recorded(e)}`; if(e.sl_spot) h+=`<p class="cx-n">Plan: SL ${num(e.sl_spot)} · target ${num(e.target_spot)} (spot)</p>`;
      h+=`<button class="btn ghost" id="cx-ai">AI se samjho (sirf recorded facts)</button><div id="cx-ai-out" class="cx-n"></div>`; }
    p.innerHTML=h; p.hidden=false;
    document.getElementById('cx-close').onclick=()=>{p.hidden=true};
    const ai=document.getElementById('cx-ai');
    if(ai) ai.onclick=async()=>{ const out=document.getElementById('cx-ai-out'); out.textContent='Soch raha hai…';
      try{ const j=await api(`/api/marker_explain/${chartSym}`,{id:e.id,date:data.session,interval:chartTf});
        out.textContent=j.text; }catch(x){ out.textContent=x.message; } };
  }

  function hook(){
    if(hook.done) return; hook.done=true;
    const tip=ensureTip();
    chart.timeScale().subscribeVisibleLogicalRangeChange(()=>{ try{ bands(); }catch(e){} });
    new ResizeObserver(()=>{ try{ bands(); }catch(e){} }).observe(document.getElementById('chart'));
    chart.subscribeCrosshairMove(p=>{
      const e=p&&p.time?eventAt(p.time):null;
      if(!e||!p.point){ tip.hidden=true; return; }
      tip.innerHTML=tipHtml(e); tip.hidden=false;
      tip.style.left=Math.min(p.point.x+14,tip.parentNode.clientWidth-250)+'px'; tip.style.top=Math.max(p.point.y-60,8)+'px';
    });
    chart.subscribeClick(p=>{ const e=p&&p.time?eventAt(p.time):null; if(e) openPanel(e); });
  }

  window.chartDate=()=>date&&data&&date!==data.sessions[0].date?date:null;
  window.applyChartExtras=j=>{ data=j; load(j.defaults); hook(); window.chartReplay=!!j.replay; draw(); bar(); };
  window.updateLiveWatch=lw=>{ if(!data||data.replay) return; data.live_watch=lw; draw(); };
  window.setChartSession=d=>{ date=d; window.chartReplay=true; return window.loadChart&&loadChart(); };
  window.openFirstMarker=()=>{ const e=(data&&data.events||[]).find(x=>x.kind==='confirmed'); if(e) openPanel(e); };
  window.openMarkerKind=k=>{ const e=(data&&data.events||[]).find(x=>x.kind===k); if(e){ state.watch_past=true; draw(); openPanel(e); } };
})();
