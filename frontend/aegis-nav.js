/**
 * aegis-nav.js — Aegis Protocol High-Craft Global Navigation & Command Console
 */
(function() {
  // Remember only report identifiers; source bodies stay in the server report store.
  const historyKey = 'aegis-investigation-links-v1';
  window.AegisHistory = {
    entries() {
      try { const value = JSON.parse(localStorage.getItem(historyKey) || '[]'); return Array.isArray(value) ? value.filter(row => row && /^(?:[a-f0-9-]{36}|[a-f0-9]{64})$/i.test(row.id || '')).slice(0, 50) : []; }
      catch (_) { return []; }
    },
    enabled() { try {return localStorage.getItem(historyKey+'-off')!=='1'}catch{return false} },
    enable(value) { try { localStorage.setItem(historyKey+'-off',value?'0':'1');return true }catch{return false} },
    save(rows) {try{localStorage.setItem(historyKey,JSON.stringify(rows.slice(0,50)));return true}catch{return false}},
    rememberClaim(claim) {
      if(!this.enabled())return;
      if (!/^(?:[a-f0-9-]{36}|[a-f0-9]{64})$/i.test(claim.claim_id || '')) return;
      const rows = this.entries().filter(row => row.id !== claim.claim_id);
      rows.unshift({id: claim.claim_id, kind: 'claim', query: String(claim.claim_text || claim.normalized_text || 'Claim status').slice(0, 1000), agent: 'claim_verifier', created_at: claim.created_at});
      try { localStorage.setItem(historyKey, JSON.stringify(rows.slice(0, 50))); } catch (_) {}
    },
    remember(report) {
      if(!this.enabled())return;
      const meta = report && report._meta || {};
      if (meta.history_status !== 'SAVED' || !/^[a-f0-9-]{36}$/i.test(meta.investigation_id || '')) return;
      const rows = this.entries().filter(row => row.id !== meta.investigation_id);
      rows.unshift({id: meta.investigation_id, query: String(meta.query || '').slice(0, 1000), agent: meta.agent, created_at: meta.generated_at});
      try { localStorage.setItem(historyKey, JSON.stringify(rows.slice(0, 50))); } catch (_) { /* Report export remains available. */ }
    }
  };

  // ── Global XSS Protection Helper ──
  window.escapeHtml = function(str) {
    if (str === null || str === undefined) return '';
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#039;');
  };
  window.sanitizeText = window.escapeHtml;

  window.safeEvidenceUrl = function(value) {
    if (typeof value !== 'string') return '';
    const trimmed = value.trim();
    if (!/^https?:\/\//i.test(trimmed)) return '';
    try {
      const parsed = new URL(trimmed);
      return ['http:', 'https:'].includes(parsed.protocol) && parsed.hostname &&
        !parsed.username && !parsed.password ? parsed.href : '';
    } catch (_) {
      return '';
    }
  };

  // ── Version Identity ──
  window.AEGIS_VERSION = '4.1.0';
  window.AEGIS_RELEASE_DATE = '2026-10-02';

  // ── Standardized Production Backend Base Resolution ──
  const isLocalDev = typeof window !== 'undefined' && (
    window.location.hostname === 'localhost' ||
    window.location.hostname === '127.0.0.1' ||
    window.location.hostname === '0.0.0.0'
  );
  window.AEGIS_API_BASE = window.AEGIS_API_BASE || (isLocalDev ? '' : 'https://misinformation-1ouh.onrender.com');

  // ── Standardized API Endpoint Resolver ──
  window.getAegisApiUrl = function(path) {
    if (!path) return '';
    const cleanPath = path.startsWith('/') ? path : '/' + path;
    const base = (window.AEGIS_API_BASE || '').replace(/\/+$/, '');
    return base ? `${base}${cleanPath}` : cleanPath;
  };

  // One route catalogue for the cover, reports and all standalone pages.
  const pages = {
    trending: ['trending-agent.html','Trending','Follow a topic','news viral trends coverage discovery'],
    scout: ['scout-agent.html','Scout','Research a company','equities ticker markets stock filings finance'],
    brand: ['brandshield-agent.html','BrandShield','Investigate a brand','product reviews incident counterfeit'],
    personal: ['personal-watch-agent.html','Personal Watch','Check a public statement','person profile identity speech attribution'],
    case: ['investigator-agent.html','Investigator','Prepare a claim for review','case verification'],
    research: ['research-agent.html','Source Research','Find sources for a claim','evidence citations verification'],
    submit: ['submit.html','Check a claim','','verify verification'],
    agents: ['agents.html','Agent directory','','compare all tools capabilities'],
    dashboard: ['dashboard.html','Dashboard','','history saved reports recent investigations'],
    status: ['status.html','Find a report by ID','','lookup status claim'],
    lab: ['lab.html','Research Lab','','threat simulation experiments'],
    about: ['about.html','About Aegis','','methodology how it works'],
    benchmark: ['benchmark.html','Benchmarks','','evaluation evidence'],
    changes: ['changelog.html','Changelog','','changes release notes updates'],
    home: ['index.html','Home','','new search'],
  };
  const current = location.pathname.split('/').pop().replace(/\.html$/, '') || 'index';
  const home = document.documentElement.hasAttribute('data-edition');
  const stack = '<span class="ed-stack" aria-hidden="true"><i></i><i></i><i></i></span>';
  const trigger = '<button type="button" data-agents>Agents</button>';
  const agentKeys = ['trending','scout','brand','personal','case','research'];
  function route(key) {
    const [href, name, use, terms] = pages[key];
    const here = href === current + '.html';
    const number = agentKeys.indexOf(key) + 1;
    return '<a href="'+href+'" data-terms="'+terms+'"'+(here?' aria-current="page"':'')+'>'+
      (number?'<span class="ed-no" aria-hidden="true">0'+number+'</span>':'')+
      '<span><strong>'+name+'</strong>'+(use?'<small>'+use+'</small>':'')+'</span>'+
      '<span class="ed-arrow" aria-hidden="true">'+(here?'•':'↗')+'</span></a>';
  }
  if (!home) {
    const icon = document.createElement('link');
    icon.rel = 'icon';
    icon.href = 'edition/signal.svg';
    document.head.append(icon);
    document.documentElement.dataset.section = current;
    document.body.insertAdjacentHTML('afterbegin',
      '<a href="#main-content" class="ae-skip-link">Skip to content</a>'+
      '<header class="ed-header" id="aeGlobalNav"><a href="index.html" class="ed-home"><img width="36" height="28" src="edition/signal.svg" alt="">Aegis Protocol</a>'+
      '<nav aria-label="Main">'+trigger+'<a href="dashboard.html">History</a><a href="submit.html">Check a claim ↗</a></nav></header>');
  }

  const map = document.createElement('dialog');
  map.id = 'ed-map';
  map.setAttribute('aria-labelledby','ed-map-title');
  map.innerHTML = '<div class="ed-head"><h2 id="ed-map-title">Agents <em>&amp; tools</em></h2>'+
    '<button type="button" aria-label="Close agents and tools" data-dismiss>×</button></div>'+
    '<div class="ed-filter"><svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>'+
    '<input type="search" autocomplete="off" placeholder="Find an agent or page" aria-label="Find an agent or page"><kbd>Ctrl K</kbd></div>'+
    '<div class="ed-columns"><nav aria-label="Agents" class="ed-agents"><h3>Specialist agents</h3>'+
      agentKeys.map(route).join('')+'</nav><div class="ed-more">'+
    '<nav aria-label="Workspace"><h3>Workspace</h3>'+['submit','agents','dashboard','status','lab'].map(route).join('')+'</nav>'+
    '<nav aria-label="Protocol"><h3>Protocol</h3>'+['about','benchmark','changes','home'].map(route).join('')+'</nav></div></div>'+
    '<p role="status" hidden>No matches. Try a name, topic or page.</p>'+
    (home?'<div class="ed-shortcuts"><button data-open="about">How it works</button><button data-open="history">History ↗</button></div>':'');
  document.body.append(map);
  const input = map.querySelector('input');
  const targets = [...map.querySelectorAll('a')];
  const groups = [...map.querySelectorAll('nav')];
  const search = () => {
    const words = input.value.toLowerCase().trim().split(/\s+/);
    for (const link of targets) {
      const text = (link.textContent+' '+link.dataset.terms+' '+link.getAttribute('href')).toLowerCase();
      link.hidden = !words.every(word => text.includes(word));
    }
    for (const group of groups) group.hidden = !group.querySelector('a:not([hidden])');
    map.querySelector('[role=status]').hidden = targets.some(link=>!link.hidden);
  };
  input.oninput = search;
  if (/Mac|iPhone|iPad/.test(navigator.platform)) map.querySelector('kbd').textContent='⌘ K';
  let opener;
  function openMap(button) {
    if(map.open) {input.focus();return;}
    opener = button || document.activeElement;
    input.value = '';
    search();
    map.showModal();
    if(button)button.setAttribute('aria-expanded','true');
    if(!button || matchMedia('(pointer:fine) and (min-width:761px)').matches)input.focus();
    else map.querySelector('[data-dismiss]').focus();
    map.scrollTop = 0;
  }
  map.onclose = () => {
    if(opener?.matches('[data-agents]'))opener.setAttribute('aria-expanded','false');
  };
  map.onclick = event => {
    if(event.target.closest('[data-dismiss],[data-open]'))map.close();
    if(event.target !== map)return;
    const rect=map.getBoundingClientRect();
    if(event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom)map.close();
  };
  map.onkeydown = event => {
    if(event.isComposing)return;
    if(event.key==='Escape'){
      event.preventDefault();
      event.stopPropagation();
      map.close();
      return;
    }
    const options = targets.filter(link=>!link.hidden);
    if(event.key==='Enter' && event.target===input) {
      event.preventDefault();
      options[0]?.click();
    }
    if(['ArrowDown','ArrowUp'].includes(event.key) && options.length) {
      event.preventDefault();
      const pos = options.indexOf(document.activeElement);
      const step = event.key==='ArrowDown'?1:-1;
      options[pos===-1?(step>0?0:options.length-1):(pos+step+options.length)%options.length].focus();
    }
  };
  document.querySelectorAll('[data-agents]').forEach(button => {
    button.setAttribute('aria-haspopup','dialog');
    button.setAttribute('aria-controls',map.id);
    button.setAttribute('aria-expanded','false');
    button.insertAdjacentHTML('afterbegin',stack);
    button.addEventListener('click',()=>openMap(button));
  });
  document.addEventListener('keydown',event=>{
    if((event.metaKey||event.ctrlKey)&&event.key.toLowerCase()==='k'&&!document.querySelector('dialog[open]:not(#ed-map)')){
      event.preventDefault();
      openMap();
    }
  });
  window.addEventListener('pageshow',event=>{ if(event.persisted && map.open)map.close() });
  window.AegisNavigation = {open:()=>openMap()};
  if(home)return;
  window.openAegisReader=(data,mode,query)=>{
    const marks=document.querySelector('.research-progress .marking')?.readTerms?.()||[];
    const sourceSnapshot=window.__aegisLastRunArticles?.()||null;
    import('./edition/specialist.js').then(m=>m.present(data,mode,query,marks,sourceSnapshot))
      .catch(error=>console.warn('Specialist reader unavailable. Original report remains available.',error));
  };
  document.addEventListener('DOMContentLoaded',()=>{
    const main = document.querySelector('main');
    if(main&&!main.id)main.id='main-content';
    import('./edition/studio.js').then(m=>m.mount(current,main)).catch(err=>console.warn('Page enhancements unavailable',err));
    const index = agentKeys.findIndex(key=>pages[key][0]===current+'.html');
    if(index!==-1 && main) {
      const hero=main.querySelector('.agent-hero')||main;
      const form=main.querySelector('.analyze-card,.scan-card');
      const guide=main.querySelector('.agent-guide');
      if(form && guide && hero!==main){
        const start=document.createElement('section');
        start.className='ed-start';
        start.setAttribute('aria-label',pages[agentKeys[index]][1]);
        hero.before(start);
        start.append(hero,guide);
        const titles=['Reading the coverage','Reading a filing','Checking the seller','Checking attribution'];
        guide.querySelector('h2').textContent=titles[index];
        hero.querySelector('p').after(form);
        const labels=['Topic or region','Company or ticker','Brand or product','Name of a public figure'];
        const field=form.querySelector('input');
        if(field)field.placeholder=labels[index];
        const examples=form.querySelector('.quick-chips,.preset-chips,.quick-chips-wrap');
        if(examples){
          const caption=document.createElement('span');
          caption.className='ed-examples';
          caption.textContent='Try';
          examples.prepend(caption);
        }
      }
      const ribbon=hero.querySelector('.tel-ribbon');
      if(ribbon){
        const details=document.createElement('details');
        details.className='ed-metrics';
        details.innerHTML='<summary>Coverage and activity</summary>';
        ribbon.replaceWith(details);
        details.append(ribbon);
        const channels=main.querySelector('#agentReachLiveStrip');
        if(channels)details.append(channels);
      }
      hero.insertAdjacentHTML('afterbegin','<a class="ed-section" href="agents.html">Agents <span>/</span> 0'+(index+1)+' &nbsp; '+pages[agentKeys[index]][1]+'</a>');
    }
  });

  // ── 4. Card Specular Lighting (Tilt disabled for stability) ──
  function init3DCardTilt() {
    document.querySelectorAll('.bento-card, .ag-card, .instrument-card, .submit-card').forEach(card => {
      card.addEventListener('mousemove', e => {
        const rect = card.getBoundingClientRect();
        card.style.setProperty('--mouse-x', `${e.clientX - rect.left}px`);
        card.style.setProperty('--mouse-y', `${e.clientY - rect.top}px`);
        // No 3D transform or tilt on mousemove - keeps cards stable and normal
      });

      card.addEventListener('mouseleave', () => {
        card.style.transform = 'none';
      });
    });
  }

  // ── 5. Scroll Reveal Observer ──
  const observer = typeof IntersectionObserver === 'function'
    ? new IntersectionObserver(entries => {
      entries.forEach(e => { if (e.isIntersecting) e.target.classList.add('visible'); });
    }, { threshold: 0.06 })
    : null;

  function observeReveals(root) {
    if (root.nodeType === 1 && root.matches('.ae-reveal')) {
      if (observer) observer.observe(root);
      else root.classList.add('visible');
    }
    if (root.querySelectorAll) {
      root.querySelectorAll('.ae-reveal').forEach(el => {
        if (observer) observer.observe(el);
        else el.classList.add('visible');
      });
    }
  }

  function initAll() {
    observeReveals(document);
    // Agent results, progress panels and dossiers are inserted after the
    // initial page load. Without observing those nodes they remain opacity:0.
    if (typeof MutationObserver === 'function') {
      const additions = new MutationObserver(records => records.forEach(record =>
        record.addedNodes.forEach(observeReveals)
      ));
      additions.observe(document.body, { childList: true, subtree: true });
    }
    init3DCardTilt();

  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initAll);
  } else {
    initAll();
  }
})();
