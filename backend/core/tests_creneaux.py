"""Créneaux de livraison : horaires du restaurant et des plats, commandes
programmées (core/creneaux.py, checkout_groupe.construire_commande).

L'heure est figée (patch de timezone.now) : lundi 26/10/2026, 09:00 UTC,
soit 10:00 à Douala (UTC+1) et 09:00 à Dakar (UTC+0).
"""
from datetime import datetime, time, timedelta, timezone as dt_timezone
from unittest import mock

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core import creneaux
from core.models import Categorie, Commande, CreneauLivraison, Plat, RestaurantProfile, User
from core.models_livraison import ParametrageLivraison

MAINTENANT = datetime(2026, 10, 26, 9, 0, tzinfo=dt_timezone.utc)  # lundi
LUN, MAR, DIM = 0, 1, 6

NO_THROTTLE = {
    'DEFAULT_AUTHENTICATION_CLASSES': ('rest_framework_simplejwt.authentication.JWTAuthentication',),
    'DEFAULT_THROTTLE_CLASSES': (), 'DEFAULT_THROTTLE_RATES': {},
}

RESTO = (4.0, 9.0)
CLIENT_PROCHE = (4.0, 9.01)


def _c(jour, debut, fin):
    return {'jour': jour, 'debut': time(*debut), 'fin': time(*fin)}


def heure_locale(jour_offset, h, m=0, decalage=1):
    """Instant aware : lundi 26/10 + jour_offset, à h:m heure locale UTC+decalage."""
    return datetime(2026, 10, 26, h, m, tzinfo=dt_timezone(timedelta(hours=decalage))) + timedelta(days=jour_offset)


class HoraireTest(TestCase):
    def test_sans_creneau_toute_heure(self):
        self.assertIsNone(creneaux.horaire_de([]))
        self.assertTrue(creneaux.contient(None, 1234))

    def test_creneau_simple_et_fusion(self):
        h = creneaux.horaire_de([_c(LUN, (12, 0), (15, 0)), _c(LUN, (14, 0), (16, 0))])
        self.assertEqual(h, [(12 * 60, 16 * 60)])

    def test_creneau_passant_minuit(self):
        h = creneaux.horaire_de([_c(LUN, (22, 0), (2, 0))])
        self.assertEqual(h, [(22 * 60, 26 * 60)])
        self.assertTrue(creneaux.contient(h, creneaux.JOUR + 60))  # mardi 01:00

    def test_dimanche_soir_deborde_sur_lundi(self):
        h = creneaux.horaire_de([_c(DIM, (22, 0), (2, 0))])
        self.assertEqual(h, [(0, 120), (6 * creneaux.JOUR + 22 * 60, creneaux.SEMAINE)])
        self.assertEqual(creneaux.plages_par_jour(h), [{'jour': DIM, 'debut': '22:00', 'fin': '02:00'}])

    def test_journee_entiere(self):
        h = creneaux.horaire_de([_c(MAR, (0, 0), (0, 0))])
        self.assertEqual(h, [(creneaux.JOUR, 2 * creneaux.JOUR)])
        self.assertEqual(creneaux.plages_par_jour(h), [{'jour': MAR, 'debut': '00:00', 'fin': '00:00'}])

    def test_intersection(self):
        a = creneaux.horaire_de([_c(LUN, (11, 0), (15, 0)), _c(LUN, (18, 0), (23, 0))])
        b = creneaux.horaire_de([_c(LUN, (12, 0), (19, 0))])
        self.assertEqual(creneaux.intersection(a, b), [(12 * 60, 15 * 60), (18 * 60, 19 * 60)])
        self.assertEqual(creneaux.intersection(None, b), b)
        self.assertEqual(creneaux.intersection(a, None), a)

    def test_plages_aller_retour(self):
        source = [_c(LUN, (12, 0), (15, 0)), _c(LUN, (19, 0), (22, 30)), _c(MAR, (23, 0), (1, 0))]
        plages = creneaux.plages_par_jour(creneaux.horaire_de(source))
        self.assertEqual(plages, [
            {'jour': LUN, 'debut': '12:00', 'fin': '15:00'},
            {'jour': LUN, 'debut': '19:00', 'fin': '22:30'},
            {'jour': MAR, 'debut': '23:00', 'fin': '01:00'},
        ])
        self.assertEqual(creneaux.horaire_de(plages_vers_creneaux(plages)), creneaux.horaire_de(source))


