(function(){
  let D=null; const F={src:'all',ver:'all',sport:'all',state:'all'}; let capFeed='kalshi_scanner', lrnFeed='kalshi_scanner', stFeed='kalshi_scanner';
  const $=s=>document.querySelector(s);
  const esc=s=>String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const money=n=>n==null?'—':(n<0?'-$':'+$')+Math.abs(n).toFixed(2);
  const cls=n=>n==null?'':(n>0?'g':(n<0?'r':''));
  const c=p=>p==null?'—':Math.round(p*100)+'¢';
  const feedTag=f=>`<span class="tag feed-${f==='kalshi_scanner'?'k':'p'}">${f==='kalshi_scanner'?'Kalshi Scanner':'Polymarket Scanner'}</span>`;
  const FEEDS=['kalshi_scanner','polymarket_scanner'];
  const srcName=s=>s==='kalshi_scanner'?'Kalshi Scanner':'Polymarket Scanner';
  const ptTime=ts=>ts?new Date(ts*1000).toLocaleString('en-US',{timeZone:'America/Los_Angeles',month:'short',day:'numeric',hour:'numeric',minute:'2-digit'})+' PT':'';

  document.querySelectorAll('.tabs button').forEach(b=>b.onclick=()=>{
    document.querySelectorAll('.tabs button').forEach(x=>x.classList.toggle('on',x===b));
    document.querySelectorAll('.panel').forEach(p=>p.hidden=p.id!=='tab-'+b.dataset.tab);
    try{localStorage.setItem('lb-tab',b.dataset.tab)}catch(e){}
  });
  try{const t=localStorage.getItem('lb-tab');if(t){const b=document.querySelector(`.tabs button[data-tab="${t}"]`);b&&b.click();}}catch(e){}

  async function load(){
    try{
      const r=await fetch('data.json?t='+Date.now(),{cache:'no-store'});
      if(!r.ok) throw new Error('HTTP '+r.status);
      D=await r.json(); $('#err').hidden=true; render();
    }catch(e){ $('#err').hidden=false; $('#err').textContent='Could not load data: '+e.message; }
  }
  $('#refresh').onclick=load;
  setInterval(load,60000);

  function wireScreen(){document.querySelectorAll('#scr-toggle button').forEach(x=>x.onclick=()=>{scrFeed=x.dataset.f;renderPick();wireScreen();});}
  function stat(l,v,s,k){return `<div class="stat"><div class="l">${l}</div><div class="v ${k||''}">${v}</div><div class="s">${s||''}</div></div>`}

  function render(){
    $('#updated').textContent='Data built '+D.generatedPt;
    renderPick(); renderCappers(); renderLearner(); renderStrategies(); renderLive(); renderControls(); wireScreen();
  }

  function splitTable(by,title){
    const row=(name,x)=>`<tr><td>${name}</td><td>${x.w}–${x.l}</td><td>${x.winRate==null?'—':x.winRate+'%'}</td><td class="${cls(x.pnl)}">${money(x.pnl)}</td><td>${x.fills}</td><td>${x.open}</td><td>${x.misses}</td><td>${x.fillRate==null?'—':Math.round(x.fillRate)+'%'}</td><td>${x.avgSlip==null?'—':x.avgSlip+'¢'}</td></tr>`;
    if(!by) return '';
    return `<h3>${title}</h3><div class="scroll"><table><thead><tr><th>Feed</th><th>W–L</th><th>Win %</th><th>P&L</th><th>Fills</th><th>Open</th><th>Misses</th><th>Fill rate</th><th>Avg slip</th></tr></thead><tbody>${FEEDS.map(f=>row(feedTag(f),by[f])).join('')}${row('<b>Combined</b>',by.combined)}</tbody></table></div>`;
  }

  function trialCard(){
    const T=D.trial; if(!T) return `<div class="card"><h2>48-hour trial</h2><p class="muted">Starts on the first collector run.</p></div>`;
    return `<div class="card"><h2>48-hour trial · <span class="t">${esc(T.status)}</span></h2>
      <div class="muted small">Started ${esc(T.startPt)} · ends ${esc(T.endPt)} · ${T.hoursIn}h in</div>
      <h3>Graduation meter · ${T.passed}/${T.total} pass marks met</h3>
      <div class="meter"><div style="width:${T.meterPct}%"></div></div>
      <div class="muted small" style="margin-top:4px">Half time elapsed, half pass marks. It never goes live by itself: passing only unlocks your approval.</div>
      <ul class="checks">${T.checks.map(x=>`<li><span>${x.ok?'✅':'⬜'} ${esc(x.name)}</span><b class="${x.ok?'g':''}">${esc(x.value)}</b></li>`).join('')}</ul>
      ${splitTable(T.byFeed,'Trial record by feed (combined total is what the pass marks judge)')}
      <div class="small muted" style="margin-top:8px">The pass marks above are judged on the <b>combined</b> paper book; the split below is for information. Trial counts only real-time paper trades placed since the fresh start (Dec 4, 8:15 AM PT) that map to Kalshi. Polymarket-only picks train the Polymarket learner but never count here.</div></div>`;
  }

  function freshBanner(){
    const FS=D.freshStart; if(!FS) return '';
    return `<div class="card" style="border-left:4px solid #10B981"><h2>Fresh start since ${esc(FS.pt.replace(', 2026',''))}</h2><p class="muted small">Both feeds restarted from scratch: v1 default rules, empty capper boards, empty paper record, and a new 48-hour trial clock. Each feed learns only from picks it screens from its own feed from then on. No seed history and no cross-feed lookups. Still paper only, with no Kalshi key.</p></div>`;
  }
  let scrFeed='kalshi_scanner';
  function screenCard(){
    const S=(D.screening||{}).feeds||{}; const X=S[scrFeed]||{screened:0,passed:0,skipped:0,reasons:[],entries:[]};
    const tg=`<div class="filters" id="scr-toggle">${FEEDS.map(f=>`<button data-f="${f}" class="${f===scrFeed?'on':''}">${esc(srcName(f))} (${(S[f]||{}).screened||0})</button>`).join('')}</div>`;
    return `<div class="card"><h2>Pre-screening log · ${feedTag(scrFeed)}</h2>
      <p class="muted small">Every pick this feed published since the fresh start, checked against this feed's own current rules. Passed picks become $${D.stake.toFixed(0)} paper trades if the live ask is within the fill limit.</p>${tg}
      <div class="stats">${stat('Screened',X.screened,'picks seen')}${stat('Passed',X.passed,'sent to paper','g')}${stat('Skipped',X.skipped,'with reason','r')}</div>
      ${X.reasons&&X.reasons.length?`<h3>Top skip reasons</h3><div class="scroll"><table><tbody>${X.reasons.map(r=>`<tr><td>${esc(r.reason)}</td><td>${r.n}</td></tr>`).join('')}</tbody></table></div>`:''}
      <h3>Latest picks screened</h3><div class="scroll"><table><thead><tr><th>When</th><th>Pick</th><th>Price</th><th>Verdict</th><th>Result</th><th>Reason</th></tr></thead><tbody>
      ${(X.entries||[]).length?X.entries.slice(0,60).map(e=>`<tr><td class="small">${esc((e.tsPt||'').replace(', 2026',''))}</td><td>${esc(e.label||'')}<div class="muted small">${esc(e.game||'')}</div></td><td>${c(e.price)}</td><td class="small">${esc(e.verdict||'')}</td><td>${e.pass?'<span class="g">passed</span>'+(e.filled===false?' <span class="muted small">(no fill)</span>':''):'<span class="r">skipped</span>'}</td><td class="small muted">${esc(e.reason||'')}</td></tr>`).join(''):'<tr><td colspan="6" class="muted">No picks screened on this feed yet.</td></tr>'}
      </tbody></table></div></div>`;
  }

  function renderPick(){
    const B=D.book,T=D.trial||{};
    const trades=D.trades;
    const opts=(arr)=>['all',...arr].map(v=>`<option value="${esc(v)}">${v==='all'?'All':esc(v)}</option>`).join('');
    const vers=[...new Set(trades.map(t=>srcName(t.feed)+' v'+t.version))], sports=[...new Set(trades.map(t=>t.league))];
    let rows=trades.filter(t=>(F.src==='all'||t.feed===F.src)&&(F.ver==='all'||(srcName(t.feed)+' v'+t.version)===F.ver)&&(F.sport==='all'||t.league===F.sport)
      &&(F.state==='all'||(F.state==='open'&&t.filled&&!t.result)||(F.state==='settled'&&t.result)||(F.state==='miss'&&!t.filled)));
    const wr=B.settled?Math.round(100*B.w/B.settled):null;
    $('#tab-pick').innerHTML=`
      <div class="stats">
        ${stat('Paper P&L',money(B.pnl),'flat $'+D.stake.toFixed(2)+' · after Kalshi fees',cls(B.pnl))}
        ${stat('Record',B.w+'–'+B.l,wr==null?'no settled trades yet':wr+'% win rate')}
        ${stat('Open',B.open,'filled, waiting on result')}
        ${stat('Fill rate',B.attempts?Math.round(100*B.fills/B.attempts)+'%':'—',B.fills+' fills · '+B.misses+' misses')}
        ${stat('Rules',D.config?FEEDS.map(f=>'v'+D.config.feeds[f].version).join(' / '):'—','Kalshi Scanner / Polymarket Scanner')}
      </div>
      ${freshBanner()}
      ${trialCard()}
      ${screenCard()}
      <div class="card"><h2>Paper record by feed</h2><p class="muted small">Two separate feeds, never merged. If both scanners pick the same ticker and side, that is two separate $4 paper trades, each tagged with its own feed. Since the fresh start, Dec 4, 8:15 AM PT.</p>${splitTable(D.byFeed,'')}</div>
      <div class="card"><h2>Pick Trading paper trades</h2>
        <div class="filters">
          <select id="f-src">${['all','kalshi_scanner','polymarket_scanner'].map(v=>`<option value="${v}">${v==='all'?'Both feeds':srcName(v)}</option>`).join('')}</select>
          <select id="f-ver">${opts(vers)}</select>
          <select id="f-sport">${opts(sports)}</select>
          <select id="f-state"><option value="all">All</option><option value="open">Open</option><option value="settled">Settled</option><option value="miss">Misses</option></select>
        </div>
        <div class="scroll"><table><thead><tr><th>Signal</th><th>Pick</th><th>Feed</th><th>Cappers</th><th>Why</th><th>Signal / fill</th><th>Result</th><th>P&L</th></tr></thead><tbody>
        ${rows.length?rows.map(t=>`<tr>
          <td class="small">${esc(t.tsPt)}<br><span class="muted">${t.feed==='kalshi_scanner'?'Kalshi':'Polymarket'} v${t.version}</span></td>
          <td><b>${esc(t.side)} · ${esc(t.label||'')}</b><br><span class="muted small">${esc(t.game||'')} · ${esc(t.league)} ${esc(t.kind)}</span><br><span class="muted small">${esc(t.ticker)}</span></td>
          <td class="small">${feedTag(t.feed)}<br><span class="muted">${esc(t.verdict)}</span></td>
          <td class="small">${(t.cappers||[]).map(esc).join(', ')||'—'}</td>
          <td class="small muted">${esc(t.why)}</td>
          <td class="small">${c(t.signalPrice)} → ${t.filled?'<b>'+c(t.fillPrice)+'</b>':'<span class="a">miss</span>'}<br><span class="muted">${t.filled?(t.contracts+' ct · fee $'+t.fee.toFixed(2)):esc(t.missReason||'')}</span></td>
          <td>${t.result?(t.result==='W'?'<b class="g">W</b>':'<b class="r">L</b>'):(t.filled?'<span class="muted">open</span>':'—')}</td>
          <td class="${cls(t.pnl)}">${t.pnl==null?'—':money(t.pnl)}</td></tr>`).join(''):`<tr><td colspan="8" class="muted">No paper trades yet. The first ones land when a scanner publishes a new pick that the current rules call best.</td></tr>`}
        </tbody></table></div></div>
      <div class="card"><h2>Breakdown</h2>${['bySource','bySport','byVersion','byCapper'].map(k=>`<h3>${{bySource:'By feed',bySport:'By feed and sport',byVersion:'By feed and rules version',byCapper:'By feed and capper'}[k]}</h3>${grp(D[k],k==='bySource')}`).join('')}</div>`;
    const bind=(id,key)=>{const el=$(id);el.value=F[key];el.onchange=()=>{F[key]=el.value;renderPick();};};
    bind('#f-src','src');bind('#f-ver','ver');bind('#f-sport','sport');bind('#f-state','state');
  }
  function grp(arr,src){ if(!arr||!arr.length) return '<p class="muted small">No trades yet.</p>';
    return `<div class="scroll"><table><thead><tr><th></th><th>Fills</th><th>W–L</th><th>Open</th><th>Misses</th><th>P&L</th></tr></thead><tbody>${arr.map(g=>`<tr><td>${esc(src?srcName(g.key):g.key)}</td><td>${g.n}</td><td>${g.w}–${g.l}</td><td>${g.open}</td><td>${g.miss}</td><td class="${cls(g.pnl)}">${money(g.pnl)}</td></tr>`).join('')}</tbody></table></div>`;}

  let capFilter='all';
  function feedToggle(cur,id){return `<div class="toggle" id="${id}">${FEEDS.map(f=>`<button type="button" data-f="${f}" class="${f===cur?'on':''}">${srcName(f)}</button>`).join('')}</div>`;}
  function renderCappers(){
    const CF=((D.cappers||{}).feeds||{})[capFeed]||{board:[],counts:{}}; const C=D.cappers||{};
    const b=(CF.board||[]).filter(x=>capFilter==='all'||x.list===capFilter||(capFilter==='hot'&&x.form==='Hot')||(capFilter==='pinned'&&x.pinned));
    const other=FEEDS.filter(f=>f!==capFeed)[0], OC=((D.cappers||{}).feeds||{})[other]||{};
    const how=capFeed==='kalshi_scanner'
      ?'Scored <b>only on Kalshi Scanner picks</b> and how they settled. The Kalshi Scanner does not list wallets, and since the fresh start nothing is looked up from the Polymarket Scanner, so this board stays empty. The Kalshi learner filters on Kalshi-feed fields instead (verdict, agree count, price, market type, league, timing).'
      :'Scored <b>only on Polymarket Scanner picks</b> (including training-only picks with no Kalshi market) first seen since the fresh start, Dec 4, 8:15 AM PT, and how they settled. No Kalshi Scanner results and no older history are used here.';
    $('#tab-cappers').innerHTML=`${feedToggle(capFeed,'cap-toggle')}<div class="stats">${stat('Copy list',(CF.counts||{}).copy||0,'proven after fees','g')}${stat('Skip list',(CF.counts||{}).skip||0,'losing when copied','r')}${stat('Cappers scored',CF.scored==null?(CF.board||[]).length:CF.scored,'3+ settled picks on this feed')}${stat('Average (prior)',(CF.prior_pct==null?'—':CF.prior_pct+'%'),'small samples pulled toward this')}</div>
      <div class="card"><h2>${feedTag(capFeed)} capper board</h2>
      <p class="muted small" style="margin-bottom:6px">${how}</p>
      <p class="muted small">Score = copy ROI at the Kalshi price (longshot wins capped at +300%), shrunk toward this feed's average (k=15). Cappers with 15+ settled picks rank first, so a 3–0 can't top a proven record. Copy: 15+ picks and score ≥ +5%. Skip: 15+ and ≤ −5%. Form compares the last 7 days / 20 picks to the long-run record. The ${esc(srcName(other))} board has ${OC.scored==null?'—':OC.scored} cappers and is scored separately. Updated ${esc(C.updatedPt||'')}.</p>
      <div class="filters"><select id="f-cap"><option value="all">All</option><option value="copy">Copy</option><option value="watch">Watch</option><option value="skip">Skip</option><option value="hot">Hot</option><option value="pinned">Pinned</option></select></div>
      <div class="scroll"><table><thead><tr><th>#</th><th>Capper</th><th>Feed</th><th>List</th><th>Form</th><th>Score</th><th>W–L</th><th>Win %</th><th>Copy ROI</th><th>Recent ROI</th></tr></thead><tbody>
      ${b.length?b.slice(0,300).map(x=>`<tr><td>${x.rank}</td><td><b>${esc(x.name)}</b>${x.pinned?' <span class="tag">📌 pinned</span>':''}${x.note?`<div class="muted small">${esc(x.note)}</div>`:''}</td><td>${feedTag(x.feed||capFeed)}</td><td><span class="tag ${x.list}">${x.list}</span></td><td>${x.form!=='—'?`<span class="tag ${x.form}">${x.form}</span>`:'<span class="muted">—</span>'}</td><td class="${cls(x.score)}">${x.score>0?'+':''}${x.score}%</td><td>${x.w}–${x.l}</td><td>${x.wr??'—'}%</td><td class="${cls(x.roi)}">${x.roi}%</td><td class="${cls(x.recentRoi)}">${x.recentRoi==null?'—':x.recentRoi+'%'}</td></tr>`).join(''):'<tr><td colspan="10" class="muted">No cappers match yet.</td></tr>'}
      </tbody></table></div></div>`;
    const el=$('#f-cap');el.value=capFilter;el.onchange=()=>{capFilter=el.value;renderCappers();};
    document.querySelectorAll('#cap-toggle button').forEach(x=>x.onclick=()=>{capFeed=x.dataset.f;renderCappers();});
  }

  function mrow(name,m){ if(!m) return ''; return `<tr><td>${name}</td><td>${m.trade_count}</td><td>${m.wins}–${m.losses}</td><td>${m.win_rate??'—'}%</td><td class="${cls(m.net_pnl)}">${money(m.net_pnl)}</td><td>${m.max_drawdown_pct}%</td></tr>`;}
  function renderLearner(){
    const CFG=D.config||{feeds:{}}, K=CFG.feeds[lrnFeed]||{},P=K.params||{},M=K.metrics||{}, FL=(D.feedLog||{})[lrnFeed]||{versions:[],runs:[]};
    const BF=(D.counts.byFeed||{})[lrnFeed]||{};
    const p=(k,v)=>`<div>${k}</div><div>${esc(Array.isArray(v)?v.join(', ')||'none':(v==null?'off':v))}</div>`;
    const feedRules=lrnFeed==='kalshi_scanner'
      ?p('Kalshi Scanner verdicts',P.kalshi_verdicts)+p('Kalshi: min agree count',P.kalshi_min_agree||'off')
      :p('Polymarket: Golden only',P.poly_require_golden?'yes':'no')+p('Polymarket: on public slate only',P.poly_slate_only?'yes':'no')+p('Polymarket: min backers',P.poly_min_backers);
    $('#tab-learner').innerHTML=`${feedToggle(lrnFeed,'lrn-toggle')}
      <div class="stats">${FEEDS.map(f=>stat(srcName(f)+' rules','v'+((CFG.feeds[f]||{}).version||1),esc((CFG.feeds[f]||{}).updated_at_pt||''))).join('')}${stat('Promotion bar',esc(CFG.bar||''),CFG.bar==='week-one loose'?'normal bar returns '+esc(CFG.loose_bar_ends_pt||''):'')}${stat('Last learn',esc((K.last_run_pt||'').replace(/, \d{4},/,',')),'every 30 min')}${stat('History · '+srcName(lrnFeed),(BF.settled||0)+' settled','of '+(BF.total||0)+' picks on this feed')}</div>
      <p class="muted small" style="margin:0 2px 10px">Each feed has its own settings, candidate tests, promotion decision and version number. Neither feed's results train the other's rules. Both restarted at v1 on Dec 4, 8:15 AM PT and learn only from their own picks since then, so samples are small at first: promotion needs 15+ replayed trades (5+ unseen) in week one.${lrnFeed==='polymarket_scanner'&&K.preSplit?' This feed started from the settings that were in use before the split (v1–v2), now re-tested on Polymarket rows only.':''}</p>
      <div class="card"><h2>${feedTag(lrnFeed)} current rules · v${K.version}</h2><p class="muted small" style="margin-bottom:8px">${esc(K.reason||'')}</p><div class="kv">
        ${feedRules}
        ${p('Price band',c(P.min_price)+' – '+c(P.max_price))}${p('Market types',P.kinds)}${p('Min best-capper score',P.min_cap_score==null?'off':(P.min_cap_score*100).toFixed(0)+'%')}${p('Needs a copy-list backer',P.require_copy_backer?'yes':'no')}${p('Skip if top backer is on skip list',P.exclude_skip_top?'yes':'no')}${p('Min stake vs usual',P.min_stake_ratio?P.min_stake_ratio+'×':'off')}${p('Max hours before start',P.max_hours_before)}${p('Blocked leagues',P.blocked_leagues)}
        ${p('Fixed (never learned)','$'+D.stake+' paper stake · fill ≤ signal + 2¢ and ≤ max pay · one trade per feed+ticker+side+day · no combos, no props')}
      </div>
      <h3>Replay of this feed's current rules (since the fresh start; tune = oldest 70%, unseen = newest 30%)</h3>
      <div class="scroll"><table><thead><tr><th></th><th>Trades</th><th>W–L</th><th>Win %</th><th>P&L</th><th>Drawdown</th></tr></thead><tbody>${mrow('Tune',M.train)}${mrow('Unseen',M.val)}${mrow('Overall',M.overall)}</tbody></table></div>
      <p class="muted small">Replay uses only picks collected live since the fresh start, with their observed asks. Only ${esc(srcName(lrnFeed))} rows are replayed.</p></div>
      <div class="card"><h2>${esc(srcName(lrnFeed))} version history</h2><div class="scroll"><table><thead><tr><th>Version</th><th>When</th><th>Change</th><th>Why</th><th>Bar</th></tr></thead><tbody>
      ${(FL.versions||[]).map(v=>`<tr><td><b>v${v.version}</b>${v.preSplit?' <span class="tag">pre-split</span>':''}</td><td class="small">${esc(v.t_pt)}</td><td class="small">${esc(v.change)}</td><td class="small muted">${esc(v.reason)}</td><td class="small">${esc(v.bar)}</td></tr>`).join('')}
      </tbody></table></div></div>
      <div class="card"><h2>${esc(srcName(lrnFeed))} learn runs (every 30 min)</h2><div class="scroll"><table><thead><tr><th>When</th><th>Rows</th><th>Candidates</th><th>Outcome</th></tr></thead><tbody>
      ${(FL.runs||[]).map(r=>`<tr><td class="small">${esc(r.t_pt)}</td><td class="small">${r.settledMapped} graded Kalshi-mapped${r.trainingOnlySettled?' · '+r.trainingOnlySettled+' training-only':''}</td><td>${r.candidates}</td><td class="small muted">${esc(r.note)}</td></tr>`).join('')}
      </tbody></table></div></div>`;
    document.querySelectorAll('#lrn-toggle button').forEach(x=>x.onclick=()=>{lrnFeed=x.dataset.f;renderLearner();});
  }

  function renderLive(){
    $('#tab-live').innerHTML=`<div class="card lock"><div class="big">🔒</div><h2>Live trading is locked</h2>
      <p class="muted">Waiting for Noel's approval. This bot has no Kalshi key and no order code. Live only unlocks after the 48-hour Pick Trading trial passes <b>and</b> you say go.</p>
      <p class="muted small" style="margin-top:10px">Trial status: ${esc(D.trial?D.trial.status:'not started')}</p></div>`;
  }


  function renderStrategies(){
    const SD=D.strategies||{feeds:{},rules:{promotion:[],retire:[]}}, V=SD.feeds[stFeed];
    const tg=`<div class="toggle" id="st-toggle">${FEEDS.map(f=>`<button data-f="${f}" class="${f===stFeed?'on':''}">${esc(srcName(f))}</button>`).join('')}</div>`;
    let body;
    if(!V||!V.champion){ body=`<div class="card"><p class="muted">The strategy pool starts on the next learner run.</p></div>`; }
    else {
      const sc=x=>x==null?'—':(x>=0?'+':'')+(x*100).toFixed(1)+'%';
      const rec=x=>`${x.w}–${x.l}${x.open?` <span class="muted small">(+${x.open} open)</span>`:''}`;
      const fw=x=>x.fwd?`${x.fwd.wins}–${x.fwd.losses} <span class="${cls(x.fwd.net_pnl)}">${money(x.fwd.net_pnl)}</span>`:'—';
      const row=x=>`<tr><td><b>${esc(x.name)}</b><div class="muted small">${esc(x.rules)}</div></td><td>${esc(x.origin)}</td><td>${rec(x)}</td><td class="${cls(x.pnl)}">${money(x.pnl)}</td><td>${sc(x.shrunk)}</td><td>${x.valN}</td><td>${fw(x)}</td></tr>`;
      const head='<thead><tr><th>Strategy</th><th>Origin</th><th>Replay W–L</th><th>P&L</th><th>Score*</th><th>Unseen</th><th>Since joining</th></tr></thead>';
      const C=V.champion;
      body=`<div class="stats">${stat('Champion','v'+V.version,esc(C.name))}${stat('Shadow strategies',V.challengers.length,'paper books, never traded')}${stat('Retired',V.retired.length,'latest 30 shown')}${stat('Last run',esc((V.lastRunPt||'').replace(/, \d{4},/,',')),'every 30 min')}</div>
      <div class="card"><h2>${feedTag(stFeed)} champion · v${V.version}</h2><div class="scroll"><table>${head}<tbody>${row(C)}</tbody></table></div>
        <p class="muted small" style="margin-top:8px">The champion's rules decide this feed's paper trades. Challengers replay the same feed's picks since ${esc(D.freshStart.pt)} as shadow books ($4 stake, same fees).</p></div>
      <div class="card"><h2>Challengers being tested side by side</h2><div class="scroll"><table>${head}<tbody>${V.challengers.map(row).join('')||'<tr><td colspan="7" class="muted">none yet</td></tr>'}</tbody></table></div>
        <p class="muted small" style="margin-top:8px">*Score = average return per trade, pulled toward this feed's average so a few lucky trades can't rank high. "Since joining" counts only picks the strategy never saw before it joined.</p></div>
      <div class="card"><h2>Promotion history</h2>${V.promoted.length?`<ul class="checks">${V.promoted.map(h=>`<li><span>${esc(h.text)}</span><b class="small muted">${esc(h.t_pt)}</b></li>`).join('')}</ul>`:'<p class="muted small">No promotions yet. A challenger needs 15+ replayed trades, 5+ unseen, a shadow record since joining, and a clear lead over the champion.</p>'}</div>
      <div class="card"><h2>Retired strategies</h2>${V.retired.length?`<ul class="checks">${V.retired.slice(0,12).map(r=>`<li><span><b>${esc(r.name)}</b> <span class="muted small">${esc(r.reason)}</span></span><b class="small muted">${esc(r.retired_pt)}</b></li>`).join('')}</ul>`:'<p class="muted small">Nobody retired yet.</p>'}</div>
      <div class="card"><h2>Pool activity</h2><ul class="checks">${V.history.slice(0,15).map(h=>`<li><span class="small">${esc(h.text)}</span><b class="small muted">${esc(h.t_pt)}</b></li>`).join('')}</ul></div>
      <div class="card"><h2>Promotion rules</h2><ul class="small" style="margin-left:18px">${SD.rules.promotion.map(x=>`<li>${esc(x)}</li>`).join('')}</ul><h3>Retirement rules</h3><ul class="small" style="margin-left:18px">${SD.rules.retire.map(x=>`<li>${esc(x)}</li>`).join('')}</ul></div>`;
    }
    $('#tab-strategies').innerHTML=tg+`<p class="muted small" style="margin:0 2px 10px">Each feed grows its own pool of strategies from its own picks only. Nothing is shared between feeds, nothing here changes the scanners' picks, and everything is paper only.</p>`+body;
    document.querySelectorAll('#st-toggle button').forEach(x=>x.onclick=()=>{stFeed=x.dataset.f;renderStrategies();});
  }

  function renderControls(){
    const K=D.controls,S=D.status||{},cnt=D.counts,sd=D.seed||{};
    const row=(k,v)=>`<div>${k}</div><div>${v}</div>`;
    const job=(n,j)=>j?`${esc(j.lastRun||'')} ${j.ok===false?'<span class="r">(errors: '+esc((j.errors||[]).join('; '))+')</span>':'<span class="g">ok</span>'}`:'<span class="muted">not run yet</span>';
    $('#tab-controls').innerHTML=`<div class="card"><h2>Status</h2><div class="kv">
      ${row('Mode','<b class="a">'+esc(K.mode)+'</b>')}${row('Live trading',esc(K.liveTrading))}${row('Kalshi key',esc(K.kalshiKey))}${row('Order placement',esc(K.orderPlacement))}
      ${row('Paper stake','$'+K.paperStake.toFixed(2)+' flat')}${row('Cap / daily stop','Not used on paper. Set when you approve live.')}
      ${row('Collector ('+esc(K.schedule.collector)+')',job('c',S.collector))}${row('Grader ('+esc(K.schedule.grader)+')',job('g',S.grader))}${row('Learner ('+esc(K.schedule.learner)+')',job('l',S.learner))}
      ${row('Picks stored',`${cnt.total} (${cnt.backfilled} backfilled, ${cnt.live} live)`)}${FEEDS.map(f=>{const x=cnt.byFeed[f];return row(esc(srcName(f))+' picks',`${x.total} (${x.live} live, ${x.backfilled} backfilled) · ${x.settled} graded`);}).join('')}
      ${row('Training-only (Polymarket Scanner, no Kalshi market)',`${cnt.byFeed.polymarket_scanner.trainingOnly} picks, ${cnt.byFeed.polymarket_scanner.trainingOnlySettled} graded. Train the Polymarket board only; never traded or counted in the trial.`)}
      ${row('Seed history',sd.dropped?'Dropped at the fresh start (Dec 4, 8:15 AM PT). Encrypted backup only, never read.':`${esc(sd.seededAt||'')} from the scanners' git history`)}
    </div></div>`;
  }
  load();
})();
