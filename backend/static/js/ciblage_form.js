// Bloc « Ciblage » partagé (templates/admin_panel/_ciblage.html) :
// filtre et pastilles des pays, villes en pastilles, cercle + zones sur la carte.
// Requiert leaflet.js et cercle_map.js chargés avant.
(function () {
  // ── Pays : filtre + pastilles des pays cochés ──
  var liste = document.getElementById('pays-list');
  var chipsPays = document.getElementById('pays-chips');
  function norm(t) { return t.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase(); }
  document.getElementById('pays-filtre').addEventListener('input', function () {
    var q = norm(this.value.trim());
    liste.querySelectorAll('.pays-item').forEach(function (el) {
      el.style.display = !q || norm(el.dataset.nom).indexOf(q) !== -1 ? '' : 'none';
    });
  });
  function majPays() {
    chipsPays.innerHTML = '';
    liste.querySelectorAll('input:checked').forEach(function (cb) {
      var chip = document.createElement('span');
      chip.className = 'chip';
      chip.textContent = cb.parentElement.innerText.trim() + ' ';
      var x = document.createElement('button');
      x.type = 'button'; x.textContent = '×'; x.title = 'Retirer';
      x.onclick = function () { cb.checked = false; majPays(); };
      chip.appendChild(x);
      chipsPays.appendChild(chip);
    });
  }
  liste.addEventListener('change', majPays);
  majPays();

  // ── Villes : saisie libre en pastilles ──
  var saisie = document.getElementById('ville-saisie');
  var chipsVilles = document.getElementById('villes-chips');
  function brancherRetrait(chip) {
    chip.querySelector('button').onclick = function () { chip.remove(); };
  }
  chipsVilles.querySelectorAll('.chip').forEach(brancherRetrait);
  function ajouterVille() {
    var v = saisie.value.trim().replace(/\s+/g, ' ');
    if (!v) return;
    var deja = Array.prototype.some.call(chipsVilles.querySelectorAll('input'), function (i) {
      return norm(i.value) === norm(v);
    });
    if (!deja) {
      var chip = document.createElement('span');
      chip.className = 'chip';
      var hidden = document.createElement('input');
      hidden.type = 'hidden'; hidden.name = 'cible_villes'; hidden.value = v;
      chip.appendChild(hidden);
      chip.appendChild(document.createTextNode('📍 ' + v));
      var x = document.createElement('button');
      x.type = 'button'; x.textContent = '×'; x.title = 'Retirer';
      chip.appendChild(x);
      chipsVilles.appendChild(chip);
      brancherRetrait(chip);
    }
    saisie.value = '';
    saisie.focus();
  }
  document.getElementById('ville-ajout').addEventListener('click', ajouterVille);
  saisie.addEventListener('keydown', function (e) {
    if (e.key === 'Enter') { e.preventDefault(); ajouterVille(); }
  });

  // ── Cercle propre + zones cochées en référence ──
  var carte = initCercleMap({
    mapId: 'cercle-map', latId: 'cercle_lat', lonId: 'cercle_lon', rayonId: 'cercle_rayon_km',
    clearId: 'cercle-effacer', infoId: 'cercle-info',
  });
  var refs = {};
  function majZones() {
    document.querySelectorAll('input[name="cible_zones"]').forEach(function (cb) {
      if (cb.checked && !refs[cb.value]) {
        refs[cb.value] = carte.addReference(+cb.dataset.lat, +cb.dataset.lon, +cb.dataset.rayon, cb.dataset.nom);
      } else if (!cb.checked && refs[cb.value]) {
        carte.map.removeLayer(refs[cb.value]);
        delete refs[cb.value];
      }
    });
  }
  document.querySelectorAll('input[name="cible_zones"]').forEach(function (cb) { cb.addEventListener('change', majZones); });
  majZones();
})();
