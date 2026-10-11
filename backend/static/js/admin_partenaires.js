/* Admin — pages API partenaires : copier, onglets (mémorisés dans l'URL), filtres. */
(function () {
  'use strict';
  var ICON_OK = '<svg viewBox="0 0 24 24"><polyline points="20 6 9 17 4 12"/></svg>';

  function copier(texte, bouton) {
    var fini = function () {
      var avant = bouton.innerHTML;
      bouton.classList.add('ok');
      bouton.innerHTML = bouton.classList.contains('ap-copy') ? ICON_OK : 'Copié ✓';
      setTimeout(function () { bouton.classList.remove('ok'); bouton.innerHTML = avant; }, 1500);
    };
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(texte).then(fini);
    } else {
      var ta = document.createElement('textarea');
      ta.value = texte; ta.style.position = 'fixed'; ta.style.opacity = '0';
      document.body.appendChild(ta); ta.select();
      try { document.execCommand('copy'); } catch (e) { /* rien */ }
      ta.remove(); fini();
    }
  }
  document.addEventListener('click', function (e) {
    var b = e.target.closest('[data-copy]');
    if (b) { e.preventDefault(); copier(b.getAttribute('data-copy'), b); }
  });

  // Onglets : l'onglet actif est gardé dans le hash (#acces…), donc conservé
  // après un POST → redirection quand le formulaire ajoute ce hash à son action.
  var tabs = document.querySelectorAll('.ap-tab[data-pane]');
  function ouvrir(nom, pousser) {
    var trouve = false;
    tabs.forEach(function (t) {
      var on = t.dataset.pane === nom; t.classList.toggle('on', on); t.setAttribute('aria-selected', on);
      if (on) trouve = true;
    });
    if (!trouve) return false;
    document.querySelectorAll('.ap-pane').forEach(function (p) { p.classList.toggle('on', p.id === 'pane-' + nom); });
    if (pousser) history.replaceState(null, '', '#' + nom);
    return true;
  }
  if (tabs.length) {
    tabs.forEach(function (t) { t.addEventListener('click', function () { ouvrir(t.dataset.pane, true); }); });
    var depuisHash = location.hash.slice(1);
    if (!depuisHash || !ouvrir(depuisHash, false)) ouvrir(tabs[0].dataset.pane, false);
    // Les formulaires d'un onglet y reviennent après la redirection.
    document.querySelectorAll('.ap-pane form[method="post"]').forEach(function (f) {
      var pane = f.closest('.ap-pane').id.replace('pane-', '');
      f.action = (f.getAttribute('action') || location.pathname).split('#')[0] + '#' + pane;
    });
  }

  // Jauges circulaires
  document.querySelectorAll('[data-gauge]').forEach(function (c) {
    var pct = Math.max(0, Math.min(100, parseFloat(c.dataset.gauge) || 0));
    var r = c.r.baseVal.value, len = 2 * Math.PI * r;
    c.style.strokeDasharray = len; c.style.strokeDashoffset = len;
    requestAnimationFrame(function () { setTimeout(function () { c.style.strokeDashoffset = len * (1 - pct / 100); }, 80); });
  });

  // Recherche : soumission automatique après une courte pause de frappe
  document.querySelectorAll('input[data-autosubmit]').forEach(function (i) {
    var t; i.addEventListener('input', function () { clearTimeout(t); t = setTimeout(function () { i.form.submit(); }, 450); });
    if (i.value) { i.focus(); i.setSelectionRange(i.value.length, i.value.length); }
  });
})();
