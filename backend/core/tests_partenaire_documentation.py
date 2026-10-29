"""La documentation publique de l'API Partenaires dit-elle vrai ?

Ces tests confrontent la page /partenaires/documentation/ au comportement
RÉEL de l'API, pour qu'une évolution du code qui la rendrait fausse casse la
CI au lieu de tromper un intégrateur :
  • chaque exemple de réponse JSON a exactement les champs de la vraie réponse ;
  • statuts, motifs de refus, débits, plans, messages d'erreur cités existent ;
  • le webhook a la forme et la signature décrites ;
  • les exemples de code (Python, Node.js, cURL, PHP) sont EXÉCUTÉS tels
    quels contre un vrai serveur, avec les données d'exemple de la doc.
"""
import hashlib
import hmac
import html
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from unittest import mock, skipUnless

from django.test import LiveServerTestCase, TestCase, override_settings
from django.urls import Resolver404, resolve, reverse

from core.checkout_groupe import RestaurantExclu  # noqa: F401 — source des motifs
from core.models import Categorie, Commande, Partenaire, Plat, RestaurantProfile, User
from core.models_complements import GroupeComplement, OptionComplement
from core.models_livraison import PalierLivraison
from core.models_partenaire import APICredential, PLAN_BUSINESS, PLANS, PartenaireWebhookConfig
from core.tests_partenaire_api import _headers

CORE = Path(__file__).resolve().parent


def _donnees_de_la_doc():
    """Recrée EXACTEMENT les objets que les exemples de la doc supposent
    (restaurant 12, plat 45, option 22, coordonnées, paliers)."""
    cat = Categorie.objects.create(nom='Poissons (test doc)')
    patron = User.objects.create_user(username='grill', password='x', role='restaurant')
    resto = RestaurantProfile.objects.create(
        id=12, user=patron, nom='Le Grill du Wouri', ville='Douala', adresse='Rue Joss, Bonanjo',
        is_verified=True, is_open=True, frais_livraison=700, latitude=4.0435, longitude=9.692,
        plats_a_emporter_actifs=True, livraison_active=True,
    )
    PalierLivraison.objects.create(restaurant=resto, jusqu_a_km=3, prix=500)
    PalierLivraison.objects.create(restaurant=resto, jusqu_a_km=10, prix=1000)
    plat = Plat.objects.create(
        id=45, restaurant=resto, categorie=cat, nom='Poisson braisé', prix=4500,
        frais_livraison=500, is_available=True, is_visible=True, ingredients='Bar, tomate',
    )
    groupe = GroupeComplement.objects.create(id=8, plat=plat, nom='Accompagnement', obligatoire=True)
    OptionComplement.objects.create(id=21, groupe=groupe, nom='Plantain mûr', supplement=0)
    OptionComplement.objects.create(id=22, groupe=groupe, nom='Bâton de manioc', supplement=200)
    partenaire = Partenaire.objects.create(
        nom_commercial='SuperApp', contact_nom='Awa', contact_email='awa@superapp.cm',
        description_cas_usage='x', statut=Partenaire.STATUT_APPROUVE, plan=PLAN_BUSINESS,
    )
    credential, secret = APICredential.emettre(partenaire)
    return resto, plat, partenaire, credential, secret


def _article(doc, ancre):
    m = re.search(rf'<(?:article|section)[^>]*id="{ancre}"[^>]*>(.*?)</(?:article|section)>', doc, re.S)
    assert m, f'section #{ancre} absente de la doc'
    return m.group(1)


def _exemple_reponse(doc, ancre, code='2'):
    """Premier exemple JSON de réponse (statut {code}xx) d'un endpoint."""
    bloc = _article(doc, ancre)
    m = re.search(rf'<span class="s{code}">\d+</span>[^<]*</div>\s*<div class="code">.*?<pre[^>]*>(.*?)</pre>', bloc, re.S)
    assert m, f'pas d\'exemple de réponse dans #{ancre}'
    return json.loads(html.unescape(m.group(1)))


def _code(doc, ancre, langue):
    m = re.search(rf'data-lang="{langue}"><pre[^>]*>(.*?)</pre>', _article(doc, ancre), re.S)
    return html.unescape(m.group(1)) if m else None


def _cles(obj, prefixe=''):
    """Ensemble des chemins de clés (récursif ; 1er élément des listes)."""
    cles = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            cles.add(prefixe + k)
            cles |= _cles(v, prefixe + k + '.')
    elif isinstance(obj, list) and obj:
        cles |= _cles(obj[0], prefixe + '[].')
    return cles


