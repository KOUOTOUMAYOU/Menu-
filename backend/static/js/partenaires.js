/* Menu — espace développeurs : thème, copier, onglets de code, apparition au défilement. */
(function () {
  'use strict';

  // ── Thème (clé partagée avec l'accueil) ──
  function setTheme(t) {
    document.documentElement.setAttribute('data-theme', t);
    try { localStorage.setItem('menu-theme', t); } catch (e) { /* stockage indisponible */ }
  }
  document.addEventListener('click', function (e) {
    if (e.target.closest('[data-theme-toggle]')) {
      setTheme(document.documentElement.getAttribute('data-theme') === 'light' ? 'dark' : 'light');
    }
  });

  // ── Toast ──
  function toast(msg) {
    var zone = document.querySelector('.toast-zone');
    if (!zone) { zone = document.createElement('div'); zone.className = 'toast-zone'; document.body.appendChild(zone); }
    var t = document.createElement('div');
    t.className = 'toast'; t.textContent = msg; zone.appendChild(t);
    setTimeout(function () { t.style.transition = 'opacity .3s'; t.style.opacity = '0'; setTimeout(function () { t.remove(); }, 300); }, 2200);
  }
  window.menuToast = toast;

  // ── Copier ──
  var ICON_OK = '<svg viewBox="0 0 24 24"><polyline points="20 6 9 17 4 12"/></svg>';
  function copyText(text, btn) {
    var done = function () {
      if (!btn) return toast('Copié dans le presse-papiers');
      var html = btn.innerHTML;
      btn.classList.add('copied'); btn.innerHTML = ICON_OK + 'Copié';
      setTimeout(function () { btn.classList.remove('copied'); btn.innerHTML = html; }, 1600);
    };
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(done, function () { fallback(text); done(); });
    } else { fallback(text); done(); }
  }
  function fallback(text) {
    var ta = document.createElement('textarea');
    ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    try { document.execCommand('copy'); } catch (e) { /* rien */ }
    ta.remove();
  }
  window.menuCopy = copyText;
  document.addEventListener('click', function (e) {
    var btn = e.target.closest('[data-copy], [data-copy-code]');
    if (!btn) return;
    var text;
    if (btn.hasAttribute('data-copy')) {
      text = btn.getAttribute('data-copy');
    } else {
      var block = btn.closest('.code');
      var pre = block.querySelector('.code-panel.active pre') || block.querySelector('pre');
      text = pre.innerText;
    }
    copyText(text, btn);
  });

  // ── Onglets de langage (synchronisés sur toute la page + mémorisés) ──
  function activateLang(lang) {
    document.querySelectorAll('.code[data-tabs]').forEach(function (block) {
      if (!block.querySelector('.code-panel[data-lang="' + lang + '"]')) return;
      block.querySelectorAll('.code-tab').forEach(function (t) { t.classList.toggle('active', t.dataset.lang === lang); });
      block.querySelectorAll('.code-panel').forEach(function (p) { p.classList.toggle('active', p.dataset.lang === lang); });
    });
    try { localStorage.setItem('menu-doc-lang', lang); } catch (e) { /* rien */ }
  }
  document.addEventListener('click', function (e) {
    var tab = e.target.closest('.code-tab');
    if (tab) activateLang(tab.dataset.lang);
  });

  // ── Coloration syntaxique légère (chaînes, commentaires, nombres, clés JSON) ──
  function esc(s) { return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;'); }
  function highlight(pre) {
    if (pre.dataset.hl === 'off') return;
    var src = pre.textContent, out = '', i = 0;
    var re = /(#[^\n]*|\/\/[^\n]*)|("(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`(?:[^`\\]|\\.)*`)|\b(\d+(?:\.\d+)?)\b/g, m;
    while ((m = re.exec(src))) {
      // Un « # » au milieu d'une URL ou d'un mot n'est pas un commentaire.
      if (m[1] && m[1][0] === '#' && m.index > 0 && !/\s/.test(src[m.index - 1])) { continue; }
      if (m[1] && m[1][0] === '/' && m.index > 0 && src[m.index - 1] === ':') { continue; }
      out += esc(src.slice(i, m.index));
      if (m[1]) out += '<span class="tok-c">' + esc(m[1]) + '</span>';
      else if (m[2]) {
        var after = src.slice(re.lastIndex).match(/^\s*:/);
        out += '<span class="' + (after ? 'tok-k' : 'tok-s') + '">' + esc(m[2]) + '</span>';
      } else out += '<span class="tok-n">' + esc(m[3]) + '</span>';
      i = re.lastIndex;
    }
    pre.innerHTML = out + esc(src.slice(i));
  }

  document.addEventListener('DOMContentLoaded', function () {
    document.querySelectorAll('.code pre').forEach(highlight);
    var saved = null;
    try { saved = localStorage.getItem('menu-doc-lang'); } catch (e) { /* rien */ }
    if (saved) activateLang(saved);

    // Apparition au défilement
    var els = document.querySelectorAll('.reveal');
    if ('IntersectionObserver' in window) {
      var io = new IntersectionObserver(function (entries) {
        entries.forEach(function (en) { if (en.isIntersecting) { en.target.classList.add('is-visible'); io.unobserve(en.target); } });
      }, { rootMargin: '0px 0px -8% 0px', threshold: .05 });
      els.forEach(function (el) { io.observe(el); });
    } else { els.forEach(function (el) { el.classList.add('is-visible'); }); }

    // Compteurs animés
    document.querySelectorAll('[data-count]').forEach(function (el) {
      var target = parseInt(el.dataset.count, 10) || 0, start = null, dur = 900;
      var fmt = function (n) { return n.toLocaleString('fr-FR'); };
      if (!target) { el.textContent = '0'; return; }
      function step(ts) {
        if (!start) start = ts;
        var p = Math.min((ts - start) / dur, 1), eased = 1 - Math.pow(1 - p, 3);
        el.textContent = fmt(Math.round(target * eased)) + (el.dataset.suffix || '');
        if (p < 1) requestAnimationFrame(step);
      }
      requestAnimationFrame(step);
    });
  });
})();
