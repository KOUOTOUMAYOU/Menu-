/* ═══════════════════════════════════════════════════════════
   Animations des bannières horaires — version aperçu (admin web).
   Reproduit les animations de l'app (eeuez-expo-ui/components/
   moments/AnimationsMoment.tsx) avec les mêmes réglages :
     renderMomentAnim(conteneur, { animation, c1, c2, vitesse, intensite, position })
   ═══════════════════════════════════════════════════════════ */
(function () {
  var CSS = [
    '.ma{position:absolute;inset:0;overflow:hidden;pointer-events:none}',
    '.ma *{position:absolute;pointer-events:none}',
    '@keyframes maLever{from{transform:translateY(70%) scale(.85)}to{transform:translateY(0) scale(1)}}',
    '@keyframes maCoucher{0%{transform:translateY(-10%)}100%{transform:translateY(55%)}}',
    '@keyframes maTourne{to{transform:rotate(360deg)}}',
    '@keyframes maPulse{0%,100%{transform:scale(1);opacity:.55}50%{transform:scale(1.18);opacity:.9}}',
    '@keyframes maNuage{from{transform:translateX(-140%)}to{transform:translateX(560%)}}',
    '@keyframes maScint{0%,100%{opacity:.15;transform:scale(.6)}50%{opacity:1;transform:scale(1)}}',
    '@keyframes maFilante{0%{opacity:0;transform:translate(0,0) rotate(-25deg)}8%{opacity:1}30%{opacity:0;transform:translate(-260px,120px) rotate(-25deg)}100%{opacity:0;transform:translate(-260px,120px) rotate(-25deg)}}',
    '@keyframes maVapeur{0%{opacity:0;transform:translate(0,0) scale(.6)}20%{opacity:.75}100%{opacity:0;transform:translate(14px,-120px) scale(1.6)}}',
    '@keyframes maBraise{0%{opacity:0;transform:translate(0,0)}15%{opacity:1}100%{opacity:0;transform:translate(var(--dx),-150px)}}',
    '@keyframes maConfetti{0%{transform:translate(0,-20px) rotate(0)}100%{transform:translate(var(--dx),190px) rotate(540deg)}}',
    '@keyframes maFlotte{0%,100%{transform:translateY(0)}50%{transform:translateY(-6px)}}',
  ].join('');
  var style = document.createElement('style'); style.textContent = CSS; document.head.appendChild(style);

  function rgba(hex, a) {
    var v = parseInt((hex || '#ffffff').slice(1), 16);
    return 'rgba(' + (v >> 16 & 255) + ',' + (v >> 8 & 255) + ',' + (v & 255) + ',' + a + ')';
  }
  // Pseudo-aléatoire déterministe : même rendu à chaque mise à jour de l'aperçu
  function alea(seed) { var x = Math.sin(seed * 9301 + 49297) * 233280; return x - Math.floor(x); }
  function el(parent, css) { var d = document.createElement('div'); d.style.cssText = css; parent.appendChild(d); return d; }

  function soleil(c, o, montant) {
    var cote = o.position === 'gauche' ? 'left:8%' : 'right:8%';
    var bloc = el(c, cote + ';bottom:-6%;width:46%;aspect-ratio:1;' + (montant ? 'animation:maLever ' + 3.2 * o.k + 's cubic-bezier(.2,.8,.2,1) forwards' : ''));
    el(bloc, 'inset:-35%;border-radius:50%;background:repeating-conic-gradient(' + rgba(o.c2, .35) + ' 0 8deg,transparent 8deg 22deg);animation:maTourne ' + 30 * o.k + 's linear infinite;-webkit-mask:radial-gradient(circle,#000 30%,transparent 70%);mask:radial-gradient(circle,#000 30%,transparent 70%)');
    el(bloc, 'inset:-18%;border-radius:50%;background:radial-gradient(circle,' + rgba(o.c1, .55) + ',transparent 65%);animation:maPulse ' + 4 * o.k + 's ease-in-out infinite');
    el(bloc, 'inset:18%;border-radius:50%;background:radial-gradient(circle at 40% 38%,#fff8,' + o.c1 + ' 55%);box-shadow:0 0 30px ' + rgba(o.c1, .8));
    return bloc;
  }
  function nuages(c0, o, n, haut) {
    // Zone à droite du texte : un nuage blanc derrière le titre le rendrait illisible
    var c = el(c0, 'top:0;bottom:0;right:0;' + (o.position === 'gauche' ? 'left:0;right:40%' : 'left:40%') + ';overflow:hidden;-webkit-mask:linear-gradient(90deg,transparent,#000 18%);mask:linear-gradient(90deg,transparent,#000 18%)');
    for (var i = 0; i < n; i++) {
      var t = 26 * o.k + i * 7, l = 50 + alea(i + 3) * 40;
      var n_ = el(c, 'top:' + (haut + alea(i) * 35) + '%;left:-30%;width:' + l + 'px;height:' + l * .38 + 'px;animation:maNuage ' + t + 's linear infinite;animation-delay:-' + alea(i + 9) * t + 's;opacity:' + (.55 + alea(i + 1) * .35));
      el(n_, 'inset:0;border-radius:999px;background:' + o.c2);
      el(n_, 'left:18%;bottom:30%;width:45%;height:120%;border-radius:50%;background:' + o.c2);
      el(n_, 'left:45%;bottom:20%;width:38%;height:100%;border-radius:50%;background:' + o.c2);
    }
  }

  var RENDUS = {
    lever_soleil: function (c, o) {
      el(c, 'left:0;right:0;bottom:0;height:45%;background:linear-gradient(to top,' + rgba(o.c1, .35) + ',transparent)');
      soleil(c, o, true);
    },
    soleil_zenith: function (c, o) {
      var b = soleil(c, o, false); b.style.bottom = 'auto'; b.style.top = '-12%';
      nuages(c, o, o.n, 50);
    },
    apres_midi: function (c, o) {
      var b = soleil(c, o, false); b.style.bottom = 'auto'; b.style.top = '4%'; b.style.width = '38%';
      nuages(c, o, o.n + 2, 10);
    },
    coucher_soleil: function (c, o) {
      el(c, 'left:0;right:0;bottom:0;height:55%;background:linear-gradient(to top,' + rgba(o.c1, .45) + ',transparent)');
      var b = soleil(c, o, false); b.style.bottom = '-20%';
      b.style.animation = 'maCoucher ' + 9 * o.k + 's ease-in-out infinite alternate';
      for (var i = 0; i < 3; i++) el(c, (o.position === 'gauche' ? 'left:6%' : 'right:6%') + ';bottom:' + (6 + i * 6) + '%;width:' + (40 - i * 10) + '%;height:2px;border-radius:2px;background:' + rgba(o.c2, .5 - i * .12));
    },
    nuit_etoilee: function (c, o) {
      var nb = [14, 26, 40][o.intensite - 1];
      for (var i = 0; i < nb; i++) {
        var s = 1.5 + alea(i) * 2.5;
        el(c, 'left:' + alea(i + 1) * 100 + '%;top:' + alea(i + 2) * 100 + '%;width:' + s + 'px;height:' + s + 'px;border-radius:50%;background:' + o.c2 + ';box-shadow:0 0 6px ' + o.c2 + ';animation:maScint ' + (1.6 + alea(i + 3) * 2.4) * o.k + 's ease-in-out infinite;animation-delay:-' + alea(i + 4) * 3 + 's');
      }
      for (var j = 0; j < o.intensite; j++) {
        el(c, 'left:' + (60 + alea(j + 20) * 40) + '%;top:' + (alea(j + 21) * 30) + '%;width:90px;height:2px;border-radius:2px;background:linear-gradient(90deg,' + o.c2 + ',transparent);animation:maFilante ' + (5 + j * 2.3) * o.k + 's ease-in infinite;animation-delay:' + j * 1.7 + 's');
      }
      var lune = el(c, (o.position === 'gauche' ? 'left:10%' : 'right:10%') + ';top:14%;width:26%;aspect-ratio:1;animation:maFlotte ' + 6 * o.k + 's ease-in-out infinite');
      el(lune, 'inset:-30%;border-radius:50%;background:radial-gradient(circle,' + rgba(o.c1, .35) + ',transparent 65%)');
      el(lune, 'inset:0;border-radius:50%;background:radial-gradient(circle at 35% 35%,#fff,' + o.c1 + ' 60%);box-shadow:inset -10px -6px 0 ' + rgba('#000000', .12));
      el(lune, 'left:52%;top:30%;width:16%;height:16%;border-radius:50%;background:' + rgba('#000000', .08));
      el(lune, 'left:30%;top:58%;width:11%;height:11%;border-radius:50%;background:' + rgba('#000000', .07));
    },
    vapeur: function (c, o) {
      var base = o.position === 'gauche' ? 18 : 70;
      el(c, 'left:' + (base - 12) + '%;bottom:-10%;width:30%;height:30%;border-radius:50%;background:radial-gradient(circle,' + rgba(o.c1, .45) + ',transparent 70%)');
      for (var i = 0; i < o.n + 3; i++) {
        var w = 18 + alea(i) * 16;
        el(c, 'left:' + (base + (alea(i + 1) - .5) * 14) + '%;bottom:4%;width:' + w + 'px;height:' + w * 1.6 + 'px;border-radius:50%;filter:blur(5px);background:' + rgba(o.c2, .7) + ';animation:maVapeur ' + (3 + alea(i + 2) * 2) * o.k + 's ease-out infinite;animation-delay:-' + alea(i + 3) * 4 + 's');
      }
    },
    braises: function (c, o) {
      el(c, 'left:0;right:0;bottom:0;height:35%;background:linear-gradient(to top,' + rgba(o.c1, .35) + ',transparent)');
      var nb = [10, 18, 28][o.intensite - 1];
      for (var i = 0; i < nb; i++) {
        var s = 2 + alea(i) * 3;
        var p = el(c, 'left:' + alea(i + 1) * 100 + '%;bottom:0;width:' + s + 'px;height:' + s + 'px;border-radius:50%;background:' + (i % 3 ? o.c1 : o.c2) + ';box-shadow:0 0 8px ' + o.c1 + ';animation:maBraise ' + (2.4 + alea(i + 2) * 2.5) * o.k + 's ease-out infinite;animation-delay:-' + alea(i + 3) * 4 + 's');
        p.style.setProperty('--dx', ((alea(i + 4) - .5) * 60) + 'px');
      }
    },
    confettis: function (c, o) {
      var couleurs = [o.c1, o.c2, '#f26a1b', '#1f8a4c', '#f7b500'];
      var nb = [12, 22, 34][o.intensite - 1];
      for (var i = 0; i < nb; i++) {
        var p = el(c, 'left:' + alea(i + 1) * 100 + '%;top:-8%;width:' + (5 + alea(i) * 4) + 'px;height:' + (8 + alea(i + 2) * 5) + 'px;border-radius:2px;background:' + couleurs[i % couleurs.length] + ';animation:maConfetti ' + (3 + alea(i + 3) * 2.5) * o.k + 's linear infinite;animation-delay:-' + alea(i + 5) * 5 + 's');
        p.style.setProperty('--dx', ((alea(i + 6) - .5) * 80) + 'px');
      }
    },
    aucune: function () {},
  };

  window.renderMomentAnim = function (conteneur, opts) {
    var o = {
      animation: opts.animation || 'aucune', c1: opts.c1 || '#ffd166', c2: opts.c2 || '#ffffff',
      intensite: Math.max(1, Math.min(3, +opts.intensite || 2)), position: opts.position || 'droite',
      k: { lente: 1.6, normale: 1, rapide: 0.6 }[opts.vitesse] || 1,
    };
    o.n = o.intensite + 1;
    conteneur.innerHTML = '';
    var c = el(conteneur, ''); c.className = 'ma';
    (RENDUS[o.animation] || RENDUS.aucune)(c, o);
  };
})();