class DocumentationVeraceTestCase(TestCase):
    def setUp(self):
        self.resto, self.plat, self.partenaire, self.credential, self.secret = _donnees_de_la_doc()
        self.doc = self.client.get(reverse('partenaire-documentation')).content.decode()

    def _api(self, method, path, payload=None):
        body = json.dumps(payload).encode() if payload is not None else b''
        kw = {'data': body, 'content_type': 'application/json'} if body else {}
        return getattr(self.client, method.lower())(
            path, **kw, **_headers(self.credential.api_key, self.secret, method, path, body))

    def _commande_doc(self):
        bloc = _code(self.doc, 'ep-commande-creer', 'curl')
        payload = json.loads(re.search(r"'(\{.*\})'", bloc).group(1))
        return payload, self._api('POST', '/api/partners/v1/commandes', payload)

    # ── Aucune trace de l'ancienne marque ────────────────────────────────
    def test_doc_n_affiche_plus_eeuez(self):
        self.assertNotIn('eeuez', self.doc.lower())

    # ── Chaque chemin cité existe, chaque route est documentée ───────────
    def test_chemins_documentes_existent(self):
        chemins = {c for c in re.findall(r'/api/partners/v1/[a-z/{}]*[a-z}]', self.doc) if '/schema' not in c}
        self.assertTrue(chemins)
        for chemin in chemins:
            concret = chemin.replace('{id}', '1')
            try:
                resolve(concret)
            except Resolver404:
                self.fail(f'La doc cite {chemin}, qui n\'existe pas')

    def test_chaque_route_est_documentee(self):
        from core import partner_urls
        for motif in partner_urls.urlpatterns:
            route = str(motif.pattern)
            if route.startswith('schema'):
                continue
            documente = '/api/partners/v1/' + route.replace('<int:id>', '{id}')
            self.assertIn(documente, self.doc, f'Route non documentée : {documente}')

    # ── Exemples de réponse = vraies réponses ────────────────────────────
    def _comparer(self, ancre, reel, exact=True):
        doc = _exemple_reponse(self.doc, ancre)
        cles_doc, cles_reelles = _cles(doc), _cles(reel)
        inventees = cles_doc - cles_reelles
        self.assertFalse(inventees, f'#{ancre} : champs documentés absents de la vraie réponse : {inventees}')
        if exact:
            oubliees = {c for c in cles_reelles - cles_doc}
            self.assertFalse(oubliees, f'#{ancre} : champs réels absents de l\'exemple : {oubliees}')

    def test_exemple_restaurants(self):
        self._comparer('ep-restaurants', self._api('GET', '/api/partners/v1/restaurants').json())

    def test_exemple_plats(self):
        self._comparer('ep-plats', self._api('GET', '/api/partners/v1/plats?restaurant=12').json())

    def test_exemple_categories(self):
        self._comparer('ep-categories', self._api('GET', '/api/partners/v1/categories').json())

    def test_exemple_creation_commande_et_montants(self):
        payload, resp = self._commande_doc()
        self.assertEqual(resp.status_code, 201, resp.content)
        reel = resp.json()
        self._comparer('ep-commande-creer', reel)
        # Les montants de l'exemple découlent des mêmes données : ils doivent
        # être ceux que l'API calcule réellement.
        exemple = _exemple_reponse(self.doc, 'ep-commande-creer')
        for champ in ('montant_total', 'frais_livraison', 'statut', 'emporter', 'paiement_confirme'):
            self.assertEqual(str(exemple[champ]), str(reel[champ]), champ)
        self.assertEqual(str(exemple['lignes'][0]['prix_unitaire']), str(reel['lignes'][0]['prix_unitaire']))
        prix_doc = _exemple_reponse(self.doc, 'ep-plats')[0]['prix_client']
        self.assertEqual(prix_doc, self.plat.prix_client)

    def test_exemple_refus_hors_zone(self):
        exemple = _exemple_reponse(self.doc, 'ep-commande-creer', code='4')
        payload, _ = self._commande_doc()
        payload.update(reference_externe='LOIN', latitude=4.5, longitude=10.5)
        resp = self._api('POST', '/api/partners/v1/commandes', payload)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json(), exemple)

    def test_idempotence_comme_documente(self):
        _, premiere = self._commande_doc()
        _, rejeu = self._commande_doc()
        self.assertEqual((premiere.status_code, rejeu.status_code), (201, 200))
        self.assertEqual(premiere.json()['id'], rejeu.json()['id'])

    def test_exemple_candidature(self):
        resp = self.client.post(reverse('partners:apply'), {
            'nom_commercial': 'X', 'contact_nom': 'Y', 'contact_email': 'y@x.cm',
            'description_cas_usage': 'z', 'plan_souhaite': 'croissance',
        })
        self.assertEqual(resp.status_code, 201)
        self._comparer('ep-apply', resp.json())
        self.assertEqual(resp.json()['message'], _exemple_reponse(self.doc, 'ep-apply')['message'])

    # ── Listes de valeurs ────────────────────────────────────────────────
    def test_statuts_documentes_identiques_au_modele(self):
        documentes = set(re.findall(r'<tr><td><code>(\w+)</code></td><td>[^<]+</td><td>(?:—|<span)', _article(self.doc, 'cycle')))
        reels = {code for code, _ in Commande._meta.get_field('statut').choices}
        self.assertEqual(documentes, reels)

    def test_motifs_documentes_identiques_au_code(self):
        source = (CORE / 'checkout_groupe.py').read_text()
        reels = set(re.findall(r"RestaurantExclu\(\s*'(\w+)'", source))
        # Motifs des créneaux, relayés tels quels en RestaurantExclu par construire_commande
        reels |= set(re.findall(r"HeureInvalide\(\s*'(\w+)'", (CORE / 'creneaux.py').read_text()))
        documentes = set(re.findall(r'<tr><td><code>(\w+)</code></td><td>', _article(self.doc, 'erreurs')))
        self.assertEqual(documentes, reels)

    def test_types_de_plat_documentes(self):
        bloc = _article(self.doc, 'ep-plats')
        texte = re.search(r'param-name">type_plat</span>.*?</p>', bloc, re.S).group(0)
        reels = {code for code, _ in Plat.TYPE_PLAT_CHOICES}
        self.assertEqual(set(re.findall(r'<code>(\w+)</code>', texte)) - {'type_plat_label'}, reels)

    def test_debits_et_tolerance_documentes(self):
        from django.conf import settings
        debits = settings.REST_FRAMEWORK['DEFAULT_THROTTLE_RATES']
        for scope in ('partner_catalog', 'partner_orders', 'partner_apply'):
            if debits.get(scope):
                self.assertIn(debits[scope], self.doc, scope)
        self.assertIn(f'± {settings.PARTNER_REQUEST_TIMESTAMP_TOLERANCE // 60} minutes', self.doc)

    def test_plans_documentes(self):
        for code, plan in PLANS.items():
            self.assertIn(f'?plan={code}', self.doc)
            self.assertIn(plan['label'], self.doc)

    def test_messages_d_erreur_cites_existent(self):
        sources = ''.join((CORE / f).read_text() for f in ('partner_auth.py', 'partner_views.py', 'permissions.py'))
        for message in ('Restaurant introuvable', 'Plat introuvable', 'Signature invalide.',
                        'Requête expirée', 'Clé API inconnue ou révoquée.'):
            self.assertIn(message, self.doc)
            self.assertIn(message, sources)

    def test_hash_du_corps_vide(self):
        self.assertIn(hashlib.sha256(b'').hexdigest(), self.doc)

    def test_exemple_de_message_signe_est_valide(self):
        m = re.search(r'<pre data-hl="off">(\d+)\|GET\|(\S+?)\|(\w{64})</pre>', self.doc)
        self.assertTrue(m)
        self.assertEqual(m.group(3), hashlib.sha256(b'').hexdigest())
        resolve(m.group(2).split('?')[0])

    # ── Webhook : forme, en-tête et recette de vérification ──────────────
    @mock.patch('core.partner_webhooks.http_requests.post')
    def test_webhook_conforme_a_la_doc(self, post):
        post.return_value = mock.Mock(ok=True, status_code=204)
        _, secret_webhook = PartenaireWebhookConfig.configurer(self.partenaire, 'https://x.cm/hook')
        _, resp = self._commande_doc()
        commande = Commande.objects.get(pk=resp.json()['id'])
        commande.statut = 'acceptee'
        commande.save()
        self.assertTrue(post.called)
        envoye = post.call_args.kwargs
        exemple = json.loads(html.unescape(re.search(r'<pre[^>]*>(\{\s*"commande_id".*?\})</pre>', _article(self.doc, 'webhooks'), re.S).group(1)))
        self.assertEqual(set(envoye['json']), set(exemple))
        self.assertEqual(envoye['json']['montant_total'], exemple['montant_total'])
        # Recette exacte de l'exemple Python de la doc (ligne `message = …`).
        python = _code(self.doc, 'webhooks', 'python')
        ligne = re.search(r"^\s*message = (f'.*')$", python, re.M).group(1)
        message = eval(ligne, {}, {'evt': envoye['json']})  # noqa: S307 — code de la doc, en test
        attendu = hmac.new(secret_webhook.encode(), message.encode(), hashlib.sha256).hexdigest()
        self.assertEqual(envoye['headers']['X-Menu-Signature'], attendu)
        self.assertIn('X-Menu-Signature', python)


