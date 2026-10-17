"""Accueil, page Plats et fil : d'abord à moins de 15 km, puis le reste de la
ville, puis le reste du pays — jamais un autre pays. La recherche porte sur tout."""
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from .models import Categorie, Plat, RestaurantProfile, User
from .models_publications import Publication
from .zone_client import PAYS, PROCHE, VILLE, calculer_zone

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'tests-zone'}}
DOUALA = {'lat': 4.05, 'lon': 9.70}


def resto(nom, ville, lat, lon, pays='Cameroun'):
    patron = User.objects.create_user(username=f'{nom}@r', password='x', role='restaurant')
    r = RestaurantProfile.objects.create(user=patron, nom=nom, adresse='-', ville=ville, pays=pays,
                                         latitude=lat, longitude=lon, is_open=True, is_verified=True)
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
        self.yaounde = resto('Yaounde', 'Yaoundé', 3.848, 11.502)      # ≈ 200 km, même pays
        self.abidjan = resto('Abidjan', 'Abidjan', 5.35, -4.00, pays="Côte d'Ivoire")  # autre pays
        self.client_user = User.objects.create_user(username='c', password='x', role='client', ville='Yaoundé')
        self.api = APIClient()
        self.api.force_authenticate(self.client_user)

    def test_niveaux_de_la_zone(self):
        zone = calculer_zone(list(RestaurantProfile.objects.all()), **DOUALA)
        self.assertEqual((zone.ville, zone.pays), ('douala', 'CM'))
        self.assertEqual(zone.niveaux, {self.centre.id: PROCHE, self.bonaberi.id: PROCHE,
                                        self.peripherie.id: VILLE, self.yaounde.id: PAYS})
        self.assertFalse(zone.contient(self.abidjan.id))

    def test_sans_position_ville_du_profil_d_abord(self):
        rep = self.api.get('/api/client/restaurants').json()
        self.assertEqual([r['nom'] for r in rep if r['dans_zone']][0], 'Yaounde')
        self.assertEqual({r['nom'] for r in rep if r['dans_zone']}, {'Yaounde', 'Centre', 'Bonaberi', 'Peripherie'})

    def test_restaurants_par_niveau_puis_distance(self):
        rep = self.api.get('/api/client/restaurants', DOUALA).json()
        self.assertEqual([(r['nom'], r['dans_zone']) for r in rep], [
            ('Centre', True), ('Bonaberi', True), ('Peripherie', True), ('Yaounde', True), ('Abidjan', False)])

    def test_plats_par_niveau_et_jamais_un_autre_pays(self):
        rep = self.api.get('/api/client/plats', DOUALA).json()
        noms = [p['nom'] for p in rep]
        self.assertEqual(set(noms[:2]), {'Plat Centre', 'Plat Bonaberi'})   # 15 km (ordre pondéré)
        self.assertEqual(noms[2:], ['Plat Peripherie', 'Plat Yaounde', 'Plat Abidjan'])
        self.assertEqual([p['dans_zone'] for p in rep], [True, True, True, True, False])

    def test_recherche_porte_sur_tous_les_pays(self):
        rep = self.api.get('/api/client/plats', {**DOUALA, 'q': 'Abidjan'}).json()
        self.assertEqual([(p['nom'], p['dans_zone']) for p in rep], [('Plat Abidjan', False)])

    def test_pour_vous_par_niveau_sans_autre_pays(self):
        rep = self.api.get('/api/client/recommandations', DOUALA).json()
        self.assertEqual(rep['zone'], 'ok')
        noms = [p['nom'] for p in rep['plats']]
        self.assertEqual(noms[2:], ['Plat Peripherie', 'Plat Yaounde'])
        self.assertNotIn('Abidjan', [r['nom'] for r in rep['restaurants']])

    def test_fil_par_niveau_sans_autre_pays_puis_repli_si_vide(self):
        rep = self.api.get('/api/client/publications/feed', {**DOUALA, 'taille': 20}).json()
        self.assertEqual(rep['zone'], 'ok')
        textes = [p['texte'] for p in rep['resultats']]
        self.assertEqual(set(textes[:2]), {'Pub Centre', 'Pub Bonaberi'})
        self.assertEqual(textes[2:], ['Pub Peripherie', 'Pub Yaounde'])
        # Au Ghana (pays envoyé par l'app) : aucun restaurant dans le pays →
        # publications de partout, signalé à l'app
        rep = self.api.get('/api/client/publications/feed', {'lat': 5.60, 'lon': -0.19, 'pays': 'GH', 'taille': 20}).json()
        self.assertEqual((rep['zone'], len(rep['resultats'])), ('vide', 5))

    def test_pays_inconnu_deduit_du_restaurant_le_plus_proche(self):
        zone = calculer_zone(list(RestaurantProfile.objects.all()), lat=5.40, lon=-3.95)  # près d'Abidjan, à 20 km
        self.assertEqual((zone.pays, zone.ids), ('CI', {self.abidjan.id}))

    def test_pays_sans_restaurant_zone_vide(self):
        zone = calculer_zone(list(RestaurantProfile.objects.all()), pays='GH')
        self.assertTrue(zone.vide)

    def test_fil_anonyme_sans_position(self):
        rep = APIClient().get('/api/client/publications/feed').json()
        self.assertEqual((rep['zone'], len(rep['resultats'])), ('inconnue', 5))

    def test_pays_envoye_par_l_app_sans_position(self):
        rep = APIClient().get('/api/client/restaurants', {'pays': 'CI'}).json()
        self.assertEqual([r['nom'] for r in rep if r['dans_zone']], ['Abidjan'])

    def test_proximite_favorise_les_plus_proches_dans_un_niveau(self):
        from django.utils import timezone
        from .recommendation_publications import _ordre_classe
        loin = resto('Loin', 'Bonabéri', 4.15, 9.68)  # ≈ 11 km, même niveau « 15 km »
        zone = calculer_zone(list(RestaurantProfile.objects.all()), **DOUALA)
        premiers = []
        for graine in range(60):  # tirage aléatoire : on compare sur de nombreux utilisateurs
            ordre, _ = _ordre_classe(None, f'u{graine}', 1, timezone.now(), zone)
            premiers.append(Publication.objects.get(pk=ordre[0]).restaurant_id)
        self.assertGreater(premiers.count(self.centre.id), premiers.count(loin.id))