def plages_vers_creneaux(plages):
    return [_c(p['jour'], map(int, p['debut'].split(':')), map(int, p['fin'].split(':'))) for p in plages]


@mock.patch('django.utils.timezone.now', lambda: MAINTENANT)
class EvaluationTest(TestCase):
    def setUp(self):
        patron = User.objects.create_user(username='r', password='x', role='restaurant')
        self.resto = RestaurantProfile.objects.create(
            user=patron, nom='Chez Midi', ville='Douala', adresse='A', temps_livraison_moyen=30,
        )
        CreneauLivraison.objects.create(restaurant=self.resto, jour=LUN, debut=time(12), fin=time(15))
        CreneauLivraison.objects.create(restaurant=self.resto, jour=MAR, debut=time(12), fin=time(15))
        cat = Categorie.objects.create(nom='Plats')
        self.plat = Plat.objects.create(restaurant=self.resto, categorie=cat, nom='Ndolé', prix=2000)

    def test_hors_creneau_puis_prochain(self):
        h = creneaux.horaire_restaurant(self.resto)
        self.assertFalse(creneaux.livrable_a(self.resto, h))
        self.assertEqual(creneaux.prochain_creneau(self.resto, h), heure_locale(0, 12))

    def test_fuseau_du_pays(self):
        """12:00–15:00 à Dakar = 12:00–15:00 heure de Dakar (UTC+0), pas de Douala."""
        self.resto.pays = 'Sénégal'
        self.resto.save()
        h = creneaux.horaire_restaurant(self.resto)
        self.assertEqual(creneaux.decalage_minutes(self.resto), 0)
        self.assertTrue(creneaux.livrable_a(self.resto, h, heure_locale(0, 12, 30, decalage=0)))
        # 12:30 à Douala = 11:30 à Dakar : pas encore ouvert
        self.assertFalse(creneaux.livrable_a(self.resto, h, heure_locale(0, 12, 30, decalage=1)))

    def test_heures_proposees(self):
        heures = creneaux.heures_proposees(self.resto, creneaux.horaire_restaurant(self.resto))
        self.assertEqual(heures[0], heure_locale(0, 12))
        self.assertEqual(heures[11], heure_locale(0, 14, 45))
        self.assertEqual(heures[12], heure_locale(1, 12))  # mardi
        # Lundi et mardi seulement : l'horizon (lundi prochain 10:00) s'arrête avant 12:00
        self.assertEqual(len(heures), 12 * 2)

    def test_heures_proposees_respectent_le_delai(self):
        with mock.patch('django.utils.timezone.now', lambda: heure_locale(0, 13, 5)):
            heures = creneaux.heures_proposees(self.resto, creneaux.horaire_restaurant(self.resto))
        self.assertEqual(heures[0], heure_locale(0, 13, 45))  # 13:05 + 30 min → 13:35 → 13:45

    def test_plat_avec_ses_propres_horaires(self):
        CreneauLivraison.objects.create(plat=self.plat, jour=LUN, debut=time(14), fin=time(18))
        h = creneaux.horaire_plats(self.resto, [self.plat])
        self.assertEqual(h, [(14 * 60, 15 * 60)])  # intersection avec 12–15

    def test_verifier(self):
        plats = [self.plat]
        with self.assertRaises(creneaux.HeureInvalide) as e:
            creneaux.verifier(self.resto, plats, None)
        self.assertEqual(e.exception.motif, 'hors_creneau')
        self.assertIn("aujourd'hui à 12:00", e.exception.message)

        self.assertEqual(creneaux.verifier(self.resto, plats, heure_locale(0, 12, 30)), heure_locale(0, 12, 30))
        for refusee, motif in [
            (heure_locale(0, 10, 15), 'heure_invalide'),   # délai de préparation non tenu
            (heure_locale(0, 16), 'hors_creneau'),
            (heure_locale(8, 12, 30), 'heure_invalide'),   # au-delà de 7 jours
        ]:
            with self.assertRaises(creneaux.HeureInvalide) as e:
                creneaux.verifier(self.resto, plats, refusee)
            self.assertEqual(e.exception.motif, motif, refusee)

    def test_lire_heure(self):
        self.assertIsNone(creneaux.lire_heure(''))
        self.assertEqual(creneaux.lire_heure('2026-10-26T12:30:00+01:00'), heure_locale(0, 12, 30))
        for invalide in ('demain', '2026-10-26T12:30:00'):
            with self.assertRaises(creneaux.HeureInvalide):
                creneaux.lire_heure(invalide)


