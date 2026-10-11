"""Toutes les pages web rendues en conditions de PRODUCTION (DEBUG=False,
stockage statique « manifeste » après collectstatic).

En DEBUG=True Django tolère des erreurs qui deviennent des 500 en production
(fichier statique absent du manifeste…). Ce test visite chaque route GET de
l'admin, de l'espace restaurant, du portail partenaires et des pages
publiques, connecté avec le bon compte, et échoue sur toute erreur serveur.
"""
import shutil
import tempfile
import traceback

from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import URLPattern, URLResolver, get_resolver

from .models import (
    Banniere, Categorie, Commande, Conversation, Plat, RestaurantProfile, User, ZoneCiblage,
)
from .models_collecte import FormulaireCollecte
from .models_moments import BanniereMoment, MomentRepas
from .models_partenaire import Partenaire
from .models_publications import Publication
from .partner_portal_auth import SESSION_KEY
from .tests import NO_THROTTLE

STATIC_TEMP = tempfile.mkdtemp()
PROD = dict(
    DEBUG=False,
    ALLOWED_HOSTS=['testserver'],
    SECURE_SSL_REDIRECT=False,
    STATIC_ROOT=STATIC_TEMP,
    STORAGES={
        'default': {'BACKEND': 'core.storage.ASCIIFileSystemStorage'},
        'staticfiles': {'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage'},
    },
    REST_FRAMEWORK=NO_THROTTLE,
)
IGNORES = ('django-admin/', 'media/', 'api/')  # admin Django natif, médias, JSON (testé ailleurs)


def routes(resolver=None, prefixe=''):
    resolver = resolver or get_resolver()
    for p in resolver.url_patterns:
        motif = prefixe + str(p.pattern)
        if isinstance(p, URLResolver):
            yield from routes(p, motif)
        elif isinstance(p, URLPattern):
            yield motif, p


@override_settings(**PROD)
class PagesProductionTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with override_settings(**PROD):
            call_command('collectstatic', interactive=False, verbosity=0, clear=True)

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(STATIC_TEMP, ignore_errors=True)

    def setUp(self):
        self.admin = User.objects.create_user(username='a@p.cm', email='a@p.cm', password='x', role='admin',
                                              is_staff=True, is_superuser=True)
        self.resto_user = User.objects.create_user(username='r@p.cm', email='r@p.cm', password='x', role='restaurant')
        self.client_user = User.objects.create_user(username='c@p.cm', email='c@p.cm', password='x', role='client')
        self.resto = RestaurantProfile.objects.create(user=self.resto_user, nom='R', adresse='x', ville='Douala',
                                                      is_open=True, is_verified=True, commission_rate=10)
        cat = Categorie.objects.create(nom='Cat')
        self.plat = Plat.objects.create(restaurant=self.resto, categorie=cat, nom='Ndolé', prix=2000)
        self.commande = Commande.objects.create(client=self.client_user, restaurant=self.resto, montant_total=2000,
                                                paiement_confirme=True)
        self.conv = Conversation.objects.create(client=self.client_user, restaurant=self.resto, plat=self.plat)
        self.pub = Publication.objects.create(restaurant=self.resto, auteur=self.client_user, texte='Top', plat=self.plat)
        self.zone = ZoneCiblage.objects.create(nom='Z', latitude=4, longitude=9.7, rayon_km=2)
        self.banniere = Banniere.objects.create(nom_interne='B', titre='B')
        self.formulaire = FormulaireCollecte.objects.create(titre='F')
        self.bm = BanniereMoment.objects.create(nom_interne='M', titre='M', heure_debut='08:00', heure_fin='12:00')
        self.bm.moments.set(MomentRepas.objects.all()[:1])
        self.partenaire = Partenaire.objects.create(
            nom_commercial='SuperApp', contact_nom='Jean', contact_email='jean@superapp.cm',
            description_cas_usage='x', statut=Partenaire.STATUT_APPROUVE,
        )

    def url_de(self, motif):
        """Remplace les paramètres <int:pk>… par l'objet pertinent selon la route."""
        import re
        def pk_pour(nom):
            m = motif
            pour = [
                ('collecte', self.formulaire.pk), ('moments', self.bm.pk), ('zones', self.zone.pk),
                ('bannieres', self.banniere.pk), ('categories', Categorie.objects.first().pk),
                ('publication', self.pub.pk), ('conversation', self.conv.pk), ('messages', self.conv.pk),
                ('commande', self.commande.pk), ('cuisine', self.commande.pk), ('plat', self.plat.pk),
                ('dish', self.plat.pk), ('partenaire', self.partenaire.pk), ('restaurant', self.resto.pk),
                ('user', self.client_user.pk), ('livreur', self.client_user.pk),
            ]
            for mot, valeur in pour:
                if mot in m:
                    return valeur
            return self.resto.pk
        url = re.sub(r'<(?:int:)?(\w+)>', lambda x: str(pk_pour(x.group(1))), motif)
        url = re.sub(r'<(?:str|slug|uuid|path):\w+>', 'x', url)
        return None if ('(' in url or '^' in url or '$' in url) else '/' + url

    def visiter(self, client, filtre):
        self.bilan = {}
        erreurs = []
        for motif, p in routes():
            if not filtre(motif) or motif.startswith(IGNORES) or 'logout' in motif or 'deconnexion' in motif:
                continue  # (une déconnexion fermerait la session pour la suite du parcours)
            url = self.url_de(motif)
            if not url:
                continue
            try:
                r = client.get(url)
                self.bilan.setdefault(r.status_code, []).append(url)
                if r.status_code >= 500:
                    erreurs.append(f'{url} → {r.status_code}')
            except Exception as e:  # le client de test relance l'exception de la vue
                erreurs.append(f'{url} → {type(e).__name__}: {e}\n' + ''.join(traceback.format_exc().splitlines(True)[-4:]))
        return erreurs

    def test_espace_admin(self):
        c = Client()
        c.force_login(self.admin)
        erreurs = self.visiter(c, lambda m: m.startswith('admin-panel/') and not m.startswith('admin-panel/resto/'))
        # Garde-fou : les pages ont vraiment été rendues (pas seulement redirigées)
        self.assertGreaterEqual(len(self.bilan.get(200, [])), 50, self.bilan)
        self.assertFalse(erreurs, '\n'.join(erreurs))

    def test_espace_restaurant(self):
        c = Client()
        c.force_login(self.resto_user)
        erreurs = self.visiter(c, lambda m: m.startswith('admin-panel/resto/'))
        # Garde-fou : les pages ont vraiment été rendues (pas seulement redirigées)
        self.assertGreaterEqual(len(self.bilan.get(200, [])), 12, self.bilan)
        self.assertFalse(erreurs, '\n'.join(erreurs))

    def test_portail_partenaires_et_pages_publiques(self):
        c = Client()
        session = c.session
        session[SESSION_KEY] = self.partenaire.pk
        session.save()
        erreurs = self.visiter(c, lambda m: not m.startswith('admin-panel/'))
        # Garde-fou : les pages ont vraiment été rendues (pas seulement redirigées)
        self.assertGreaterEqual(len(self.bilan.get(200, [])), 12, self.bilan)
        self.assertFalse(erreurs, '\n'.join(erreurs))

    def test_api_navigable_et_documentation(self):
        """Le navigateur reçoit l'API « navigable » de DRF (HTML + statiques)."""
        c = Client()
        c.force_login(self.client_user)
        erreurs = []
        for url in ['/api/client/plats', '/api/client/categories', '/api/client/restaurants',
                    '/api/partners/v1/', '/api/partners/v1/schema/', '/api/partners/v1/docs/']:
            try:
                r = c.get(url, HTTP_ACCEPT='text/html')
                if r.status_code >= 500:
                    erreurs.append(f'{url} → {r.status_code}')
            except Exception as e:
                erreurs.append(f'{url} → {type(e).__name__}: {e}')
        self.assertFalse(erreurs, '\n'.join(erreurs))


