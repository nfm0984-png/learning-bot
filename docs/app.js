(function(){
  let D=null; const F={src:'all',ver:'all',sport:'all',state:'all'};
  const $=s=>document.querySelector(s);
  const esc=s=>String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const money=n=>n==null?'—':(n<0?'-$':'+$')+Math.abs(n).toFixed(2);
  const cls=n=>n==null?'':(n>0?'g':(n<0?'r':''));
  const c=p=>p==null?'—':Math.round(p*100)+'¢';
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

  function stat(l,v,s,k){return `<div class="stat"><div class="l">${l}</div><div class="v ${k||''}">${v}</div><div class="s">${s||''}</div></div>`}

  function render(){
    $('#updated').textContent='Data built '+D.generatedPt;
    renderPick(); renderCappers(); renderLearner(); renderLive(); renderControls();
  }

  function trialCard(){
    const T=D.trial; if(!T) return `<div class="card"><h2>48-hour trial</h2><p class="muted">Starts on the first collector run.</p></div>`;
    return `<div class="card"><h2>48-hour trial · <span class="t">${esc(T.status)}</span></h2>
      <div class="muted small">Started ${esc(T.startPt)} · ends ${esc(T.endPt)} · ${T.hoursIn}h in</div>
      <h3>Graduation meter · ${T.passed}/${T.total} pass marks met</h3>
      <div class="meter"><div style="width:${T.meterPct}%"></div></div>
      <div class="muted small" style="margin-top:4px">Half time elapsed, half pass marks. It never goes live by itself: passing only unlocks your approval.</div>
      <ul class="checks">${T.checks.map(x=>`<li><span>${x.ok?'✅':'⬜'} ${esc(x.name)}</span><b class="${x.ok?'g':''}">${esc(x.value)}</b></li>`).join('')}</ul>
      <div class="small muted" style="margin-top:8px">Trial counts only real-time paper trades that map to Kalshi. Backfilled history and Polymarket-only picks train the learner but never count here.</div></div>`;
  }

  function renderPick(){
    const B=D.book,T=D.trial||{};
    const trades=D.trades;
    const opts=(arr)=>['all',...arr].map(v=>`<option value="${esc(v)}">${v==='all'?'All':esc(v)}</option>`).join('');
    const vers=[...new Set(trades.map(t=>'v'+t.version))], sports=[...new Set(trades.map(t=>t.league))];
    let rows=trades.filter(t=>(F.src==='all'||t.srcs.includes(F.src))&&(F.ver==='all'||('v'+t.version)===F.ver)&&(F.sport==='all'||t.league===F.sport)
      &&(F.state==='all'||(F.state==='open'&&t.filled&&!t.result)||(F.state==='settled'&&t.result)||(F.state==='miss'&&!t.filled)));
    const wr=B.settled?Math.round(100*B.w/B.settled):null;
    $('#tab-pick').innerHTML=`
      <div class="stats">
        ${stat('Paper P&L',money(B.pnl),'flat $'+D.stake.toFixed(2)+' · after Kalshi fees',cls(B.pnl))}
        ${stat('Record',B.w+'–'+B.l,wr==null?'no settled trades yet':wr+'% win rate')}
        ${stat('Open',B.open,'filled, waiting on result')}
        ${stat('Fill rate',B.attempts?Math.round(100*B.fills/B.attempts)+'%':'—',B.fills+' fills · '+B.misses+' misses')}
        ${stat('Rules',D.config&&('v'+D.config.version)||'—','learner version in use')}
      </div>
      ${trialCard()}
      <div class="card"><h2>Pick Trading paper trades</h2>
        <div class="filters">
          <select id="f-src">${['all','kalshi_scanner','polymarket_scanner'].map(v=>`<option value="${v}">${v==='all'?'Both scanners':srcName(v)}</option>`).join('')}</select>
          <select id="f-ver">${opts(vers)}</select>
          <select id="f-sport">${opts(sports)}</select>
          <select id="f-state"><option value="all">All</option><option value="open">Open</option><option value="settled">Settled</option><option value="miss">Misses</option></select>
        </div>
        <div class="scroll"><table><thead><tr><th>Signal</th><th>Pick</th><th>Source</th><th>Cappers</th><th>Why</th><th>Signal / fill</th><th>Result</th><th>P&L</th></tr></thead><tbody>
        ${rows.length?rows.map(t=>`<tr>
          <td class="small">${esc(t.tsPt)}<br><span class="muted">v${t.version}</span></td>
          <td><b>${esc(t.side)} · ${esc(t.label||'')}</b><br><span class="muted small">${esc(t.game||'')} · ${esc(t.league)} ${esc(t.kind)}</span><br><span class="muted small">${esc(t.ticker)}</span></td>
          <td class="small">${t.srcs.map(srcName).join(' + ')}<br><span class="muted">${esc(t.verdict)}</span></td>
          <td class="small">${(t.cappers||[]).map(esc).join(', ')||'—'}</td>
          <td class="small muted">${esc(t.why)}</td>
          <td class="small">${c(t.signalPrice)} → ${t.filled?'<b>'+c(t.fillPrice)+'</b>':'<span class="a">miss</span>'}<br><span class="muted">${t.filled?(t.contracts+' ct · fee $'+t.fee.toFixed(2)):esc(t.missReason||'')}</span></td>
          <td>${t.result?(t.result==='W'?'<b class="g">W</b>':'<b class="r">L</b>'):(t.filled?'<span class="muted">open</span>':'—')}</td>
          <td class="${cls(t.pnl)}">${t.pnl==null?'—':money(t.pnl)}</td></tr>`).join(''):`<tr><td colspan="8" class="muted">No paper trades yet. The first ones land when a scanner publishes a new pick that the current rules call best.</td></tr>`}
        </tbody></table></div></div>
      <div class="card"><h2>Breakdown</h2>${['bySource','bySport','byVersion','byCapper'].map(k=>`<h3>${{bySource:'By scanner',bySport:'By sport',byVersion:'By rules version',byCapper:'By capper'}[k]}</h3>${grp(D[k],k==='bySource')}`).join('')}</div>`;
    const bind=(id,key)=>{const el=$(id);el.value=F[key];el.onchange=()=>{F[key]=el.value;renderPick();};};
    bind('#f-src','src');bind('#f-ver','ver');bind('#f-sport','sport');bind('#f-state','state');
  }
  function grp(arr,src){ if(!arr||!arr.length) return '<p class="muted small">No trades yet.</p>';
    return `<div class="scroll"><table><thead><tr><th></th><th>Fills</th><th>W–L</th><th>Open</th><th>Misses</th><th>P&L</th></tr></thead><tbody>${arr.map(g=>`<tr><td>${esc(src?srcName(g.key):g.key)}</td><td>${g.n}</td><td>${g.w}–${g.l}</td><td>${g.open}</td><td>${g.miss}</td><td class="${cls(g.pnl)}">${money(g.pnl)}</td></tr>`).join('')}</tbody></table></div>`;}

  let capFilter='all';
  function renderCappers(){
    const C=D.cappers||{}; const b=(C.board||[]).filter(x=>capFilter==='all'||x.list===capFilter||(capFilter==='hot'&&x.form==='Hot')||(capFilter==='pinned'&&x.pinned));
    $('#tab-cappers').innerHTML=`<div class="stats">${stat('Copy list',(C.counts||{}).copy||0,'proven after fees','g')}${stat('Skip list',(C.counts||{}).skip||0,'losing when copied','r')}${stat('Cappers scored',(C.board||[]).length+'+','3+ settled picks shown')}${stat('Average (prior)',(C.prior==null?'—':C.prior+'%'),'small samples pulled toward this')}</div>
      <div class="card"><h2>Ranked capper board · both feeds</h2>
      <p class="muted small">Score = copy ROI at the Kalshi price (longshot wins capped at +300%), shrunk toward the average (k=15). Cappers with 15+ settled picks rank first, so a 3–0 can't top a proven record. Copy: 15+ picks and score ≥ +5%. Skip: 15+ and ≤ −5%. Form compares the last 7 days / 20 picks to the long-run record. Updated ${esc(C.updatedPt||'')}.</p>
      <div class="filters"><select id="f-cap"><option value="all">All</option><option value="copy">Copy</option><option value="watch">Watch</option><option value="skip">Skip</option><option value="hot">Hot</option><option value="pinned">Pinned</option></select></div>
      <div class="scroll"><table><thead><tr><th>#</th><th>Capper</th><th>List</th><th>Form</th><th>Score</th><th>W–L</th><th>Win %</th><th>Copy ROI</th><th>Recent ROI</th></tr></thead><tbody>
      ${b.slice(0,300).map(x=>`<tr><td>${x.rank}</td><td><b>${esc(x.name)}</b>${x.pinned?' <span class="tag">📌 pinned</span>':''}${x.note?`<div class="muted small">${esc(x.note)}</div>`:''}</td><td><span class="tag ${x.list}">${x.list}</span></td><td>${x.form!=='—'?`<span class="tag ${x.form}">${x.form}</span>`:'<span class="muted">—</span>'}</td><td class="${cls(x.score)}">${x.score>0?'+':''}${x.score}%</td><td>${x.w}–${x.l}</td><td>${x.wr??'—'}%</td><td class="${cls(x.roi)}">${x.roi}%</td><td class="${cls(x.recentRoi)}">${x.recentRoi==null?'—':x.recentRoi+'%'}</td></tr>`).join('')}
      </tbody></table></div></div>`;
    const el=$('#f-cap');el.value=capFilter;el.onchange=()=>{capFilter=el.value;renderCappers();};
  }

  function mrow(name,m){ if(!m) return ''; return `<tr><td>${name}</td><td>${m.trade_count}</td><td>${m.wins}–${m.losses}</td><td>${m.win_rate??'—'}%</td><td class="${cls(m.net_pnl)}">${money(m.net_pnl)}</td><td>${m.max_drawdown_pct}%</td></tr>`;}
  function renderLearner(){
    const K=D.config||{},P=K.params||{},M=K.metrics||{};
    const p=(k,v)=>`<div>${k}</div><div>${esc(Array.isArray(v)?v.join(', ')||'none':(v==null?'off':v))}</div>`;
    $('#tab-learner').innerHTML=`<div class="stats">${stat('Rules version','v'+(K.version||1),esc(K.updated_at_pt||''))}${stat('Promotion bar',esc(K.bar||''),K.bar==='week-one loose'?'normal bar returns '+esc(K.loose_bar_ends_pt||''):'')}${stat('Last learn',esc((K.last_run_pt||'').replace(/, \d{4},/,',')),'hourly at :40')}${stat('History',D.counts.settled+' settled','of '+D.counts.total+' picks')}</div>
      <div class="card"><h2>Current rules · v${K.version}</h2><p class="muted small" style="margin-bottom:8px">${esc(K.reason||'')}</p><div class="kv">
        ${p('Scanners',(P.sources||[]).map(srcName))}${p('Kalshi Scanner verdicts',P.kalshi_verdicts)}${p('Polymarket: Golden only',P.poly_require_golden?'yes':'no')}${p('Polymarket: on public slate only',P.poly_slate_only?'yes':'no')}${p('Polymarket: min backers',P.poly_min_backers)}
        ${p('Price band',c(P.min_price)+' – '+c(P.max_price))}${p('Market types',P.kinds)}${p('Min best-capper score',P.min_cap_score==null?'off':(P.min_cap_score*100).toFixed(0)+'%')}${p('Needs a copy-list backer',P.require_copy_backer?'yes':'no')}${p('Skip if top backer is on skip list',P.exclude_skip_top?'yes':'no')}${p('Min stake vs usual',P.min_stake_ratio?P.min_stake_ratio+'×':'off')}${p('Max hours before start',P.max_hours_before)}${p('Blocked leagues',P.blocked_leagues)}
        ${p('Fixed (never learned)','$'+D.stake+' paper stake · fill ≤ signal + 2¢ and ≤ max pay · one trade per ticker+side+day · no combos, no props')}
      </div>
      <h3>Replay of current rules (last 14 days; tune = oldest 70%, unseen = newest 30%)</h3>
      <div class="scroll"><table><thead><tr><th></th><th>Trades</th><th>W–L</th><th>Win %</th><th>P&L</th><th>Drawdown</th></tr></thead><tbody>${mrow('Tune',M.train)}${mrow('Unseen',M.val)}${mrow('Overall',M.overall)}</tbody></table></div>
      <p class="muted small">Replay uses backfilled history with estimated fills (signal + 1¢) where no live ask was saved, plus observed asks for picks collected live.</p></div>
      <div class="card"><h2>Version history</h2><div class="scroll"><table><thead><tr><th>Version</th><th>When</th><th>Change</th><th>Why</th><th>Bar</th></tr></thead><tbody>
      ${(D.versions||[]).map(v=>`<tr><td><b>v${v.version}</b></td><td class="small">${esc(v.t_pt)}</td><td class="small">${esc(v.change)}</td><td class="small muted">${esc(v.reason)}</td><td class="small">${esc(v.bar)}</td></tr>`).join('')}
      </tbody></table></div></div>
      <div class="card"><h2>Hourly runs</h2><div class="scroll"><table><thead><tr><th>When</th><th>Rows</th><th>Candidates</th><th>Outcome</th></tr></thead><tbody>
      ${(D.runs||[]).map(r=>`<tr><td class="small">${esc(r.t_pt)}</td><td class="small">${r.settledMapped} graded Kalshi-mapped · ${r.trainingOnlySettled} training-only</td><td>${r.candidates}</td><td class="small muted">${esc(r.note)}</td></tr>`).join('')}
      </tbody></table></div></div>`;
  }

  function renderLive(){
    $('#tab-live').innerHTML=`<div class="card lock"><div class="big">🔒</div><h2>Live trading is locked</h2>
      <p class="muted">Waiting for Noel's approval. This bot has no Kalshi key and no order code. Live only unlocks after the 48-hour Pick Trading trial passes <b>and</b> you say go.</p>
      <p class="muted small" style="margin-top:10px">Trial status: ${esc(D.trial?D.trial.status:'not started')}</p></div>`;
  }

  function renderControls(){
    const K=D.controls,S=D.status||{},cnt=D.counts,sd=D.seed||{};
    const row=(k,v)=>`<div>${k}</div><div>${v}</div>`;
    const job=(n,j)=>j?`${esc(j.lastRun||'')} ${j.ok===false?'<span class="r">(errors: '+esc((j.errors||[]).join('; '))+')</span>':'<span class="g">ok</span>'}`:'<span class="muted">not run yet</span>';
    $('#tab-controls').innerHTML=`<div class="card"><h2>Status</h2><div class="kv">
      ${row('Mode','<b class="a">'+esc(K.mode)+'</b>')}${row('Live trading',esc(K.liveTrading))}${row('Kalshi key',esc(K.kalshiKey))}${row('Order placement',esc(K.orderPlacement))}
      ${row('Paper stake','$'+K.paperStake.toFixed(2)+' flat')}${row('Cap / daily stop','Not used on paper. Set when you approve live.')}
      ${row('Collector ('+esc(K.schedule.collector)+')',job('c',S.collector))}${row('Grader ('+esc(K.schedule.grader)+')',job('g',S.grader))}${row('Learner ('+esc(K.schedule.learner)+')',job('l',S.learner))}
      ${row('Picks stored',`${cnt.total} (${cnt.backfilled} backfilled, ${cnt.live} live)`)}${row('By scanner',`${cnt.kalshiScanner} Kalshi Scanner · ${cnt.polymarketScanner} Polymarket Scanner`)}
      ${row('Training-only (no Kalshi market)',`${cnt.trainingOnly} picks, ${cnt.trainingOnlySettled} graded. Train capper scores only; never traded or counted in the trial.`)}
      ${row('Seeded',`${esc(sd.seededAt||'')} from the scanners' git history`)}
    </div></div>`;
  }
  load();
})();
