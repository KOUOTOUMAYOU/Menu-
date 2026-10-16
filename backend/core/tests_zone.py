"""Accueil et page Plats : seulement la zone du client (sa ville + 15 km),
les plus proches favorisés ; la recherche porte sur tout."""
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from .models import Categorie, Plat, RestaurantProfile, User
from .models_publications import Publication
from .zone_client import calculer_zone

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'tests-zone'}}
DOUALA = {'lat': 4.05, 'lon': 9.70}


def resto(nom, ville, lat, lon):
    patron = User.objects.create_user(username=f'{nom}@r', password='x', role='restaurant')
    r = RestaurantProfile.objects.create(user=patron, nom=nom, adresse='-', ville=ville, latitude=lat, longitude=lon,
                                         is_open=True, is_verified=True)
    Plat.objects.create(restaurant=r, categorie=Categorie.objects.get_or_create(nom='C')[0], nom=f'Plat {nom}',
                        prix=2000, is_available=True, is_visible=True)
    Publication.objects.create(restaurant=r, texte=f'Pub {nom}', statut='publiee')
    return r


@override_settings(CACHES=LOCMEM)
class ZoneClientTests(TestCase):
    def setUp(self):
        cache.clear()
        self.centre = resto('Centre', 'Douala', 4.05, 9.70)            # 0 km
        self.bonaberi = resto('Bonaberi', 'Bonabéri', 4.10, 9.63)      # ≈ 9 km, autre commune
        self.peripherie = resto('Peripherie', 'Douala', 3.95, 9.85)    # ≈ 20 km, mais à Douala
        self.yaounde = resto('Yaounde', 'Yaoundé', 3.848, 11.502)      # ≈ 200 km
        self.client_user = User.objects.create_user(username='c', password='x', role='client', ville='Yaoundé')
        self.api = APIClient()
        self.api.force_authenticate(self.client_user)

    def test_zone_position_rayon_et_ville_deduite(self):
        zone = calculer_zone(list(RestaurantProfile.objects.all()), **DOUALA)
        self.assertEqual(zone.ids, {self.centre.id, self.bonaberi.id, self.peripherie.id})
        self.assertEqual(zone.ville, 'douala')

    def test_sans_position_ville_du_profil(self):
        rep = self.api.get('/api/client/restaurants').json()
        self.assertEqual({r['nom'] for r in rep if r['dans_zone']}, {'Yaounde'})

    def test_position_prime_sur_le_profil(self):
        rep = self.api.get('/api/client/restaurants', DOUALA).json()
        self.assertEqual([r['nom'] for r in rep if r['dans_zone']], ['Centre', 'Bonaberi', 'Peripherie'])  # plus proches d'abord
        self.assertEqual(rep[-1]['nom'], 'Yaounde')
        self.assertFalse(rep[-1]['dans_zone'])

    def test_plats_de_la_zone_d_abord_et_marques(self):
        rep = self.api.get('/api/client/plats', DOUALA).json()
        marques = [(p['nom'], p['dans_zone']) for p in rep]
        self.assertEqual(marques[-1], ('Plat Yaounde', False))
        self.assertTrue(all(dz for _, dz in marques[:3]))

    def test_recherche_porte_sur_tous_les_restaurants(self):
        rep = self.api.get('/api/client/plats', {**DOUALA, 'q': 'Yaounde'}).json()
        self.assertEqual([(p['nom'], p['dans_zone']) for p in rep], [('Plat Yaounde', False)])

    def test_pour_vous_limite_a_la_zone(self):
        rep = self.api.get('/api/client/recommandations', DOUALA).json()
        self.assertEqual(rep['zone'], 'ok')
        self.assertNotIn('Plat Yaounde', [p['nom'] for p in rep['plats']])
        self.assertNotIn('Yaounde', [r['nom'] for r in rep['restaurants']])

    def test_fil_limite_a_la_zone_puis_repli_si_vide(self):
        rep = self.api.get('/api/client/publications/feed', {**DOUALA, 'taille': 20}).json()
        self.assertEqual(rep['zone'], 'ok')
        self.assertEqual({p['texte'] for p in rep['resultats']}, {'Pub Centre', 'Pub Bonaberi', 'Pub Peripherie'})
        # Garoua : aucun restaurant → publications de partout, signalé à l'app
        rep = self.api.get('/api/client/publications/feed', {'lat': 9.30, 'lon': 13.39, 'taille': 20}).json()
        self.assertEqual(rep['zone'], 'vide')
        self.assertEqual(len(rep['resultats']), 4)

    def test_fil_anonyme_sans_position(self):
        rep = APIClient().get('/api/client/publications/feed').json()
        self.assertEqual((rep['zone'], len(rep['resultats'])), ('inconnue', 4))

    def test_proximite_favorise_les_plus_proches_dans_le_fil(self):
        from .recommendation_publications import _ordre_classe
        from django.utils import timezone
        zone = calculer_zone(list(RestaurantProfile.objects.all()), **DOUALA)
        premiers = []
        for graine in range(60):  # tirage aléatoire : on compare sur de nombreux utilisateurs
            ordre, _ = _ordre_classe(None, f'u{graine}', 1, timezone.now(), zone)
            premiers.append(Publication.objects.get(pk=ordre[0]).restaurant_id)
        self.assertGreater(premiers.count(self.centre.id), premiers.count(self.peripherie.id))