@override_settings(DEBUG=False)
class ExemplesDeCodeExecutesTestCase(LiveServerTestCase):
    """Exécute les exemples de code de la doc tels quels contre un vrai serveur."""

    def setUp(self):
        self.resto, self.plat, self.partenaire, self.credential, self.secret = _donnees_de_la_doc()
        with override_settings(APP_BASE_URL=self.live_server_url):
            self.doc = self.client.get(reverse('partenaire-documentation')).content.decode()
        self.dossier = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dossier, True)
        self.env = {**os.environ, 'MENU_API_KEY': self.credential.api_key, 'MENU_SECRET': self.secret}
        # La commande suivie dans les exemples (« /commandes/981 ») doit exister.
        Commande.objects.create(id=981, restaurant=self.resto, partenaire=self.partenaire,
                                reference_externe='EXISTANTE', montant_total=1000)

    def _exemples(self, langue):
        demarrage = _code(self.doc, 'demarrage', langue)
        par_endpoint = [c for ancre in ('ep-restaurants', 'ep-restaurant', 'ep-plats', 'ep-plat', 'ep-categories',
                                         'ep-commande-creer', 'ep-commande') if (c := _code(self.doc, ancre, langue))]
        return demarrage, par_endpoint

    def test_exemples_python(self):
        demarrage, exemples = self._exemples('python')
        espace = {}
        with mock.patch.dict(os.environ, self.env):
            exec(compile(demarrage, 'doc:demarrage', 'exec'), espace)  # noqa: S102
            for i, code in enumerate(exemples):
                exec(compile(code, f'doc:python#{i}', 'exec'), espace)  # noqa: S102
        self.assertEqual(espace['commande']['statut'], 'en_attente')
        self.assertTrue(Commande.objects.filter(reference_externe='ORD-2026-000123').exists())

    @skipUnless(shutil.which('node'), 'Node.js absent')
    def test_exemples_node(self):
        demarrage, exemples = self._exemples('node')
        (self.dossier / 'menu.mjs').write_text(demarrage)
        corps = '\n'.join('{\n' + c + '\n}' for c in exemples)
        (self.dossier / 'run.mjs').write_text(
            'import { appel } from "./menu.mjs";\nconst cloturer = () => {};\n' + corps + '\nconsole.log("OK");\n')
        r = subprocess.run(['node', 'run.mjs'], cwd=self.dossier, env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('OK', r.stdout)

    @skipUnless(shutil.which('bash') and shutil.which('openssl') and shutil.which('curl'), 'bash/openssl/curl absents')
    def test_exemples_curl(self):
        demarrage, exemples = self._exemples('curl')
        definition = demarrage.split('\nmenu_api GET')[0]
        for code in [demarrage.splitlines()[-1]] + exemples:
            script = definition.replace('pk_sandbox_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx', self.credential.api_key).replace('votre-secret', self.secret) + '\n' + code
            r = subprocess.run(['bash', '-c', script], capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            reponse = json.loads(r.stdout)
            erreur = reponse.get('error') or reponse.get('detail') if isinstance(reponse, dict) else None
            self.assertIsNone(erreur, f'{code} → {r.stdout[:200]}')

    @skipUnless(shutil.which('php'), 'PHP absent')
    def test_exemples_php(self):
        demarrage, exemples = self._exemples('php')
        corps = demarrage + '\n' + '\n'.join(c.replace('<?php', '') for c in exemples) + '\necho "OK";\n'
        (self.dossier / 'run.php').write_text(corps)
        r = subprocess.run(['php', 'run.php'], cwd=self.dossier, env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(r.stdout.strip().endswith('OK'))