@mock.patch('django.utils.timezone.now', lambda: MAINTENANT)
@override_settings(REST_FRAMEWORK=NO_THROTTLE)
class CheckoutCreneauxTest(TestCase):
    def setUp(self):
        ParametrageLivraison.get_solo()
        cat = Categorie.objects.create(nom='Plats')

        def resto(nom, **kw):
            patron = User.objects.create_user(username=nom, password='x', role='restaurant')
            return RestaurantProfile.objects.create(
                user=patron, nom=nom, ville='Douala', adresse='A', is_verified=True, is_open=True,
                latitude=RESTO[0], longitude=RESTO[1], temps_livraison_moyen=30, **kw,
            )

        self.midi = resto('Midi', plats_a_emporter_actifs=True)
        CreneauLivraison.objects.create(restaurant=self.midi, jour=LUN, debut=time(12), fin=time(15))
        self.toujours = resto('Toujours')  # aucun créneau : comportement historique
        self.plat_midi = Plat.objects.create(restaurant=self.midi, categorie=cat, nom='Ndolé', prix=2000)
        self.plat_toujours = Plat.objects.create(restaurant=self.toujours, categorie=cat, nom='Eru', prix=1500)

        User.objects.create_user(username='c@b.cm', email='c@b.cm', password='pass1234', role='client')
        self.api = APIClient()
        tok = self.api.post('/api/auth/login', {'email': 'c@b.cm', 'password': 'pass1234'}, format='json').json()
        self.api.credentials(HTTP_AUTHORIZATION=f"Bearer {tok['token']}")

    def _checkout(self, items):
        return self.api.post('/api/client/commandes/groupees/', {
            'adresse_livraison': 'Ici', 'latitude': CLIENT_PROCHE[0], 'longitude': CLIENT_PROCHE[1],
            'mode_paiement': 'especes', 'items': items,
        }, format='json')

    def test_restaurant_sans_creneau_inchange(self):
        res = self._checkout([{'plat_id': self.plat_toujours.id, 'quantite': 1}])
        self.assertEqual(res.status_code, 201, res.content)
        self.assertIsNone(Commande.objects.get().livraison_prevue_le)

    def test_hors_creneau_exclu_le_reste_passe(self):
        res = self._checkout([
            {'plat_id': self.plat_midi.id, 'quantite': 1},
            {'plat_id': self.plat_toujours.id, 'quantite': 1},
        ])
        self.assertEqual(res.status_code, 201, res.content)
        exclusions = res.json()['exclusions']
        self.assertEqual([e['motif'] for e in exclusions], ['hors_creneau'])
        self.assertEqual(list(Commande.objects.values_list('restaurant', flat=True)), [self.toujours.id])

    def test_tout_hors_creneau_400(self):
        res = self._checkout([{'plat_id': self.plat_midi.id, 'quantite': 1}])
        self.assertEqual(res.status_code, 400)
        self.assertIn('ne livre pas en ce moment', res.json()['error'])
        self.assertFalse(Commande.objects.exists())

    def test_commande_programmee(self):
        heure = '2026-10-26T12:30:00+01:00'
        res = self._checkout([
            {'plat_id': self.plat_midi.id, 'quantite': 1, 'livraison_prevue_le': heure},
            {'plat_id': self.plat_toujours.id, 'quantite': 1},
        ])
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(res.json()['exclusions'], [])
        cmd = Commande.objects.get(restaurant=self.midi)
        self.assertEqual(cmd.livraison_prevue_le, heure_locale(0, 12, 30))
        self.assertIsNone(Commande.objects.get(restaurant=self.toujours).livraison_prevue_le)

    def test_retrait_programme(self):
        res = self._checkout([{'plat_id': self.plat_midi.id, 'quantite': 1, 'emporter': True,
                               'livraison_prevue_le': '2026-10-26T13:00:00+01:00'}])
        self.assertEqual(res.status_code, 201, res.content)
        cmd = Commande.objects.get()
        self.assertTrue(cmd.emporter)
        self.assertEqual(cmd.livraison_prevue_le, heure_locale(0, 13))

    def test_heure_hors_creneau_refusee(self):
        res = self._checkout([{'plat_id': self.plat_midi.id, 'quantite': 1,
                               'livraison_prevue_le': '2026-10-26T16:00:00+01:00'}])
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.json()['exclusions'][0]['motif'], 'hors_creneau')

    def test_endpoint_heures_panier(self):
        res = self.api.get(f'/api/client/creneaux/?plats={self.plat_midi.id},{self.plat_toujours.id}')
        self.assertEqual(res.status_code, 200)
        midi, toujours = res.json()
        self.assertEqual(midi['restaurant_id'], self.midi.id)
        self.assertFalse(midi['livrable_maintenant'])
        self.assertEqual(midi['prochain_creneau'], '2026-10-26T12:00:00+01:00')
        self.assertEqual(midi['jours'][0]['libelle'], "Aujourd'hui")
        self.assertEqual(midi['jours'][0]['heures'][0], '2026-10-26T12:00:00+01:00')
        self.assertTrue(toujours['livrable_maintenant'])
        self.assertEqual(toujours['jours'][0]['heures'][0], '2026-10-26T10:30:00+01:00')

    def test_horaires_dans_les_serializers(self):
        CreneauLivraison.objects.create(plat=self.plat_midi, jour=LUN, debut=time(13), fin=time(20))
        plat = self.api.get(f'/api/client/plats/{self.plat_midi.id}').json()
        self.assertTrue(plat['horaires_propres'])
        self.assertEqual(plat['horaires']['plages'], [{'jour': LUN, 'debut': '13:00', 'fin': '15:00'}])
        self.assertEqual(plat['horaires']['decalage_minutes'], 60)
        resto = self.api.get(f'/api/client/restaurants/{self.toujours.id}').json()
        self.assertTrue(resto['horaires']['toute_heure'])
        self.assertTrue(resto['horaires']['livrable_maintenant'])


