"""Budget de requêtes SQL : le nombre de requêtes des endpoints chargés à
l'ouverture de l'app ne doit PAS grandir avec le volume de données (anti N+1).

Mesuré sur deux volumes (4 puis 8 restaurants) : un écart signale une requête
par élément. Les budgets absolus laissent une marge pour les évolutions.
"""
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from .models import (
    Abonnement, AdresseLivraison, Categorie, Commande, Conversation, Favori, LigneCommande,
    Message, Plat, PlatNote, RestaurantProfile, User,
)
from .models_publications import Publication
from .tests import NO_THROTTLE

BUDGETS = {
    '/api/client/restaurants': 10,
    '/api/client/plats': 12,
    '/api/client/recommandations?limit=20': 30,
    '/api/client/favoris': 16,
    '/api/client/favoris?champs=ids': 3,
    '/api/client/abonnements': 10,
    '/api/client/abonnements?champs=ids': 3,
    '/api/client/commandes/': 45,
    '/api/client/conversations': 18,
    '/api/sync': 3,
}


@override_settings(REST_FRAMEWORK=NO_THROTTLE)
class BudgetRequetesTests(TestCase):
    def seed(self, n_restos, plats_par_resto):
        cats = [Categorie.objects.create(nom=f'C{i}', icone='pizza') for i in range(6)]
        self.client_user = User.objects.create_user(username='b@b.cm', email='b@b.cm', password='x', role='client', ville='Douala', pays_code='CM')
        autres = [User.objects.create_user(username=f'u{i}@b.cm', email=f'u{i}@b.cm', password='x', role='client') for i in range(5)]
        plats = []
        for r in range(n_restos):
            ru = User.objects.create_user(username=f'r{r}@b.cm', email=f'r{r}@b.cm', password='x', role='restaurant')
            resto = RestaurantProfile.objects.create(user=ru, nom=f'R{r}', adresse='x', ville='Douala', is_open=True,
                                                     is_verified=True, commission_rate=10, latitude=4.05, longitude=9.7)
            for p in range(plats_par_resto):
                plats.append(Plat.objects.create(restaurant=resto, categorie=cats[p % 6], nom=f'P{r}-{p}', prix=1000 + p))
            Abonnement.objects.create(client=self.client_user, restaurant=resto)
        for i, p in enumerate(plats):
            for u in autres[: (i % 4) + 1]:
                PlatNote.objects.create(plat=p, client=u, note=4)
            if i % 3 == 0:
                Favori.objects.create(client=self.client_user, plat=p)
        for i in range(15):
            p = plats[i]
            c = Commande.objects.create(client=self.client_user, restaurant=p.restaurant, statut='livree',
                                        montant_total=3000, paiement_confirme=True)
            LigneCommande.objects.create(commande=c, plat=p, quantite=2, prix_unitaire=1000)
            LigneCommande.objects.create(commande=c, plat=plats[i + 1], quantite=1, prix_unitaire=1000)
        for i in range(12):
            Publication.objects.create(restaurant=plats[i].restaurant, auteur=autres[i % 5], texte='Super', plat=plats[i], statut='publiee')
        for i in range(6):
            conv = Conversation.objects.create(client=self.client_user, restaurant=plats[i].restaurant, plat=plats[i])
            for j in range(10):
                Message.objects.create(conversation=conv, sender='client' if j % 2 else 'restaurant', texte='hello')
        for i in range(3):
            AdresseLivraison.objects.create(client=self.client_user, label=f'A{i}', adresse='x', latitude=4.05, longitude=9.7)
        self.plat = plats[0]
        self.conv = Conversation.objects.first()

    def compter(self):
        api = APIClient()
        api.force_authenticate(self.client_user)
        resultat = {}
        for url in BUDGETS:
            with CaptureQueriesContext(connection) as ctx:
                self.assertEqual(api.get(url).status_code, 200, url)
            resultat[url] = len(ctx.captured_queries)
        return resultat

    def test_requetes_constantes_et_dans_le_budget(self):
        self.seed(4, 6)
        petit = self.compter()
        for m in [Message, Conversation, LigneCommande, Commande, Publication, Favori, PlatNote, Abonnement,
                  AdresseLivraison, Plat, RestaurantProfile, Categorie]:
            m.objects.all().delete()
        User.objects.all().delete()
        self.seed(8, 6)
        grand = self.compter()
        for url, budget in BUDGETS.items():
            self.assertLessEqual(grand[url], petit[url] + 1, f'{url} : {petit[url]} → {grand[url]} requêtes (N+1 ?)')
            self.assertLessEqual(grand[url], budget, f'{url} : {grand[url]} requêtes > budget {budget}')

    def test_reponses_api_compressees(self):
        self.seed(4, 6)
        r = APIClient().get('/api/client/plats', HTTP_ACCEPT_ENCODING='gzip')
        self.assertEqual(r.get('Content-Encoding'), 'gzip')
        # Les pages HTML (jetons CSRF) ne sont jamais compressées (BREACH)
        self.assertIsNone(self.client.get('/admin-panel/login/', HTTP_ACCEPT_ENCODING='gzip').get('Content-Encoding'))


@override_settings(REST_FRAMEWORK=NO_THROTTLE,
                   CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'feed'}})
class FilPublicationsTests(TestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.client_user = User.objects.create_user(username='f@f.cm', email='f@f.cm', password='x', role='client')
        ru = User.objects.create_user(username='fr@f.cm', email='fr@f.cm', password='x', role='restaurant')
        resto = RestaurantProfile.objects.create(user=ru, nom='R', adresse='x', ville='Douala', is_open=True,
                                                 is_verified=True, commission_rate=10)
        plat = Plat.objects.create(restaurant=resto, nom='P', prix=1000)
        self.nb = 34
        for i in range(self.nb):
            Publication.objects.create(restaurant=resto, auteur=self.client_user, texte=f'Pub {i}', plat=plat, statut='publiee')

    def test_pages_de_10_sans_doublon_et_suites_peu_couteuses(self):
        api = APIClient()
        api.force_authenticate(self.client_user)
        vus, curseur, page, requetes = [], None, 1, []
        while True:
            with CaptureQueriesContext(connection) as ctx:
                data = api.get('/api/client/publications/feed', {'page': page, 'taille': 10, 'curseur': curseur or ''}).json()
            requetes.append(len(ctx.captured_queries))
            vus += [p['id'] for p in data['resultats']]
            self.assertLessEqual(len(data['resultats']), 10)
            curseur, page = data['curseur'], page + 1
            if not data['a_suivant']:
                break
        self.assertEqual(len(vus), self.nb)            # tout le fil est atteignable
        self.assertEqual(len(set(vus)), self.nb)       # aucun doublon d'une page à l'autre
        self.assertEqual(page - 1, 4)                  # 34 publications → 4 pages (10+10+10+4)
        # Page 1 : classement complet ; pages suivantes : ordre en cache
        self.assertLess(max(requetes[1:]), requetes[0])
