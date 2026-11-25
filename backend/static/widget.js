/*!
 * Support chat widget. Embed with:
 *   <script src="https://YOUR-API/widget.js" data-bot-id="PUBLIC_ID" async></script>
 * Optional: data-position="left"
 * No dependencies. Runs inside a Shadow DOM so the host page's CSS cannot break it.
 * All text from the server is inserted with textContent, never innerHTML.
 */
(function () {
  'use strict';

  var BRAND_NAME = 'AI Support Widget';        // TODO: your product name (shown on the free plan)
  var BRAND_URL = '';                          // TODO: your website, e.g. 'https://yourproduct.com' (empty = no link)

  var script = document.currentScript || document.querySelector('script[data-bot-id]');
  if (!script) return;
  var botId = script.getAttribute('data-bot-id');
  if (!botId) return;

  window.__supportWidgets = window.__supportWidgets || {};
  if (window.__supportWidgets[botId]) return;   // never load twice
  window.__supportWidgets[botId] = true;

  var apiBase;
  try { apiBase = new URL(script.src, location.href).origin; } catch (e) { return; }
  var side = script.getAttribute('data-position') === 'left' ? 'left' : 'right';

  // ---------- small helpers ----------
  var mem = {};
  function getItem(area, key) {
    try { return window[area].getItem(key); } catch (e) { return mem[area + key] || null; }
  }
  function setItem(area, key, value) {
    try { window[area].setItem(key, value); } catch (e) { mem[area + key] = value; }
  }
  function randomId() {
    var a = new Uint8Array(12);
    if (window.crypto && window.crypto.getRandomValues) window.crypto.getRandomValues(a);
    else for (var i = 0; i < a.length; i++) a[i] = Math.floor(Math.random() * 256);
    return Array.prototype.map.call(a, function (b) { return ('0' + b.toString(16)).slice(-2); }).join('');
  }
  function safeColor(c) { return /^#[0-9a-fA-F]{6}$/.test(c || '') ? c : '#2563eb'; }
  function textColorFor(hex) {
    var n = parseInt(hex.slice(1), 16);
    var lum = (0.299 * ((n >> 16) & 255) + 0.587 * ((n >> 8) & 255) + 0.114 * (n & 255)) / 255;
    return lum > 0.6 ? '#111827' : '#ffffff';
  }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  var visitorId = getItem('localStorage', 'sw_vid_' + botId);
  if (!visitorId) { visitorId = randomId(); setItem('localStorage', 'sw_vid_' + botId, visitorId); }
  var convKey = 'sw_conv_' + botId;
  var conversationId = getItem('sessionStorage', convKey);

  // ---------- rendering of bot answers (safe: DOM nodes + textContent only) ----------
  function renderInline(p, text) {
    text.split('`').forEach(function (seg, i) {
      if (i % 2 === 1) { p.appendChild(el('code', '', seg)); return; }
      seg.split('\n').forEach(function (line, j) {
        if (j) p.appendChild(document.createElement('br'));
        p.appendChild(document.createTextNode(line));
      });
    });
  }
  function renderText(container, text) {         // paragraphs and "- " bullet lists
    var para = [], list = null;
    function flushPara() {
      if (!para.length) return;
      var p = el('p');
      renderInline(p, para.join('\n'));
      container.appendChild(p);
      para = [];
    }
    text.split('\n').forEach(function (line) {
      var m = /^\s*[-*\u2022]\s+(.*)$/.exec(line);
      if (m) {
        flushPara();
        if (!list) { list = el('ul'); container.appendChild(list); }
        var li = el('li');
        renderInline(li, m[1]);
        list.appendChild(li);
        return;
      }
      list = null;
      if (!line.trim()) { flushPara(); return; }
      para.push(line);
    });
    flushPara();
  }
  function renderRich(container, text) {
    String(text).split('```').forEach(function (part, i) {
      if (i % 2 === 1) {
        var nl = part.indexOf('\n');
        var code = (nl >= 0 && /^[A-Za-z0-9_+#-]*$/.test(part.slice(0, nl).trim())) ? part.slice(nl + 1) : part;
        var pre = el('pre');
        pre.appendChild(el('code', '', code.replace(/\n$/, '')));
        container.appendChild(pre);
      } else {
        renderText(container, part);
      }
    });
  }
  function safeLink(url) {
    try {
      var u = new URL(url);
      return (u.protocol === 'https:' || u.protocol === 'http:') ? u : null;
    } catch (e) { return null; }
  }

  var CSS = [
    ':host{all:initial}',
    '*{box-sizing:border-box}',
    '.wrap{position:fixed;bottom:calc(20px + env(safe-area-inset-bottom,0px));' + side + ':20px;z-index:2147483000;',
    '  font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;color:#111827}',
    '.bubble{width:56px;height:56px;border-radius:50%;border:0;cursor:pointer;background:var(--c);color:var(--fg);',
    '  box-shadow:0 4px 14px rgba(0,0,0,.25);display:flex;align-items:center;justify-content:center;padding:0}',
    '.bubble:focus-visible,.send:focus-visible,.close:focus-visible{outline:3px solid #93c5fd;outline-offset:2px}',
    '.bubble svg{width:26px;height:26px;fill:currentColor}',
    '.panel{position:absolute;bottom:68px;' + side + ':0;width:360px;max-width:calc(100vw - 24px);height:520px;',
    '  max-height:calc(100vh - 110px);background:#fff;border-radius:14px;box-shadow:0 8px 30px rgba(0,0,0,.25);',
    '  display:none;flex-direction:column;overflow:hidden}',
    '.panel.open{display:flex}',
    '.head{background:var(--c);color:var(--fg);padding:12px 14px;display:flex;align-items:center;justify-content:space-between;font-weight:600}',
    '.close{background:none;border:0;color:inherit;font-size:22px;line-height:1;cursor:pointer;padding:2px 6px}',
    '.msgs{flex:1;overflow-y:auto;padding:12px;background:#f9fafb}',
    '.m{max-width:88%;margin:0 0 10px;padding:8px 11px;border-radius:12px;word-wrap:break-word;overflow-wrap:anywhere}',
    '.m p{margin:0 0 6px}.m p:last-child{margin:0}.m ul{margin:4px 0;padding-left:18px}.m li{margin:2px 0}',
    '.m.user{margin-left:auto;background:var(--c);color:var(--fg)}',
    '.m.bot{background:#fff;border:1px solid #e5e7eb}',
    '.m.err{background:#fef2f2;border:1px solid #fecaca;color:#7f1d1d}',
    '.m pre{background:#111827;color:#f9fafb;padding:8px;border-radius:8px;overflow-x:auto;margin:6px 0;font-size:12px}',
    '.m code{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12px}',
    '.m p code{background:#f3f4f6;padding:1px 4px;border-radius:4px}',
    '.src{margin-top:6px;font-size:12px;color:#4b5563}.src a{color:#2563eb;display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}',
    '.dots span{display:inline-block;width:6px;height:6px;margin:0 2px;border-radius:50%;background:#9ca3af;animation:b 1s infinite}',
    '.dots span:nth-child(2){animation-delay:.15s}.dots span:nth-child(3){animation-delay:.3s}',
    '@keyframes b{0%,80%,100%{opacity:.3}40%{opacity:1}}',
    '@media (prefers-reduced-motion:reduce){.dots span{animation:none}}',
    'form{display:flex;gap:8px;padding:10px;border-top:1px solid #e5e7eb;background:#fff}',
    'textarea{flex:1;resize:none;border:1px solid #d1d5db;border-radius:10px;padding:8px 10px;font:inherit;color:#111827;background:#fff;max-height:90px}',
    'textarea:focus{outline:2px solid var(--c);outline-offset:0}',
    '.send{border:0;border-radius:10px;padding:0 14px;background:var(--c);color:var(--fg);font:inherit;font-weight:600;cursor:pointer}',
    '.send:disabled{opacity:.5;cursor:default}',
    '.badge{padding:6px;text-align:center;font-size:11px;color:#6b7280;background:#fff;border-top:1px solid #f3f4f6}',
    '.badge a{color:inherit}',
    '@media (max-width:480px){.panel{position:fixed;left:12px;right:12px;bottom:calc(88px + env(safe-area-inset-bottom,0px));width:auto;height:auto;top:12px;max-height:none}}'
  ].join('\n');

  var ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 3h16a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H8l-5 4V5a2 2 0 0 1 1-2z"/></svg>';

  function init(cfg) {
    var color = safeColor(cfg.primary_color);
    var host = document.createElement('div');
    host.setAttribute('data-support-widget', '');
    var root = host.attachShadow({ mode: 'open' });
    var style = document.createElement('style');
    style.textContent = CSS;
    root.appendChild(style);

    var wrap = el('div', 'wrap');
    wrap.style.setProperty('--c', color);
    wrap.style.setProperty('--fg', textColorFor(color));

    var bubble = el('button', 'bubble');
    bubble.type = 'button';
    bubble.setAttribute('aria-label', 'Open chat');
    bubble.setAttribute('aria-expanded', 'false');
    bubble.innerHTML = ICON;                         // static, trusted markup only

    var panel = el('div', 'panel');
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-label', (cfg.name || 'Support') + ' chat');

    var head = el('div', 'head');
    head.appendChild(el('span', '', cfg.name || 'Support'));
    var close = el('button', 'close', '\u00d7');
    close.type = 'button';
    close.setAttribute('aria-label', 'Close chat');
    head.appendChild(close);

    var msgs = el('div', 'msgs');
    msgs.setAttribute('role', 'log');
    msgs.setAttribute('aria-live', 'polite');

    var form = document.createElement('form');
    var input = document.createElement('textarea');
    input.rows = 1;
    input.maxLength = 500;
    input.placeholder = 'Type your question\u2026';
    input.setAttribute('aria-label', 'Your question');
    var send = el('button', 'send', 'Send');
    send.type = 'submit';
    form.appendChild(input);
    form.appendChild(send);

    panel.appendChild(head);
    panel.appendChild(msgs);
    panel.appendChild(form);
    if (cfg.show_badge) {
      var badge = el('div', 'badge', 'Powered by ');
      if (BRAND_URL) {                             // no website yet? leave BRAND_URL empty: plain text, no link
        var link = el('a', '', BRAND_NAME);
        link.href = BRAND_URL;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        badge.appendChild(link);
      } else {
        badge.appendChild(document.createTextNode(BRAND_NAME));
      }
      panel.appendChild(badge);
    }
    wrap.appendChild(panel);
    wrap.appendChild(bubble);
    root.appendChild(wrap);

    var busy = false;
    var greeted = false;

    function scroll() { msgs.scrollTop = msgs.scrollHeight; }
    function addMessage(kind, text) {
      var m = el('div', 'm ' + kind);
      if (kind === 'user') m.textContent = text; else renderRich(m, text);
      msgs.appendChild(m);
      scroll();
      return m;
    }
    function addTyping() {
      var m = el('div', 'm bot dots');
      m.setAttribute('aria-label', 'Typing');
      for (var i = 0; i < 3; i++) m.appendChild(document.createElement('span'));
      msgs.appendChild(m);
      scroll();
      return m;
    }
    function addSources(m, sources) {
      var links = (sources || []).map(function (s) {
        var u = safeLink(s && s.url);
        return u ? { u: u, title: (s.title || u.hostname) } : null;
      }).filter(Boolean).slice(0, 3);
      if (!links.length) return;
      var box = el('div', 'src', 'Sources:');
      links.forEach(function (l) {
        var a = el('a', '', String(l.title).slice(0, 80));
        a.href = l.u.href;
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        box.appendChild(a);
      });
      m.appendChild(box);
    }
    function addContact(m) {
      if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(cfg.contact_email || '')) return;
      var box = el('div', 'src', 'You can also email ');
      var a = el('a', '', cfg.contact_email);
      a.href = 'mailto:' + cfg.contact_email;
      box.appendChild(a);
      m.appendChild(box);
    }
    function errorText(status, data) {
      var d = data && data.detail;
      if (status === 429 && d === 'limit_reached') return 'This assistant is unavailable right now. Please contact the site directly.';
      if (status === 429) return 'You are sending messages quickly. Please wait a moment and try again.';
      if (status === 503) return 'I am busy right now. Please try again in a moment.';
      if (status === 403) return 'This assistant is not available on this site.';
      if (status === 422 || status === 400) return 'Please type a shorter question.';
      return 'Sorry, something went wrong. Please try again.';
    }
    function setBusy(b) { busy = b; send.disabled = b; }

    function open() {
      panel.classList.add('open');
      bubble.setAttribute('aria-expanded', 'true');
      bubble.setAttribute('aria-label', 'Close chat');
      if (!greeted) { greeted = true; addMessage('bot', 'Hi! Ask me anything about ' + (cfg.name || 'us') + '.'); }
      input.focus();
    }
    function shut() {
      panel.classList.remove('open');
      bubble.setAttribute('aria-expanded', 'false');
      bubble.setAttribute('aria-label', 'Open chat');
      bubble.focus();
    }
    bubble.addEventListener('click', function () { panel.classList.contains('open') ? shut() : open(); });
    close.addEventListener('click', shut);
    root.addEventListener('keydown', function (e) { if (e.key === 'Escape' && panel.classList.contains('open')) shut(); });
    input.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit ? form.requestSubmit() : submit(); }
    });
    input.addEventListener('input', function () {
      input.style.height = 'auto';
      input.style.height = Math.min(input.scrollHeight, 90) + 'px';
    });

    function submit() {
      var q = input.value.trim();
      if (!q || busy) return;
      input.value = '';
      input.style.height = 'auto';
      addMessage('user', q);
      setBusy(true);
      var typing = addTyping();

      fetch(apiBase + '/public/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ bot_id: botId, question: q, conversation_id: conversationId || null, visitor_id: visitorId })
      })
        .then(function (r) {
          return r.json().catch(function () { return {}; }).then(function (d) { return { status: r.status, data: d }; });
        })
        .then(function (res) {
          typing.remove();
          if (res.status === 200 && res.data && typeof res.data.answer === 'string') {
            if (res.data.conversation_id) {
              conversationId = res.data.conversation_id;
              setItem('sessionStorage', convKey, conversationId);
            }
            var m = addMessage('bot', res.data.answer);
            if (res.data.answered) addSources(m, res.data.sources); else addContact(m);
            scroll();
          } else {
            addMessage('err', errorText(res.status, res.data));
          }
        })
        .catch(function () {
          typing.remove();
          addMessage('err', 'Sorry, I could not connect. Please check your internet and try again.');
        })
        .then(function () { setBusy(false); input.focus(); });
    }
    form.addEventListener('submit', function (e) { e.preventDefault(); submit(); });

    document.body.appendChild(host);
  }

  fetch(apiBase + '/public/config?bot_id=' + encodeURIComponent(botId))
    .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
    .then(function (cfg) {
      if (document.body) init(cfg);
      else document.addEventListener('DOMContentLoaded', function () { init(cfg); });
    })
    .catch(function (e) {
      if (window.console && console.warn) {
        console.warn('[support-widget] not started:', e && e.message,
          '- check that data-bot-id is the bot\'s public_id (not its id) and that this site is in the bot\'s allowed domains');
      }
    });
})();
