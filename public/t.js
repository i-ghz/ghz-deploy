/*! Web analytics of GHZ Deploy (MIT) · <script defer data-site="SITE_ID" src="https://deploy.example.com/t.js"></script> */
(function () {
  'use strict';
  var w = window, d = document, loc = location, nav = navigator, me = d.currentScript;
  if (!(me instanceof HTMLScriptElement)) return; // <img name="currentScript"> in a comment would take its place, and say where the hits go
  var opt = function (n) { return me.getAttribute('data-' + n); };
  var site = opt('site');
  var endpoint = opt('api') || new URL(me.src).origin + '/e';
  // consent="required": nothing is written on the device until ghza('consent', true) (or the site's own banner, see
  // consent-key / consent-event). Until then ids live in memory, for this page only. consent="strict": nothing is sent either.
  var consentKey = opt('consent-key');
  var consentEvent = opt('consent-event');
  var consentMode = opt('consent') || (consentKey || consentEvent ? 'required' : 'none');
  var exclude = (opt('exclude') || '').split(',').map(function (s) { return s.trim().replace(/\*$/, '').replace(/^(?=[^\/])/, '/'); }).filter(Boolean);
  var bare = function (h) { return h.toLowerCase().replace(/^www\./, ''); };
  var local = /^(localhost|127\.|0\.0\.0\.0|\[::1\]|.*\.local$)/.test(loc.hostname);

  var off = !site || nav.webdriver || (local && !me.hasAttribute('data-local'));
  var ask = /[?&]ghza_ignore=(true|false)/.exec(loc.search);
  if (ask && ask[1] === 'true') off = true;
  try {
    if (ask) ask[1] === 'true' ? localStorage.setItem('ghza-ignore', '1') : localStorage.removeItem('ghza-ignore');
    if (localStorage.getItem('ghza-ignore') === '1') off = true;
  } catch (e) {}
  if (off) {
    w.ghza = function () {};
    return;
  }

  // ---- consent
  var said = 0, was; // the answer given in this page (1 or -1), and what the key of the banner held at that moment
  /** 1 accepted, -1 refused, 0 not asked yet. */
  function choice() {
    if (said < 0) return -1;
    try {
      var own = localStorage.getItem('ghza-consent');
      if (own === '1') return 1;
      if (own === '0') return -1;
      if (consentMode === 'none') return 1;
      if (consentKey) {
        var raw = localStorage.getItem(consentKey);
        if (said && raw === was) return 1; // a banner can write its answer after it says it
        if (raw === 'granted' || raw === 'true' || raw === '1') return 1;
        if (raw === 'denied' || raw === 'false' || raw === '0') return -1;
        var o = JSON.parse(raw || 'null');
        // e.g. { choice: 'granted', at: <ms> }: a choice older than 182 days is asked again.
        if (!o || (o.at && Date.now() - o.at > 182 * 864e5)) return 0;
        if (o.choice === 'granted' || o.granted === true || o.analytics === true) return 1;
        if (o.choice === 'denied' || o.granted === false || o.analytics === false) return -1;
      }
    } catch (e) {}
    return said || (consentMode === 'none' ? 1 : 0);
  }
  function say(yes) {
    try { was = localStorage.getItem(consentKey); } catch (e) {}
    said = yes ? 1 : -1;
    if (yes) accept();
    else forget();
  }
  // `later`: accepted while the answer to a hit was on its way. That answer says which visit this is: wait for it.
  var waiting = 0, later = false;
  function allowed() { return !later && choice() === 1; }

  // ---- storage: the device with consent, memory without
  var mem = {};
  function get(kind, k) {
    if (!allowed()) return mem[k] || null;
    try { return w[kind].getItem(k) || mem[k] || null; } catch (e) { return mem[k] || null; }
  }
  function set(kind, k, v) {
    mem[k] = v;
    if (!allowed()) return;
    try { w[kind].setItem(k, v); } catch (e) {}
  }
  // Consent given: the visit going on is kept. The visitor gets an id of their own: the one of the day, made by the server, can be
  // shared by two people with the same address and the same browser. `unnamed`: a hit left, or was held (strict), without that id.
  // `gone`: the ids are erased already.
  var unnamed = false, gone = false;
  function accept() {
    later = false;
    if (!allowed()) return;
    gone = false;
    if (unnamed && waiting) { later = true; return; }
    for (var k in mem) set(k === 'ghza-v' ? 'localStorage' : 'sessionStorage', k, mem[k]);
    if (!unnamed) return;
    unnamed = false;
    if (consentMode === 'strict') { lastSent = null; firstLoad = true; view(); return; }
    if (serverIds) { set('sessionStorage', 'ghza-x', serverIds.x); set('sessionStorage', 'ghza-xt', String(Date.now())); }
    send('accept', {});
  }
  // Consent taken back: nothing about this person stays, on the device or in memory, and an answer still on its way is ignored.
  function forget() {
    later = false;
    unnamed = gone = true;
    mem = {};
    serverIds = null;
    round++;
    try { localStorage.removeItem('ghza-v'); } catch (e) {}
    ['ghza-x', 'ghza-xt'].forEach(function (k) { try { sessionStorage.removeItem(k); } catch (e) {} });
  }
  function rid() {
    var b = new Uint8Array(12);
    (w.crypto || w.msCrypto).getRandomValues(b);
    return Array.prototype.map.call(b, function (x) { return ('0' + x.toString(16)).slice(-2); }).join('');
  }
  // Without consent the server derives the ids (a hash with a salt of the day) and sends them back. `round` changes when
  // consent is taken back.
  var serverIds = null, round = 0;
  function visitor() {
    if (!allowed()) return serverIds ? serverIds.v : null;
    var v = get('localStorage', 'ghza-v');
    if (!v) { v = rid(); set('localStorage', 'ghza-v', v); }
    return v;
  }
  /** The visit of a hit. After 30 minutes without anything, the next page begins a new one. What else comes then (a click, the end of
   * a long read) belongs to the page that is open. `read`: how long that page was just looked at. */
  function visit(k, read) {
    if (!allowed()) return serverIds ? serverIds.x : null;
    var now = Date.now(), x = get('sessionStorage', 'ghza-x'), t = +get('sessionStorage', 'ghza-xt') || 0;
    var over = now - t - (read || 0) > 1800000;
    if (!x || (over && k === 'view')) { x = rid(); set('sessionStorage', 'ghza-x', x); over = false; }
    if (!over) set('sessionStorage', 'ghza-xt', String(now));
    return x;
  }

  // ---- where the visitor comes from
  var AI = [['chatgpt', /(^|\.)chatgpt\.com$|^chat\.openai\.com$|^chatgpt$|^openai$/], ['perplexity', /(^|\.)perplexity\.ai$|^perplexity$/],
    ['gemini', /^gemini\.google\.com$|^bard\.google\.com$|^gemini$/], ['claude', /^claude\.ai$|^claude$/], ['copilot', /^copilot\.microsoft\.com$|^copilot$/],
    ['mistral', /^chat\.mistral\.ai$|^mistral$/], ['deepseek', /(^|\.)deepseek\.com$|^deepseek$/], ['grok', /^grok\.com$|^grok$/]];
  var HOSTS = [[/youtube\.|youtu\.be/, 'youtube'], [/instagram\./, 'instagram'], [/tiktok\./, 'tiktok'], [/twitter\.|^t\.co$|^x\.com$/, 'x'],
    [/facebook\.|fb\.com|fb\.me/, 'facebook'], [/^mail\.google\./, 'gmail'], [/google\./, 'google'], [/bing\.com/, 'bing'], [/duckduckgo/, 'duckduckgo'],
    [/(^|\.)yahoo\./, 'yahoo'], [/ecosia\./, 'ecosia'], [/search\.brave\.com/, 'brave'], [/linkedin\.|lnkd\.in/, 'linkedin'], [/discord\.|discordapp/, 'discord'],
    [/^t\.me$|telegram\./, 'telegram'], [/snapchat\./, 'snapchat'], [/reddit\./, 'reddit'], [/twitch\./, 'twitch'], [/threads\.(net|com)/, 'threads'],
    [/whatsapp\.|^wa\.me$/, 'whatsapp'], [/pinterest\./, 'pinterest'], [/news\.ycombinator\.com/, 'hackernews'], [/producthunt\.com/, 'producthunt'],
    [/github\.com/, 'github'], [/outlook\.(live|office)\.com/, 'outlook']];
  var APPS = [[/Telegram/i, 'telegram'], [/Instagram/i, 'instagram'], [/Threads|Barcelona/i, 'threads'], [/FBAN|FBAV|FB_IAB|FBIOS|\bFB4A\b/, 'facebook'],
    [/musical_ly|BytedanceWebview|TikTok/i, 'tiktok'], [/Snapchat/i, 'snapchat'], [/LinkedInApp/i, 'linkedin'], [/Discord/i, 'discord'],
    [/Twitter|TwitterAndroid/i, 'x'], [/WhatsApp/i, 'whatsapp']];
  function ai(v) { v = String(v || '').toLowerCase().replace(/^www\./, ''); for (var i = 0; i < AI.length; i++) if (AI[i][1].test(v)) return AI[i][0]; return null; }
  function fromHost(h) { h = String(h || '').toLowerCase().replace(/^www\./, ''); if (!h) return ''; var a = ai(h); if (a) return a; for (var i = 0; i < HOSTS.length; i++) if (HOSTS[i][0].test(h)) return HOSTS[i][1]; return h; }
  function fromApp() {
    var ua = nav.userAgent || '';
    if (w.TelegramWebviewProxy || w.TelegramWebview) return 'telegram';
    for (var i = 0; i < APPS.length; i++) if (APPS[i][0].test(ua)) return APPS[i][1];
    return '';
  }
  function clean(v, n) { return String(v || '').slice(0, 400).trim().toLowerCase().replace(/[^\s\/]+/g, function (x) { return /.([@\uff20\ufe6b]|%(25)*40).*\.[a-z]{2}/.test(x) ? 'email' : x; }).replace(/[^a-z0-9._ -]/g, '').slice(0, n || 80); }
  function refHost() {
    try { var r = new URL(d.referrer); return bare(r.host) === bare(loc.host) ? '' : bare(r.hostname); } catch (e) { return ''; }
  }
  /** The source of this page load, for the visit that begins with it. */
  function sourceNow() {
    var q = new URLSearchParams(loc.search), utm = clean(q.get('utm_source')), host = refHost();
    return {
      source: (utm && (ai(utm) || utm)) || fromHost(host) || fromApp() || (q.get('ref') || q.get('via') ? 'link' : 'direct'),
      medium: clean(q.get('utm_medium')), campaign: clean(q.get('utm_campaign'), 120), referrer: host
    };
  }

  var NOW = sourceNow(); // read once: the address can change before the first hit goes, when consent is asked first

  // ---- transport
  function excluded(p) { for (var i = 0; i < exclude.length; i++) if (p.indexOf(exclude[i]) === 0) return true; return false; }
  function send(k, extra, beacon) {
    var p = (extra && extra.pp) || loc.pathname;
    var answer = choice();
    if (answer < 0 && !gone) forget(); // refused in the banner, on another page or since
    if (excluded(p)) return;
    if (answer > 0 && unnamed && !later) { accept(); if (k === 'view' && consentMode === 'strict') return; } // accepted there, without a word here
    if (!allowed()) { unnamed = true; if (consentMode === 'strict') return; }
    // The address without its parameters: they can hold an email or a token. Campaigns are read here, in sourceNow().
    var b = { s: site, k: k, u: loc.origin + p, w: w.screen ? screen.width : 0 };
    var v = visitor(), x = visit(k, extra && extra.ms);
    if (v) b.v = v;
    if (x) b.x = x;
    for (var key in extra) if (key !== 'pp' && extra[key] !== undefined && extra[key] !== '') b[key] = extra[key];
    var json;
    try { json = JSON.stringify(b); } catch (e) { return; } // data of the page that cannot be written
    if (beacon && nav.sendBeacon) { try { if (nav.sendBeacon(endpoint, new Blob([json], { type: 'text/plain' }))) return; } catch (e) {} }
    var sent = round, done = function () { waiting--; if (later && !waiting) accept(); };
    try {
      waiting++;
      fetch(endpoint, { method: 'POST', body: json, keepalive: true, credentials: 'omit', headers: { 'Content-Type': 'text/plain' } })
        .then(function (r) { return r.status === 200 ? r.json() : null; })
        .then(function (r) { if (r && r.v && sent === round) serverIds = r; })
        .catch(function () {})
        .then(done);
    } catch (e) { done(); }
  }

  // ---- reading: visible time and the lowest point reached on the current page
  var shownAt = d.visibilityState === 'visible' ? Date.now() : 0, shown = 0, depth = 0, told = 0, current = loc.pathname;
  function measure() {
    var el = d.documentElement, total = Math.max(el.scrollHeight, d.body ? d.body.scrollHeight : 0);
    if (total > 0) depth = Math.max(depth, Math.min(100, Math.round(((w.scrollY || el.scrollTop) + w.innerHeight) / total * 100)));
  }
  // Reading the height of the page can make the browser lay it out again: four times per second at most, never at each scroll.
  var measuring = 0;
  w.addEventListener('scroll', function () {
    if (!measuring) measuring = setTimeout(function () { measuring = 0; measure(); }, 250);
  }, { passive: true });
  function flushRead(beacon) {
    if (shownAt) { shown += Date.now() - shownAt; shownAt = d.visibilityState === 'visible' ? Date.now() : 0; }
    measure();
    // Browsers say twice that a page is left (hidden, pagehide): the second time there is nothing new.
    if (shown >= 1000 || depth > Math.max(told, 4)) { send('read', { ms: Math.round(shown), dp: depth, pp: current }, beacon); told = depth; shown = 0; }
  }
  d.addEventListener('visibilitychange', function () {
    if (d.visibilityState === 'visible') shownAt = Date.now();
    else { flushRead(true); flushVitals(); }
  });
  w.addEventListener('pagehide', function () { flushRead(true); flushVitals(); });

  // ---- page views, single-page apps included
  var lastSent = null, firstLoad = true;
  function view() {
    var p = loc.pathname;
    if (p === lastSent) return;
    if (lastSent !== null) flushRead(false);
    lastSent = p;
    current = p;
    depth = told = shown = 0;
    shownAt = d.visibilityState === 'visible' ? Date.now() : 0;
    setTimeout(measure, 800);
    send('view', firstLoad ? { a: NOW } : {});
    firstLoad = false;
  }
  if (w.history && history.pushState) {
    ['pushState', 'replaceState'].forEach(function (fn) {
      var orig = history[fn];
      history[fn] = function () { var r = orig.apply(this, arguments); setTimeout(view, 0); return r; };
    });
    w.addEventListener('popstate', view);
  }

  // ---- speed of the first load (Core Web Vitals)
  var vt = {}, vtSent = false, firstPath = loc.pathname;
  function watch(type, cb) { try { new PerformanceObserver(function (l) { l.getEntries().forEach(cb); }).observe({ type: type, buffered: true }); } catch (e) {} }
  watch('largest-contentful-paint', function (e) { vt.lcp = Math.round(e.startTime); });
  watch('paint', function (e) { if (e.name === 'first-contentful-paint') vt.fcp = Math.round(e.startTime); });
  var cls = 0;
  watch('layout-shift', function (e) { if (!e.hadRecentInput) { cls += e.value; vt.cls = Math.round(cls * 1000) / 1000; } });
  watch('event', function (e) { if (e.interactionId && !(vt.inp >= e.duration)) vt.inp = Math.round(e.duration); });
  try { var n = performance.getEntriesByType('navigation')[0]; if (n) vt.ttfb = Math.round(n.responseStart); } catch (e) {}
  function flushVitals() {
    if (vtSent || (vt.lcp == null && vt.fcp == null && vt.ttfb == null)) return;
    vtSent = true;
    send('vitals', { vt: vt, pp: firstPath }, true);
  }

  // ---- clicks: every link with its text, goals
  /** Where a link goes, without the parameters that could tell something about a person. The server does it too. */
  function target(u) {
    var kept = [];
    u.searchParams.forEach(function (v, k) { if (/^(utm_(source|medium|campaign|content|term)|ref|via|v)$/.test(k)) kept.push(k + '=' + encodeURIComponent(v)); });
    var at = u.origin === loc.origin ? '' : u.origin === 'null' ? u.protocol : u.origin;
    return (at + u.pathname + (kept.length ? '?' + kept.join('&') : '')).slice(0, 300);
  }
  function onClick(ev) {
    var el = ev.target && ev.target.closest ? ev.target : null;
    if (!el) return;
    var g = el.closest('[data-ghza-goal]');
    if (g) {
      var props = {}, pre = 'data-ghza-goal-';
      for (var i = 0; i < g.attributes.length; i++) if (g.attributes[i].name.indexOf(pre) === 0) props[g.attributes[i].name.slice(pre.length)] = g.attributes[i].value.slice(0, 120);
      send('goal', { n: g.getAttribute('data-ghza-goal'), d: Object.keys(props).length ? props : undefined }, true);
    }
    var a = el.closest('a[href]');
    if (!a) return;
    var raw = a.getAttribute('href') || '';
    if (!raw || raw.charAt(0) === '#' || raw.indexOf('javascript:') === 0) return;
    try {
      send('click', { h: target(new URL(a.href, loc.href)), t: (a.textContent || a.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim().slice(0, 100) }, true);
    } catch (e) {}
  }
  d.addEventListener('click', onClick, true);
  d.addEventListener('auxclick', onClick, true);

  // ---- public API
  //   ghza('goal', 'signup', { plan: 'pro' })      ghza('consent', true | false)      ghza('view')
  function api(cmd, a, b) {
    if (cmd === 'goal') send('goal', { n: String(a || '').slice(0, 64), d: b }, true);
    else if (cmd === 'view') { lastSent = null; view(); }
    else if (cmd === 'consent') {
      try { localStorage.setItem('ghza-consent', a ? '1' : '0'); } catch (e) {} // the answer itself is kept, or it would be asked again
      say(a);
    }
  }
  var queue = (w.ghza && w.ghza.q) || [];
  w.ghza = api;
  if (consentEvent) w.addEventListener(consentEvent, function (e) {
    if (!e || (e.detail !== 'granted' && e.detail !== 'denied')) return;
    // With a key, the banner keeps the answer: an older one given to ghza('consent') no longer counts.
    if (!consentKey) return api('consent', e.detail === 'granted');
    try { localStorage.removeItem('ghza-consent'); } catch (x) {}
    say(e.detail === 'granted');
  });

  view();
  for (var q = 0; q < queue.length; q++) api.apply(null, queue[q]);
})();