class ManifestePerimeTests(TestCase):
    """Reproduit la panne de production : un fichier statique ajouté au code
    mais absent du manifeste (collectstatic non relancé sur le serveur)."""

    def setUp(self):
        self.racine = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.racine, True)

    def _perimer(self, reglages, fichier):
        import json
        import os
        with override_settings(**reglages):
            call_command('collectstatic', interactive=False, verbosity=0, clear=True)
        chemin = os.path.join(self.racine, 'staticfiles.json')
        manifeste = json.load(open(chemin))
        manifeste['paths'].pop(fichier)
        json.dump(manifeste, open(chemin, 'w'))
        for f in os.listdir(os.path.join(self.racine, os.path.dirname(fichier))):  # fichier jamais copié
            if f.startswith(os.path.basename(fichier).split('.')[0]):
                os.remove(os.path.join(self.racine, os.path.dirname(fichier), f))

    def _reglages(self, backend):
        return {**PROD, 'STATIC_ROOT': self.racine,
                'STORAGES': {'default': {'BACKEND': 'core.storage.ASCIIFileSystemStorage'},
                             'staticfiles': {'BACKEND': backend}}}

    def test_ancien_stockage_strict_plantait(self):
        reglages = self._reglages('whitenoise.storage.CompressedManifestStaticFilesStorage')
        self._perimer(reglages, 'css/partenaires.css')
        with override_settings(**reglages):
            from django.contrib.staticfiles.storage import staticfiles_storage
            staticfiles_storage._setup() if hasattr(staticfiles_storage, '_setup') else None
            with self.assertRaises(ValueError):
                Client().get('/partenaires/documentation/')

    def test_stockage_tolerant_affiche_la_page_et_check_previent(self):
        reglages = self._reglages('core.storage.ManifesteTolerantStorage')
        self._perimer(reglages, 'css/partenaires.css')
        with override_settings(**reglages):
            with self.assertLogs('core.statiques', 'WARNING'):
                r = Client().get('/partenaires/documentation/')
            self.assertEqual(r.status_code, 200)
            self.assertContains(r, '/static/css/partenaires.css')
            from .checks import statiques_absents_du_manifeste
            alertes = statiques_absents_du_manifeste(None)
            self.assertEqual(alertes[0].id, 'core.W002')
            self.assertIn('css/partenaires.css', alertes[0].msg)
