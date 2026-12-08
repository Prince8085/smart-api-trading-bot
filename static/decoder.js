/* Live candle updates + Market Decoder widget.
   Uses globals from the page script: api, esc, toast, chartSym, chartTf, currentView, cSeries, lastBar, chartKey. */
(function(){
  const num = (v, d=1) => v==null ? '—' : Number(v).toLocaleString('en-IN',{minimumFractionDigits:d,maximumFractionDigits:d});
  const arrow = s => s==='up' ? '▲' : s==='down' ? '▼' : '●';
  const el = id => document.getElementById(id);
  const visible = () => currentView==='chart' && !document.hidden && chartSym;
  let facts=null, livePrice=null, liveBusy=false, decodeBusy=false, aiShownFor='';

  function setPill(cls, text){ const p=el('c-live'); p.className='live-pill '+cls; p.querySelector('span').textContent=text; }

  async function tick(){
    if(!visible() || liveBusy) return;
    liveBusy=true;
    const sym=chartSym, tf=chartTf;
    try{
      const j=await api(`/api/live/${sym}?interval=${tf}`);
      if(sym!==chartSym || tf!==chartTf) return;
      if(!j.market_open){ setPill('', 'Market band'); }
      else if(j.price==null){ setPill('off', 'Price nahi aa raha'); }
      else{
        setPill(j.streaming?'on':'slow', (j.streaming?'LIVE ':'LIVE (polling) ')+j.clock);
        paintPrice(j.price);
        if(cSeries && lastBar && chartKey===sym+tf && j.bar_time>=lastBar.time){
          lastBar = j.bar_time===lastBar.time
            ? {time:lastBar.time, open:lastBar.open, high:Math.max(lastBar.high,j.price), low:Math.min(lastBar.low,j.price), close:j.price}
            : {time:j.bar_time, open:j.price, high:j.price, low:j.price, close:j.price};
          cSeries.update(lastBar);
        }
      }
    }catch(e){ setPill('off', 'Feed ruka hua'); }
    finally{ liveBusy=false; }
  }

  function paintPrice(p){
    const out=el('dk-price');
    if(out){
      if(livePrice!=null && p!==livePrice) out.style.color = p>livePrice ? '#3CCB8B' : '#F0645A';
      out.textContent=num(p,2);
    }
    livePrice=p;
    paintLadder();
  }

  function paintLadder(){
    const box=el('dk-ladder'); if(!box || !facts) return;
    const px = livePrice ?? facts.price;
    const rows = facts.levels.map(l=>({...l, kind: l.price>px?'resistance':'support'}));
    rows.push({name:'ABHI PRICE', price:px, kind:'now'});
    rows.sort((a,b)=>b.price-a.price);
    box.innerHTML = rows.map(l=>`<div class="lv ${l.kind}"><span>${esc(l.name)}</span><span>${num(l.price)}${l.kind==='now'?'':` <small>(${(l.price-px>0?'+':'')+num(l.price-px,0)})</small>`}</span></div>`).join('');
  }

  function render(f){
    const a=f.action, b=f.bias, chg=f.change;
    el('dk-sym').textContent=f.symbol+' decoder';
    el('dk-time').textContent=`candle ${f.candle_time} · ${f.updated}`;
    el('dk-price').textContent=num(livePrice ?? f.price,2);
    const c=el('dk-chg'); c.textContent = chg==null?'':`${chg>0?'+':''}${num(chg)} (${f.change_pct>0?'+':''}${f.change_pct}%)`; c.className=chg>0?'up':chg<0?'down':'flat';
    el('dk-headline').textContent=f.headline;
    el('dk-needle').style.left=Math.max(2,Math.min(98,50+b.score/2))+'%';
    el('dk-mood').textContent=`${b.label} (${b.score>0?'+':''}${b.score})`;
    el('dk-act').className='act '+a.verdict;
    el('dk-act').innerHTML=`<div class="act-t">${esc(a.title)}</div><ul>${a.why.map(w=>`<li>${esc(w)}</li>`).join('')}</ul>`;
    el('dk-story').innerHTML=f.story.map(s=>`<li>${esc(s)}</li>`).join('');
    const st=f.structure;
    el('dk-struct').innerHTML=st.rows.map(x=>{ const side=x.trend==='up'?'up':x.trend==='down'?'down':'flat';
      return `<div class="scn ${side}"><b>${esc(x.tf)}: ${esc(x.label)}</b><span>${esc(x.text)}</span></div>`; }).join('')
      + `<div class="dk-time">${esc(st.summary)}</div>`;
    const cd=f.candle;
    el('dk-factors').innerHTML=[{name:'Pichli candle', side:cd.side, text:`${cd.name} — ${cd.text}`}, ...f.factors]
      .map(x=>`<div class="fx"><s class="${x.side}">${arrow(x.side)}</s><em>${esc(x.name)}</em><span>${esc(x.text)}</span></div>`).join('');
    el('dk-scn').innerHTML=f.scenarios.map(s=>`<div class="scn ${s.side}"><b>${esc(s.when)}</b><span>${esc(s.then)}</span></div>`).join('') || '<span class="dk-time">Abhi koi scenario nahi.</span>';
    paintLadder();
  }

  async function loadDecoder(){
    if(!chartSym || decodeBusy) return;
    decodeBusy=true;
    const sym=chartSym, tf=chartTf;
    try{
      const j=await api(`/api/decode/${sym}?interval=${tf}`);
      if(sym===chartSym && tf===chartTf){ facts=j.facts; render(facts); }
    }catch(e){ el('dk-headline').textContent=e.message; }
    finally{ decodeBusy=false; }
  }

  async function askAI(question){
    const out=el('ai-out'), btn=el('ai-btn'), sym=chartSym;
    btn.disabled=true; out.className='ai-out'; out.textContent='AI chart padh raha hai…';
    try{ const j=await api(`/api/ai/${sym}`,{question, interval:chartTf}); if(sym===chartSym) out.textContent=j.text; }
    catch(e){ out.className='ai-out err'; out.textContent=e.message; }
    finally{ btn.disabled=false; }
  }
  el('ai-form').onsubmit=e=>{ e.preventDefault(); askAI(el('ai-q').value.trim()); };

  // called by the page whenever a chart is (re)loaded
  window.onChartLoaded = key => {
    if(key!==aiShownFor){ aiShownFor=key; livePrice=null; facts=null; el('ai-out').className='ai-out'; el('ai-out').textContent='“AI se samjho” dabao ya apna sawaal likho.'; }
    loadDecoder();
  };

  setInterval(tick, 1000);
  setInterval(()=>{ if(visible()) loadDecoder(); }, 5000);
})();
