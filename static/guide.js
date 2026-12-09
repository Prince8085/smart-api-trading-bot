/* Samjhao layer: glossary hovers, page guides, Desk story card, bot-health banner, per-tab explainers, animations, helper drawer.
   It only reads what the dashboard already shows (plus /api/desk_story). It never places orders or changes settings.
   Page globals used: ST, api, esc, rs, sgn, currentView, chartSym, goTab, SCHEMA, DRAFT, SAVED, PRESETS. */
(function(){
  const q=s=>document.querySelector(s), qa=s=>[...document.querySelectorAll(s)];
  const num=(v,d=0)=>v==null||isNaN(v)?'—':Number(v).toLocaleString('en-IN',{minimumFractionDigits:d,maximumFractionDigits:d});
  const G=n=>{try{return (0,eval)(n)}catch(e){return undefined}};   // read a page-level let/const by name
  const el=(tag,cls,html)=>{const e=document.createElement(tag); if(cls) e.className=cls; if(html!=null) e.innerHTML=html; return e;};

  /* ================= glossary ================= */
  const GL=[
    ['PCR','PCR (Put-Call Ratio)','Put OI ÷ Call OI. 1 se upar = put zyada, neeche = call zyada. 0.8–1.2 ke beech = market neutral.'],
    ['Delta','Delta','Spot 1 point chale to option kitna chalega. Delta 0.4 = option ₹0.40. 0.3 se kam = door ka "lottery" strike.'],
    ['Theta','Theta','Option ka roz ka time-decay. Har din option thoda sasta hota hai, expiry paas aate hi tezi se.'],
    ['IV','IV (Implied Volatility)','Market ko kitna hilne ki ummeed hai. IV badhe to option mehnga hota hai.'],
    ['OI','OI (Open Interest)','Abhi kitne contracts khule hain. Bada OI = us strike par bahut log aur liquidity.'],
    ['VWAP','VWAP','Din ka volume-weighted average price. Price upar = buyers majboot, neeche = sellers.'],
    ['Spread','Spread','Buy aur sell price ka fark. Chauda spread = fill me nuksaan.'],
    ['Reward/Risk','Reward/Risk (R)','1R = ek trade me stop par jitna khoyenge. 3R = target par stop ke nuksaan ka 3 guna kamayenge.'],
    ['Avg R','Avg R per trade','Har trade ka average R. 0 se upar = trade average me faayde me.'],
    ['Max pain','Max pain','Wo strike jahan expiry par option buyers ka sabse zyada nuksaan hota hai. Price aksar uske paas kheenchta hai (guarantee nahi).'],
    ['Support','Support (PE wall)','Neeche ka strike jahan put OI sabse zyada hai. Price yahan aksar rukta hai.'],
    ['Resistance','Resistance (CE wall)','Upar ka strike jahan call OI sabse zyada hai. Price yahan aksar atakta hai.'],
    ['Profit factor','Profit factor','Kul kamayi ÷ kul nuksaan. 1 se upar = faayde me. 1.3+ aur 30+ trades = achha sign.'],
    ['Max drawdown','Max drawdown','Peak se sabse bada giraavat. Sabse bure daur me capital kitna gira.'],
    ['Win rate','Win rate','Kitne % trade profit me band hue.'],
    ['ATM','ATM (At the money)','Spot ke sabse paas ka strike.'],
    ['Rel. vol','Rel. volume','Aaj ka volume ÷ normal volume. 2× = normal se double.'],
    ['Range/ATR','Range/ATR','Aaj ki range ÷ normal candle range. Bada = aaj zyada hilchal.'],
    ['Gap','Gap','Kal ke close aur aaj ke open ka fark.'],
    ['LTP','LTP','Last traded price: aakhri trade ka bhav.'],
    ['Score','Score','Strategy ke checks ka total (0–100). Bot sirf settings wale min score se upar trade karta hai.'],
    ['Booked','Booked','Jo trade band hokar profit/loss pakka ho gaya.'],
    ['Open P&L','Open P&L','Khule trades ka abhi ka profit/loss. Ye badalta rehta hai.'],
    ['Losses in a row','Losses in a row','Lagatar kitne trade loss me gaye. Limit paar hote hi bot aaj ke liye ruk jata hai.'],
    ['Cooldown','Cooldown','Loss ke baad itne minute naya trade nahi (revenge trade se bachne ke liye).'],
    ['Shadow book','Shadow book','Har valid signal ka paper trade, chahe bot ne asli trade liya ho ya nahi.'],
    ['Mood','Mood','Option chain (PCR) se market ka jhukav.'],
    ['15-min trend','15-min trend','Badi 15 minute ki candle ka trend. Bot iske khilaf trade nahi leta.'],
    ['Paper','Paper mode','Nakli paisa. Asli order nahi jaata.'],
    ['Noise','Noise area','Din ke open se normal hilchal ki band. Isse bahar band hone par momentum maana jata hai.'],
  ];
  const TERM=new RegExp('(?<![A-Za-z])('+GL.map(g=>g[0].replace(/[.*+?^${}()|[\]\\\/]/g,'\\$&')).sort((a,b)=>b.length-a.length).join('|')+')(?![A-Za-z])');
  const GLMAP=Object.fromEntries(GL.map(g=>[g[0],g]));
  const SEL='th,.stat .k,label,.v-tag,.panel-h h2,.kv>span,.k,.track-legend span,.field>label';

  function glossify(root){
    root.querySelectorAll(SEL).forEach(node=>{
      if(node.dataset.gl||node.closest('abbr.gl,button,select,input,textarea,.gx-drawer')) return;
      node.dataset.gl='1';
      for(const t of [...node.childNodes]){
        if(t.nodeType!==3) continue;
        const m=TERM.exec(t.nodeValue); if(!m) continue;
        const a=t.nodeValue.slice(0,m.index), b=t.nodeValue.slice(m.index+m[0].length);
        const ab=el('abbr','gl'); ab.textContent=m[0]; ab.dataset.g=m[0]; ab.tabIndex=0;
        const f=document.createDocumentFragment(); if(a) f.append(a); f.append(ab); if(b) f.append(b);
        t.replaceWith(f); break;
      }
    });
  }
  let pop;
  function showPop(ab){
    const g=GLMAP[ab.dataset.g]; if(!g) return;
    if(!pop){ pop=el('div','gx-pop'); document.body.append(pop); }
    pop.innerHTML=`<b>${esc(g[1])}</b><br>${esc(g[2])}`; pop.classList.add('on');
    const r=ab.getBoundingClientRect(), w=Math.min(280,innerWidth-16);
    pop.style.width=w+'px';
    pop.style.left=Math.max(8,Math.min(innerWidth-w-8,r.left+r.width/2-w/2))+'px';
    const h=pop.offsetHeight; pop.style.top=(r.top>h+16? r.top-h-8 : r.bottom+8)+'px';
  }
  const hidePop=()=>pop&&pop.classList.remove('on');
  document.addEventListener('mouseover',e=>{const a=e.target.closest&&e.target.closest('abbr.gl'); if(a) showPop(a);});
  document.addEventListener('mouseout',e=>{if(e.target.closest&&e.target.closest('abbr.gl')) hidePop();});
  document.addEventListener('focusin',e=>{const a=e.target.closest&&e.target.closest('abbr.gl'); if(a) showPop(a);});
  document.addEventListener('focusout',hidePop);
  document.addEventListener('click',e=>{const a=e.target.closest&&e.target.closest('abbr.gl'); if(a) showPop(a); else hidePop();});

  /* ================= page guides ================= */
  const GUIDE={
    desk:['Desk: bot ka control room',['Upar "Aaj ka haal" me dikhta hai ki price strategy ki entry lines se kitna door hai.','Neeche har index ka verdict: Wait = abhi trade nahi, CALL/PUT = strategy ne setup confirm kiya.','Score bar me notch (|) wo minimum hai jo trade ke liye chahiye.']],
    scan:['Scanner: kahan hilchal hai',['Upar search se koi bhi stock, index ya commodity dhundo.','Neeche ki tables batati hain aaj kaun upar/neeche gaya aur kiska volume zyada hai.','"+ Watch" se bot us par nazar rakhta hai, "Strikes" se best option strike dikhta hai.']],
    strikes:['Strike picker: kaunsa option lena',['Symbol aur direction (CE=upar, PE=neeche) chuno aur "Pick best strike" dabao.','Verdict me "kyun" aur break-even likha hai. Grade Achha/Theek/Risky ek nazar ka sanket hai.','Neeche ATM vs OTM vs Best table se tulna karo.']],
    agents:['Agents: bot ke helpers',['Har agent ek kaam karta hai. Hara = theek, peela = dheema ya error, laal = band.','Technical details (ms, runs) chahiye to "Technical details" dabao.','Bot band ho to sab agents laal dikhenge.']],
    chart:['Chart: price aur bot ke signal',['Candlestick chart par sirf strategy ka CALL/PUT marker aata hai. "Watch" sirf nazar rakhne ka sanket hai.','Marker par click karo: kaun si condition pass hui, kab confirm hua, sab number ke saath.','Toggles se levels aur Fib dikhao ya chhupao. Session dropdown se purana din replay hota hai.']],
    oc:['Option chain: log kahan daanv laga rahe hain',['Left me CALL, right me PUT. Bar jitni lambi, OI utna zyada.','Support/Resistance wo strike hain jahan sabse zyada OI hai.','Ye sirf jankari hai, signal strategy se aata hai.']],
    settings:['Settings: bot ke niyam',['Har setting ke neeche "ye badloge to kya hoga" ka live example hai.','Presets (Safe/Balanced/Active) ek click me kai settings badal dete hain. Neeche table me tulna hai.','Badlav "Save" dabane ke baad hi lagu hote hain. Live mode me sambhal ke badlo.']],
    journal:['Journal: trades ka hisaab',['Jo trade band hue wo yahan aate hain. Row par click karke dekho trade kyun liya gaya.','Equity curve dikhati hai paisa badha ya ghata.','Pattern box sirf data se bana hai; kam trades ho to pakka nahi kah sakte.']],
    bt:['Backtest: purane data par test',['Symbol aur din chuno aur Run dabao.','Upar ka card bataata hai result achha sign hai ya nahi.','Option prices modelled hain, asli nahi: result ko andaza maano.']],
  };
  function guideCard(view){
    const sec=q('#v-'+view); if(!sec||sec.querySelector(':scope>.gx-guide')) return;
    const g=GUIDE[view]; if(!g) return;
    const d=el('details','gx-guide',`<summary>ⓘ Ye page kaise padhein</summary><div class="gx-guide-b"><b>${esc(g[0])}</b><ol>${g[1].map(x=>`<li>${esc(x)}</li>`).join('')}</ol></div>`);
    sec.prepend(d);
  }

  /* ================= animations: count-up, rows, bars ================= */
  const NUMRE=/^([^\d\-−+.]*)([\-−+]?)([\d,]+(?:\.\d+)?)(.*)$/;
  function countUp(e){
    if(e.children.length||e._gxDone===e.textContent) return;
    const m=NUMRE.exec(e.textContent.trim()); if(!m){ e._gxDone=e.textContent; return; }
    const target=parseFloat(m[3].replace(/,/g,'')), dec=(m[3].split('.')[1]||'').length;
    if(!isFinite(target)||m[3].replace(/\D/g,'').length>9){ e._gxDone=e.textContent; return; }
    if(matchMedia('(prefers-reduced-motion:reduce)').matches){ e._gxDone=e.textContent; return; }
    const final=e.textContent, t0=performance.now(), D=700;
    const step=t=>{ const k=Math.min(1,(t-t0)/D), v=target*(1-Math.pow(1-k,3));
      e.textContent=m[1]+m[2]+v.toLocaleString('en-IN',{minimumFractionDigits:dec,maximumFractionDigits:dec})+m[4];
      if(k<1) requestAnimationFrame(step); else { e.textContent=final; e._gxDone=final; } };
    e._gxDone=final; requestAnimationFrame(step);
  }
  function animate(root){
    root.querySelectorAll('.stat .v,#pnl').forEach(countUp);
    root.querySelectorAll('#v-scan tbody tr,#v-oc tbody tr,#v-journal tbody tr,#v-bt tbody tr,#v-agents tbody tr,#v-strikes tbody tr').forEach((tr,i)=>{
      if(tr.dataset.gx) return; tr.dataset.gx='1'; tr.style.setProperty('--d',Math.min(i,24)*22+'ms'); tr.classList.add('gx-row');
    });
    root.querySelectorAll('.stat:not([data-gx])').forEach((s,i)=>{ s.dataset.gx='1'; s.style.setProperty('--d',i*60+'ms'); s.classList.add('gx-pop-in'); });
  }
  function heat(root){
    root.querySelectorAll('#sc-grid td.up,#sc-grid td.dn').forEach(td=>{
      if(td.dataset.heat) return; td.dataset.heat='1';
      const m=/([\-−+]?\d+(?:\.\d+)?)\s*%/.exec(td.textContent); if(!m) return;
      td.style.setProperty('--w',Math.min(100,Math.abs(parseFloat(m[1].replace('−','-')))/5*100)+'%'); td.classList.add('gx-heat');
    });
  }
  const SCAN_HINT={'Stocks in play':'Jinme aaj normal se zyada volume aur hilchal hai. Intraday ke liye wahi kaam ke hote hain.','Top gainers':'Aaj sabse zyada upar gaye.','Top losers':'Aaj sabse zyada neeche gaye.','Gap up':'Kal ke close se upar khule.','Gap down':'Kal ke close se neeche khule.','Near 52-week high':'Saal ke sabse unche bhav ke paas.','Near 52-week low':'Saal ke sabse neeche bhav ke paas.','Indices':'Bade index ek nazar me.','Commodities (MCX)':'Sona, chandi, crude jaise commodities.'};
  function scanHints(){
    qa('#sc-grid .panel-h h2').forEach(h=>{ const t=SCAN_HINT[h.textContent.trim()]; const p=h.closest('.panel-h'); if(t&&!p.nextElementSibling?.classList.contains('gx-hint')) p.insertAdjacentHTML('afterend',`<div class="gx-hint">${esc(t)}</div>`); });
    const input=q('#u-q'); if(input&&!q('#gx-pop-chips')){
      const c=el('div','gx-chips'); c.id='gx-pop-chips';
      ['NIFTY','BANKNIFTY','RELIANCE','HDFCBANK','TCS','GOLDM','CRUDEOIL'].forEach(n=>{const b=el('button','gx-chip'); b.textContent=n; b.onclick=()=>{input.value=n; input.dispatchEvent(new Event('input',{bubbles:true}));}; c.append(b);});
      (input.closest('.chart-bar')||input.parentElement).insertAdjacentElement('afterend',c);
    }
  }

  /* ================= bot health banner + Desk story ================= */
  let banner, lastOk=true;
  function secs(clockStr,hms){ const a=(clockStr||'').match(/(\d\d):(\d\d)(?::(\d\d))?$/), b=(hms||'').match(/(\d\d):(\d\d):(\d\d)/); if(!a||!b) return null;
    return (+a[1]*3600+ +a[2]*60+(+a[3]||0))-(+b[1]*3600+ +b[2]*60+ +b[3]); }
  function health(){
    if(!banner){ banner=el('div','gx-banner'); banner.hidden=true; q('main').prepend(banner); }
    let msg=null, kind='bad', act='';
    if(!lastOk){ msg='Server se connection toot gaya. Bot ab kaam nahi kar raha hoga.'; }
    else if(typeof ST!=='undefined'&&ST){
      if(!ST.running && ST.market_open){ msg='Bot band hai: market khula hai par signals nahi aa rahe.'; act='Start bot'; }
      else if(ST.running && ST.market_open){ const age=secs(ST.clock,ST.last_scan); if(age!=null&&age>120){ msg=`Bot chal raha hai par ${Math.round(age/60)} minute se scan nahi hua. Kuch atka hua hai.`; kind='warn'; } }
    }
    if(!msg){ banner.hidden=true; banner.classList.remove('on'); return; }
    banner.className='gx-banner on '+kind; banner.hidden=false;
    banner.innerHTML=`<span class="gx-dot"></span><span>${esc(msg)}</span>`+(act?`<button class="btn" id="gx-start">${act}</button>`:'');
    const b=q('#gx-start'); if(b) b.onclick=()=>q('#b-run').click();
  }
  async function pingServer(){ try{ const r=await fetch('/api/status',{cache:'no-store'}); lastOk=r.ok; }catch(e){ lastOk=false; } health(); }

  let story=null;
  async function loadStory(){
    if(currentView!=='desk') return;
    let j; try{ j=await api('/api/desk_story'); }catch(e){ return; }
    const host=q('#v-desk #verdicts'); if(!host) return;
    if(!story||!story.isConnected){ story=el('div','gx-story'); host.parentElement.insertBefore(story,host); }
    const syms=j.symbols||[], st=(typeof ST!=='undefined'&&ST)?ST.summary:null;
    const anySig=syms.some(s=>s.signal==='BUY_CE'||s.signal==='BUY_PE');
    const head=anySig?'Strategy ne setup confirm kiya hai: neeche verdict dekho.':'Abhi koi confirm setup nahi. Bot intezaar kar raha hai.';
    const next=(syms.find(s=>s.next_check)||{}).next_check;
    const rows=syms.map(s=>{
      const lo=s.trigger_put, hi=s.trigger_call, px=s.price;
      let pct=50, note;
      if(lo!=null&&hi!=null&&px){ pct=Math.max(0,Math.min(100,(px-lo)/(hi-lo)*100));
        if(px>=hi) note='CALL trigger ke upar: candle band hone par strategy check karegi.';
        else if(px<=lo) note='PUT trigger ke neeche: candle band hone par strategy check karegi.';
        else note=`CALL trigger tak ${num(s.to_call,0)} pt, PUT trigger tak ${num(s.to_put,0)} pt. Dono ke beech = strategy ke liye abhi entry zone nahi.`; }
      else note='Trigger abhi calculate nahi hua.';
      const why=(s.blocked||[])[0]?`<div class="gx-why">Ruka kyun: ${esc(s.blocked[0])}</div>`:'';
      return `<div class="gx-srow"><div class="gx-sh"><b>${esc(s.symbol)}</b><span class="gx-px">${px?num(px,1):'—'}</span><span class="gx-tag">15-min trend ${esc(s.htf_bias)}</span></div>
        <div class="gx-gauge" title="PUT trigger ←→ CALL trigger"><i class="gx-zone dn"></i><i class="gx-zone up"></i><b class="gx-mark" style="left:${pct}%"></b></div>
        <div class="gx-gl"><span>PUT ${lo!=null?num(lo,0):'—'}</span><span>CALL ${hi!=null?num(hi,0):'—'}</span></div>
        <div class="gx-note">${esc(note)}</div>${why}</div>`;}).join('');
    const mode=ST&&ST.paper_trading?'Paper (nakli paisa)':'LIVE (asli paisa)';
    story.innerHTML=`<div class="gx-story-h"><div><div class="gx-kicker">Aaj ka haal</div><div class="gx-head">${esc(head)}</div></div><span class="gx-modepill ${ST&&ST.paper_trading?'':'live'}">${mode}</span></div>
      <div class="gx-meta">Aaj ke trade: <b>${st?st.trades_today:'—'}</b>${next?` · Agla candle check: <b>${next}</b>`:' · Aaj ke naye entry ka window khatam (ya market band)'} · Strategy: ${esc(j.strategy)}</div>${rows||'<div class="gx-note">Watchlist khaali hai.</div>'}`;
    glossify(story);
  }

  /* ================= wrappers around existing loaders ================= */
  function wrapGlobal(name,after){
    const orig=window[name]; if(typeof orig!=='function') return;
    window[name]=async function(...a){ const r=await orig.apply(this,a); try{ await after(r); }catch(e){ console.warn('guide:',name,e); } return r; };
  }

  // option chain: plain summary, wall badges, PCR meter
  function ocDecorate(){
    const stats={}; qa('#oc-stats .stat').forEach(s=>{stats[s.querySelector('.k').textContent.trim()]=s.querySelector('.v').textContent.trim();});
    const host=q('#oc-table'); if(!host||!stats['PCR (OI)']) return;
    const pcr=parseFloat(stats['PCR (OI)']), sup=stats['Support (PE wall)'], res=stats['Resistance (CE wall)'], mp=stats['Max pain'], spot=parseFloat((stats['Spot']||'').replace(/,/g,''));
    q('#gx-oc')&&q('#gx-oc').remove();
    const lean=pcr>1.2?'put zyada: log neeche ke liye bima le rahe hain (market majboot ya sahmi, dono ho sakta hai)':pcr<0.8?'call zyada: log upar ki ummeed me hain':'put aur call lagbhag barabar: market neutral';
    const pct=Math.max(0,Math.min(100,(pcr-0.5)/1.0*100));
    const box=el('div','gx-oc',`<div class="gx-oc-t">Option chain ek line me</div>
      <div class="gx-pcr"><span>0.5</span><div class="gx-pcrbar"><i style="left:${pct}%"></i></div><span>1.5</span></div>
      <ul><li><b>PCR ${pcr}</b>: ${esc(lean)}.</li>
      <li><b>Support ${esc(sup)}</b>: neeche yahan put OI sabse zyada, price aksar yahan rukta hai.</li>
      <li><b>Resistance ${esc(res)}</b>: upar yahan call OI sabse zyada, price aksar yahan atakta hai.</li>
      <li><b>Max pain ${esc(mp)}</b>: expiry par price ka kheenchav (andaza, guarantee nahi).</li></ul>
      <div class="gx-note">Ye sirf jankari hai. Trade ka faisla strategy ke rules se hota hai.</div>`);
    box.id='gx-oc'; host.parentElement.insertBefore(box,host);
    qa('#oc-table tbody tr').forEach(tr=>{ const td=tr.children[2]; if(!td||td.querySelector('.gx-badge')) return; const k=td.textContent.trim();
      const add=(t,c)=>td.insertAdjacentHTML('beforeend',` <span class="gx-badge ${c}">${t}</span>`);
      if(tr.classList.contains('oc-atm')) add('ATM','atm'); if(k===sup) add('Support','up'); if(k===res) add('Resistance','dn'); if(k===mp) add('Max pain','mp'); });
  }

  // agents: chips, plain lines, technical toggle
  const AGENT_PLAIN={market_data:'Live prices laata hai',signals:'Strategy chalakar signal dhundta hai',risk_guardian:'Khule trade ka stop-loss har second dekhta hai',strike_selector:'Sahi option strike chunta hai (jab bulao)',scanner:'Poore market me hilchal wale stocks dhundta hai',notifier:'Alert bhejta hai',recorder:'Option ke asli prices save karta hai'};
  function agentsDecorate(){
    const tb=q('#ag-table table'); if(!tb) return;
    let ok=0,total=0;
    qa('#ag-table tbody tr').forEach(tr=>{
      const c=tr.children; if(c.length<9||tr.dataset.agx) return; tr.dataset.agx='1'; total++;
      const name=c[0].textContent.trim(), running=/running/.test(c[2].textContent), errs=parseInt(c[7].textContent)||0;
      const interval=parseFloat(c[3].textContent)||null, avg=(c[5].textContent.match(/avg ([\d.]+)/)||[])[1];
      let cls='ok', txt='Theek';
      if(!running){ cls='bad'; txt='Band'; } else if(errs){ cls='warn'; txt='Error aaya'; } else if(interval&&avg&&parseFloat(avg)>interval*1000*0.5){ cls='warn'; txt='Dheema'; }
      if(cls==='ok') ok++;
      c[2].innerHTML=`<span class="gx-chip2 ${cls}"><i></i>${txt}</span>`;
      if(AGENT_PLAIN[name]) c[0].insertAdjacentHTML('beforeend',`<div class="small muted" style="white-space:normal;font-weight:400">${esc(AGENT_PLAIN[name])}</div>`);
    });
    tb.classList.add('gx-adv');
    if(!q('#gx-ag-bar')){ const bar=el('div','gx-agbar'); bar.id='gx-ag-bar'; q('#ag-table').parentElement.insertAdjacentElement('beforebegin',bar); }
    q('#gx-ag-bar').innerHTML=`<span class="gx-agsum ${ok===total?'ok':'warn'}"><i></i>${ok} me se ${total} agent theek</span><button class="btn ghost" id="gx-adv">Technical details</button>`;
    q('#gx-adv').onclick=()=>tb.classList.toggle('gx-show');
  }

  // settings: live examples, diff, preset compare
  function eg(k){
    const D=G('DRAFT')||{}, cap=+D.capital||0, R=n=>'₹'+num(n,0);
    switch(k){
      case 'risk_per_trade_pct': return `${D[k]}% × ${R(cap)} = ek trade me stop lagne par max ${R(cap*D[k]/100)} nuksaan.`;
      case 'max_capital_per_trade_pct': return `Ek trade me premium par max ${R(cap*D[k]/100)} lagega.`;
      case 'max_daily_loss_pct': return `Din me ${R(cap*D[k]/100)} nuksaan hote hi bot aaj band.`;
      case 'daily_profit_lock_pct': return D[k]?`Din me ${R(cap*D[k]/100)} profit hote hi naye trade band, faayda surakshit.`:'Band hai: kitna bhi profit ho naye trade chalte rahenge.';
      case 'max_trades_per_day': return `Din me max ${D[k]} trade. Sabme stop lage to worst case ≈ ${R(cap*D.risk_per_trade_pct/100*D[k])} (limit ${R(cap*D.max_daily_loss_pct/100)} par ruk jaayega).`;
      case 'max_consecutive_losses': return `Lagatar ${D[k]} loss ke baad aaj ruk jayega: worst case ≈ ${R(cap*D.risk_per_trade_pct/100*D[k])}.`;
      case 'cooldown_after_loss_min': return `Loss ke baad ${D[k]} minute naya trade nahi.`;
      case 'reward_risk': return `Risk ${R(cap*D.risk_per_trade_pct/100)} hai to target par kamayi ≈ ${R(cap*D.risk_per_trade_pct/100*D[k])} (${D[k]}R).`;
      case 'min_score': return `Strategy ka score ${D[k]}/100 ya usse upar ho tabhi trade. Jyada = kam par saaf trade.`;
      case 'max_lots': return `Signal kitna bhi strong ho, ${D[k]} lot se zyada nahi.`;
      case 'scan_interval_sec': return `Bot har ${D[k]} second me check karta hai (par strategy sirf HH:00/HH:30 candle par faisla leti hai).`;
      default: return null;
    }
  }
  function settingsDecorate(){
    qa('#set-groups .field').forEach(f=>{
      const inp=f.querySelector('[data-k]'); if(!inp) return; const t=eg(inp.dataset.k); if(!t) return;
      let d=f.querySelector('.gx-eg'); if(!d){ d=el('div','gx-eg'); f.append(d); } d.textContent='Udaharan: '+t;
    });
    if(!q('#gx-presets')&&G('PRESETS')){
      const anchor=q('[data-preset]'); if(anchor){ const box=el('div','gx-presets'); box.id='gx-presets'; (anchor.closest('.preset-row')||anchor.parentElement).insertAdjacentElement('afterend',box); }
    }
    const box=q('#gx-presets'); if(box&&G('PRESETS')){
      const rows=[['min_score','Min score'],['reward_risk','Target (R)'],['risk_per_trade_pct','Risk/trade %'],['max_trades_per_day','Trades/din'],['max_consecutive_losses','Lagatar loss limit']];
      const D=G('DRAFT')||{}, match=n=>rows.every(([k])=>D[k]===PRESETS[n][k]);
      box.innerHTML=`<table><thead><tr><th></th>${['safe','balanced','active'].map(n=>`<th class="${match(n)?'cur':''}">${n[0].toUpperCase()+n.slice(1)}${match(n)?' ✓':''}</th>`).join('')}<th>Abhi (draft)</th></tr></thead><tbody>${rows.map(([k,l])=>`<tr><td>${l}</td>${['safe','balanced','active'].map(n=>`<td>${PRESETS[n][k]}</td>`).join('')}<td><b>${D[k]}</b></td></tr>`).join('')}</tbody></table><div class="gx-note">Safe = kam aur saaf trade. Active = zyada trade, zyada utaar-chadhaav.</div>`;
    }
  }
  function diffRender(){
    if(!G('SCHEMA')||!G('SAVED')) return;
    const save=q('#s-save'); if(!save) return;
    let box=q('#gx-diff'); if(!box){ box=el('div','gx-diff'); box.id='gx-diff'; save.parentElement.insertAdjacentElement('beforebegin',box); }
    const keys=Object.keys(DRAFT).filter(k=>JSON.stringify(DRAFT[k])!==JSON.stringify(SAVED[k]));
    if(!keys.length){ box.classList.remove('on'); box.innerHTML=''; return; }
    const lab=k=>(SCHEMA.find(f=>f.key===k)||{}).label||k, f=v=>Array.isArray(v)?v.join(', '):String(v);
    box.classList.add('on'); box.innerHTML=`<b>Aapne ye badla (save se pehle):</b><ul>${keys.map(k=>`<li>${esc(lab(k))}: <s>${esc(f(SAVED[k]))}</s> → <b>${esc(f(DRAFT[k]))}</b></li>`).join('')}</ul>`;
  }

  // journal: equity curve, patterns, trade panel
  async function journalDecorate(){
    const j=await api('/api/journal'+(G('jBook')?'?book='+G('jBook'):'')); const rows=j.rows||[], s=j.stats||{};
    q('#gx-jx')&&q('#gx-jx').remove();
    const host=q('#j-table'); if(!host) return;
    const box=el('div','gx-jx'); box.id='gx-jx';
    const asc=rows.slice().sort((a,b)=>String(a.entry_time).localeCompare(String(b.entry_time)));
    let eq='<div class="gx-note">Equity curve: kam se kam 2 closed trade ke baad dikhegi.</div>';
    if(asc.length>=2){ let c=0; const pts=asc.map(r=>c+=+r.net_pnl), lo=Math.min(0,...pts), hi=Math.max(0,...pts), W=520,H=120, X=i=>6+i*(W-12)/(pts.length-1), Y=v=>H-8-(v-lo)/((hi-lo)||1)*(H-16);
      const d=pts.map((v,i)=>(i?'L':'M')+X(i).toFixed(1)+' '+Y(v).toFixed(1)).join(' ');
      eq=`<svg viewBox="0 0 ${W} ${H}" class="gx-eq"><line x1="0" x2="${W}" y1="${Y(0)}" y2="${Y(0)}" class="z"/><path d="${d}" pathLength="1" class="${pts[pts.length-1]>=0?'p':'l'}"/></svg><div class="gx-note">Har bindu ek band trade ke baad ka total. Zero line ke upar = faayda.</div>`; }
    const n=rows.length; let pat;
    if(n<5) pat=`Abhi sirf ${n} closed trade hain. Pattern dikhane ke liye kam se kam 5 chahiye, tab tak koi nishkarsh nahi.`;
    else { const hr=Object.entries(s.by_hour||{}).filter(([,v])=>v.trades>=2).sort((a,b)=>b[1].net-a[1].net); const L=[];
      if(hr.length){ const b=hr[0],w=hr[hr.length-1]; L.push(`Sabse achha entry hour: ${b[0]} (${b[1].trades} trade, ${Math.round(100*b[1].wins/b[1].trades)}% jeete).`); if(hr.length>1) L.push(`Sabse kamzor hour: ${w[0]} (${w[1].trades} trade, ${Math.round(100*w[1].wins/w[1].trades)}% jeete).`); }
      pat=(L.join('<br>')||'Abhi koi saaf pattern nahi.')+`<div class="gx-note">${n} trade ka chhota sample hai: ise pakka niyam mat maanna.</div>`; }
    box.innerHTML=`<div class="gx-jgrid"><div class="panel"><div class="panel-h"><h2>Equity curve</h2></div><div class="panel-b">${eq}</div></div><div class="panel"><div class="panel-h"><h2>Patterns (sirf data se)</h2></div><div class="panel-b">${pat}</div></div></div><div id="gx-trade" class="gx-trade" hidden></div>`;
    host.insertAdjacentElement('beforebegin',box);
    const order=rows; qa('#j-table tbody tr').forEach((tr,i)=>{ const r=order[i]; if(!r) return; tr.classList.add('gx-click'); tr.title='Click: ye trade kyun liya gaya';
      tr.onclick=()=>tradePanel(r); });
  }
  function tradePanel(r){
    const p=q('#gx-trade'); if(!p) return; const ms=(ST&&ST.min_score)||80, under=(r.tradingsymbol.match(/^[A-Z]+?(?=\d{2}[A-Z]{3}\d{2})/)||[''])[0];
    p.hidden=false; p.classList.remove('in'); void p.offsetWidth; p.classList.add('in');
    p.innerHTML=`<button class="gx-x" aria-label="Band karo">×</button><h3>${esc(r.tradingsymbol)} · ${esc(r.date)} ${esc((r.entry_time||'').slice(11,16))}</h3>
      <ol class="gx-steps"><li><b>Setup:</b> ${esc(r.setup)} ne signal diya, score ${esc(r.score)} (chahiye ${ms}).</li>
      <li><b>Entry:</b> ${rs(r.entry,2)} par ${esc(r.qty)} qty (${esc(r.mode)} mode).</li>
      <li><b>Exit:</b> ${rs(r.exit,2)} par, kaaran: ${esc(r.exit_reason)}.</li>
      <li><b>Natija:</b> <span class="${r.net_pnl>0?'up':'dn'}">${sgn(+r.net_pnl)}</span> (${esc(r.r_multiple)}R).</li></ol>
      ${under?`<button class="btn ghost" id="gx-replay">Chart par us din ka replay dekho</button>`:''}
      <div class="gx-note">Ye sirf journal me record hui cheezein hain. Jo record nahi hua wo yahan nahi dikhaya.</div>`;
    p.querySelector('.gx-x').onclick=()=>{p.hidden=true};
    const b=q('#gx-replay'); if(b) b.onclick=()=>{ chartSym=under; goTab('chart'); setTimeout(()=>window.setChartSession&&setChartSession(r.date),900); };
  }

  // backtest: verdict card
  function btVerdict(){
    const r=window.__bt, out=q('#bt-out'); if(!r||!out||!out.querySelector('.stats')||q('#gx-bt')) return;
    const pf=r.profit_factor, n=r.trades; let k='warn', t='Pakka nahi kah sakte';
    if(n>=30&&pf!=null&&pf>=1.3&&r.net_pnl>0){ k='ok'; t='Achha sign (par guarantee nahi)'; } else if(pf!=null&&pf<1){ k='bad'; t='Is setting par ye strategy nuksaan me rahi'; }
    const card=el('div','gx-btcard '+k,`<div class="gx-bt-h"><span class="gx-bt-dot"></span><b>${t}</b></div>
      <p>${r.days} din me ${n} trade, ${r.win_rate}% jeete. Profit factor ${pf??'—'} (1 se upar = faayda), sabse bura giraavat ${r.max_drawdown_pct}%.</p>
      <p class="gx-note">${n<30?`Sirf ${n} trade: kam sample, natija bharose layak nahi. `:''}Option prices modelled hain, asli nahi; ise andaza maano. ${r.data_source==='simulated'?'Ye simulated data hai: sirf check karne ke liye.':''}</p>`);
    card.id='gx-bt'; out.prepend(card);
  }

  /* ================= helper drawer (page guide, glossary, AI) ================= */
  let drawer, tabNow='page';
  function buildDrawer(){
    const fab=el('button','gx-fab','<span>?</span>'); fab.id='gx-fab'; fab.title='Samjhao: is page ki madad'; fab.setAttribute('aria-label','Samjhao helper kholo');
    drawer=el('aside','gx-drawer'); drawer.id='gx-drawer'; drawer.setAttribute('aria-label','Samjhao');
    drawer.innerHTML=`<div class="gx-dh"><b>Samjhao</b><button class="gx-x" id="gx-dx" aria-label="Band karo">×</button></div>
      <div class="gx-tabs"><button data-t="page" class="on">Ye page</button><button data-t="gloss">Shabdkosh</button><button data-t="ai">AI se poochho</button></div><div class="gx-db" id="gx-db"></div>`;
    document.body.append(fab,drawer);
    fab.onclick=()=>{drawer.classList.toggle('on'); if(drawer.classList.contains('on')) drawTab();};
    q('#gx-dx').onclick=()=>drawer.classList.remove('on');
    drawer.querySelectorAll('.gx-tabs button').forEach(b=>b.onclick=()=>{tabNow=b.dataset.t; drawer.querySelectorAll('.gx-tabs button').forEach(x=>x.classList.toggle('on',x===b)); drawTab();});
  }
  function drawTab(){
    const db=q('#gx-db'); const v=currentView;
    if(tabNow==='page'){ const g=GUIDE[v]||['Ye page',['Is page ki jankari jaldi aayegi.']];
      db.innerHTML=`<h4>${esc(g[0])}</h4><ol>${g[1].map(x=>`<li>${esc(x)}</li>`).join('')}</ol><p class="gx-note">Kisi bhi dotted shabd par hover/tap karo, uska matlab dikhega.</p>`; }
    else if(tabNow==='gloss'){ db.innerHTML=`<input id="gx-gq" class="gx-in" placeholder="Shabd dhundo: PCR, delta…"><div id="gx-gl"></div>`;
      const draw=t=>{q('#gx-gl').innerHTML=GL.filter(g=>!t||(g[1]+' '+g[2]).toLowerCase().includes(t.toLowerCase())).map(g=>`<div class="gx-gli"><b>${esc(g[1])}</b><span>${esc(g[2])}</span></div>`).join('')||'<div class="gx-note">Kuch nahi mila.</div>';}; draw('');
      q('#gx-gq').oninput=e=>draw(e.target.value); }
    else { const settings=v==='settings';
      db.innerHTML=settings?`<p class="gx-note">Settings me capital jaisi nijee cheezein hoti hain, isliye AI ko nahi bhejta. Har setting ke neeche ke live udaharan dekho.</p>`:
        `<p class="gx-note">AI sirf is page ke dikhe hue numbers samjhata hai. Naya signal ya salah nahi deta. Bot ke order uske jawab ka wait nahi karte.</p>
        <div class="gx-chips">${['Abhi kya ho raha hai?','Trade kyun nahi hua?','Mujhe kya dhyan rakhna chahiye?'].map(x=>`<button class="gx-chip" data-q="${x}">${x}</button>`).join('')}</div>
        <textarea id="gx-q" class="gx-in" rows="2" placeholder="Apna sawaal likho…"></textarea><button class="btn" id="gx-ask">Samjhao</button><div id="gx-out" class="gx-out"></div>`;
      if(!settings){ db.querySelectorAll('[data-q]').forEach(b=>b.onclick=()=>{q('#gx-q').value=b.dataset.q; ask();}); q('#gx-ask').onclick=ask; } }
  }
  async function facts(v){
    const clean=o=>JSON.parse(JSON.stringify(o));
    if(v==='desk'){ const s=ST||{}; let st=[]; try{ st=(await api('/api/desk_story')).symbols; }catch(e){}
      return {bot:{running:s.running,paper:s.paper_trading,market_open:s.market_open,min_score:s.min_score},
        signals:Object.entries(s.signals||{}).map(([k,g])=>({symbol:k,signal:g.signal,score:g.score,htf_bias:g.htf_bias,blocked_by:(g.blocked_by||[]).slice(0,2)})),distance_to_trigger:st}; }
    if(v==='oc'){ const s={}; qa('#oc-stats .stat').forEach(x=>s[x.querySelector('.k').textContent.trim()]=x.querySelector('.v').textContent.trim());
      const rows=qa('#oc-table tbody tr').slice(0,40).map(tr=>[...tr.children].map(c=>c.textContent.trim().replace(/\s+/g,' ')));
      return {symbol:G('ocSym'),summary:s,chain_rows_ce_oi_ce_ltp_strike_pe_ltp_pe_oi:rows}; }
    if(v==='agents') return {agents:qa('#ag-table tbody tr').map(tr=>({name:tr.children[0].firstChild.textContent,state:tr.children[2].textContent.trim(),every:tr.children[3].textContent.trim(),errors:tr.children[7].textContent.trim()}))};
    if(v==='scan') return {tables:qa('#sc-grid .panel').slice(0,8).map(p=>({title:p.querySelector('h2').textContent,rows:qa('tbody tr',p).slice(0,5).map(tr=>[...tr.children].slice(0,4).map(c=>c.textContent.trim()).join(' | ')).join(' ; ')}))};
    if(v==='journal'){ const j=await api('/api/journal'+(G('jBook')?'?book='+G('jBook'):'')), s=j.stats||{}; return {trades:s.trades,win_rate_pct:s.win_rate,profit_factor:s.profit_factor,by_hour:Object.fromEntries(Object.entries(s.by_hour||{}).map(([k,x])=>[k,{trades:x.trades,wins:x.wins}])),by_setup:Object.fromEntries(Object.entries(s.by_setup||{}).map(([k,x])=>[k,{trades:x.trades,wins:x.wins}]))}; }
    if(v==='bt'){ const r=window.__bt; return r?{days:r.days,trades:r.trades,win_rate_pct:r.win_rate,profit_factor:r.profit_factor,avg_r:r.avg_r,return_pct:r.return_pct,max_drawdown_pct:r.max_drawdown_pct,data_source:r.data_source,warning:r.warning}:{note:'Abhi koi backtest nahi chala'}; }
    if(v==='strikes') return window.__sp||{note:'Abhi koi strike pick nahi hua'};
    if(v==='chart'){ const j=await api('/api/decode/'+chartSym+'?interval='+(G('chartTf')||'FIVE_MINUTE')); return j.facts; }
    return {note:'page'};
  }
  async function ask(){
    const out=q('#gx-out'), btn=q('#gx-ask'); out.textContent='Soch raha hai…'; out.className='gx-out busy'; btn.disabled=true;
    try{ const f=await facts(currentView); const j=await api('/api/page_explain',{page:currentView,facts:f,question:q('#gx-q').value});
      out.className='gx-out'; out.textContent=''; let i=0; const t=j.text; const iv=setInterval(()=>{ out.textContent=t.slice(0,i+=4); if(i>=t.length){ out.textContent=t; clearInterval(iv);} },16); }
    catch(e){ out.className='gx-out err'; out.textContent=e.message; }
    btn.disabled=false;
  }

  /* ================= wiring ================= */
  function install(){
    Object.keys(GUIDE).forEach(guideCard);
    buildDrawer();
    // remember backtest / strike results for the verdict card and the AI facts
    const _api=window.api; window.api=async function(p,b){ const j=await _api.call(this,p,b);
      try{ if(typeof p==='string'&&p.startsWith('/api/backtest')&&j.result) window.__bt=j.result;
           if(typeof p==='string'&&p.startsWith('/api/strikes/')&&j.selection){ const s=j.selection; window.__sp=s.best?{symbol:s.symbol,direction:s.direction,spot:s.spot,best:{contract:s.best.tradingsymbol,rr:s.best.rr,delta:s.best.delta,spread_pct:s.best.spread_pct,grade:s.best.grade_text,breakeven_spot:s.best.breakeven_spot,warnings:s.best.warnings},why:s.why_line}:{note:s.reason}; } }catch(e){}
      return j; };
    wrapGlobal('loadOC',ocDecorate); wrapGlobal('loadAgents',agentsDecorate); wrapGlobal('loadJournal',journalDecorate);
    wrapGlobal('renderSettings',settingsDecorate); wrapGlobal('markDirty',diffRender); wrapGlobal('loadScanner',()=>{scanHints();heat(document);});
    wrapGlobal('searchUni',()=>{glossify(document);});
    new MutationObserver(m=>{ clearTimeout(install.t); install.t=setTimeout(()=>{ glossify(document); animate(document); heat(document); btVerdict(); },120); }).observe(document.body,{childList:true,subtree:true});
    glossify(document); animate(document);
    pingServer(); setInterval(pingServer,5000); setInterval(health,3000);
    loadStory(); setTimeout(loadStory,2500); setInterval(loadStory,15000);
    let last=currentView; setInterval(()=>{ if(currentView!==last){ last=currentView; if(currentView==='desk') loadStory(); if(drawer.classList.contains('on')) drawTab(); } },400);
  }
  if(document.readyState==='loading') document.addEventListener('DOMContentLoaded',install); else install();
})();