/* Rendu complet d'une bannière (fond + voile + animation + textes) dans un
   élément .mb-rendu — utilisé par la liste et l'aperçu de l'éditeur. */
(function () {
  function echapper(t) { return String(t || '').replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
  window.renderBanniereMoment = function (el, b) {
    var fond = b.fond_type === 'image' && b.fond_image_url ? 'background-image:url(\'' + encodeURI(b.fond_image_url) + '\')'
      : b.fond_type === 'couleur' ? 'background:' + b.fond_couleur
      : 'background:linear-gradient(135deg,' + b.fond_degrade_debut + ',' + b.fond_degrade_fin + ')';
    var voile = b.fond_type === 'image' ? (b.voile_opacite || 0) / 100 : Math.min(.25, (b.voile_opacite || 0) / 200);
    el.style.setProperty('--voile', voile);
    var horaire = b.heure_debut && b.heure_fin ? b.heure_debut.replace(':', 'h') + ' – ' + b.heure_fin.replace(':', 'h') : '';
    el.innerHTML =
      '<div class="mb-fond" style="' + fond + '"></div><div class="mb-voile"></div><div class="mb-anim"></div>' +
      '<div class="mb-contenu" style="color:' + b.texte_couleur + '">' +
        '<div class="mb-haut">' +
          ((b.badge || b.icone) ? '<span class="mb-badge">' + (b.icone ? '<i data-lucide="' + echapper(b.icone) + '"></i>' : '') + echapper(b.badge) + '</span>' : '') +
          (horaire ? '<span class="mb-horaire">' + horaire + '</span>' : '') +
        '</div>' +
        '<div class="mb-titre">' + (echapper(b.titre) || 'Votre titre') + '</div>' +
        (b.sous_titre ? '<div class="mb-sous">' + echapper(b.sous_titre) + '</div>' : '') +
        '<span class="mb-bouton" style="background:' + b.bouton_fond_couleur + ';color:' + b.bouton_texte_couleur + '">' + echapper(b.bouton_texte || 'Voir les plats') + ' →</span>' +
      '</div>';
    window.renderMomentAnim(el.querySelector('.mb-anim'), {
      animation: b.animation, c1: b.anim_couleur_1, c2: b.anim_couleur_2,
      vitesse: b.anim_vitesse, intensite: b.anim_intensite, position: b.anim_position,
    });
    if (window.lucide) window.lucide.createIcons();
  };
})();