class CommandeProgrammeeRestaurantTest(TestCase):
    """Côté restaurant et livreurs : badge, écran cuisine, pool libre."""

    def setUp(self):
        from django.test import Client
        patron = User.objects.create_user(username='resto', password='x', role='restaurant')
        self.resto = RestaurantProfile.objects.create(
            user=patron, nom='Chez Test', ville='Douala', adresse='Akwa', is_verified=True, is_open=True,
        )
        self.client_final = User.objects.create_user(username='client', password='x', role='client')
        self.livreur = User.objects.create_user(username='indep', password='x', role='livreur')
        self.nav = Client()
        self.nav.force_login(patron)

    def _commande(self, prevue_dans=None, **kw):
        from django.utils import timezone
        prevue = timezone.now() + prevue_dans if prevue_dans is not None else None
        return Commande.objects.create(
            client=self.client_final, restaurant=self.resto, montant_total=5000,
            paiement_confirme=True, livraison_prevue_le=prevue, **{'statut': 'prete', **kw},
        )

    def test_pool_attend_l_approche_de_l_heure(self):
        from core.delivery import PriseImpossible, prendre_commande_libre
        lointaine = self._commande(timedelta(hours=5), livraison_libre=True)
        proche = self._commande(timedelta(minutes=45), livraison_libre=True)
        with self.assertRaises(PriseImpossible):
            prendre_commande_libre(lointaine.pk, self.livreur)
        self.assertEqual(prendre_commande_libre(proche.pk, self.livreur).commande_id, proche.pk)

    def test_liberer_trop_tot_refuse(self):
        cmd = self._commande(timedelta(hours=5))
        self.nav.post(f'/admin-panel/resto/commandes/{cmd.pk}/action/', {'action': 'liberer'})
        cmd.refresh_from_db()
        self.assertFalse(cmd.livraison_libre)

    def test_badge_et_ecran_cuisine(self):
        from django.urls import reverse
        cmd = self._commande(timedelta(days=2), statut='acceptee')
        Commande.objects.filter(pk=cmd.pk).update(created_at=cmd.created_at - timedelta(days=3))
        page = self.nav.get(reverse('core:resto_commandes')).content.decode()
        self.assertIn('Livraison programmée', page)
        donnees = self.nav.get(reverse('core:resto_cuisine_donnees')).json()
        self.assertEqual([c['id'] for c in donnees['commandes']], [cmd.pk])
        self.assertIn('Livraison programmée', donnees['commandes'][0]['programmee'])


class FormulaireCreneauxTest(TestCase):
    def setUp(self):
        from django.test import Client
        patron = User.objects.create_user(username='resto', password='x', role='restaurant')
        self.resto = RestaurantProfile.objects.create(user=patron, nom='R', ville='Douala', adresse='A')
        self.nav = Client()
        self.nav.force_login(patron)

    def test_enregistrer_puis_revenir_a_toute_heure(self):
        from django.urls import reverse
        url = reverse('core:resto_profil')
        self.nav.post(url, {'form': 'creneaux', 'creneaux_mode': 'horaires',
                            'creneau_jour': ['0', '0'], 'creneau_debut': ['12:00', '19:00'],
                            'creneau_fin': ['15:00', '22:00']})
        self.assertEqual(self.resto.creneaux.count(), 2)
        page = self.nav.get(url).content.decode()
        self.assertIn('value="19:00"', page)
        self.nav.post(url, {'form': 'creneaux', 'creneaux_mode': 'toute_heure'})
        self.assertEqual(self.resto.creneaux.count(), 0)

    def test_formulaire_invalide(self):
        from django.urls import reverse
        self.nav.post(reverse('core:resto_profil'), {'form': 'creneaux', 'creneaux_mode': 'horaires',
                                                     'creneau_jour': ['0'], 'creneau_debut': ['12:00'],
                                                     'creneau_fin': ['']})
        self.assertEqual(self.resto.creneaux.count(), 0)


class IsoRestaurantTest(TestCase):
    def test_heure_programmee_a_l_heure_du_restaurant(self):
        patron = User.objects.create_user(username='dk', password='x', role='restaurant')
        resto = RestaurantProfile.objects.create(user=patron, nom='Dakar', ville='Dakar', adresse='A', pays='Sénégal')
        cmd = Commande.objects.create(restaurant=resto, livraison_prevue_le=heure_locale(0, 12, 30, decalage=0))
        self.assertEqual(creneaux.iso_restaurant(cmd), '2026-10-26T12:30:00+00:00')
        self.assertIsNone(creneaux.iso_restaurant(Commande.objects.create(restaurant=resto)))
