"""Moments de repas et bannières horaires : programmation, API, plats, admin."""
import shutil
import tempfile
from datetime import datetime, time, timedelta

from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from .models import Plat, RestaurantProfile, User, ZoneCiblage
from .models_moments import BanniereMoment, MomentRepas, StatBanniereMoment
from .tests import NO_THROTTLE

MEDIA_TEMP = tempfile.mkdtemp()


def banniere(**kw):
    moments = kw.pop('moments', None)
    kw.setdefault('nom_interne', 'Matin')
    kw.setdefault('titre', 'Le petit-déj est servi')
    kw.setdefault('heure_debut', time(8))
    kw.setdefault('heure_fin', time(12))
    b = BanniereMoment.objects.create(**kw)
    b.moments.set(moments or [MomentRepas.objects.get(nom='Petit-déjeuner')])
    return b


@override_settings(REST_FRAMEWORK=NO_THROTTLE, MEDIA_ROOT=MEDIA_TEMP)
class MomentsTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_TEMP, ignore_errors=True)

    def setUp(self):
        self.petit_dej = MomentRepas.objects.get(nom='Petit-déjeuner')  # semé par la migration
        self.diner = MomentRepas.objects.get(nom='Dîner')

    # ── Programmation ──
    def test_plage_simple_et_jours(self):
        b = banniere(jours=[5, 6])  # samedi, dimanche
        samedi_9h = datetime(2026, 10, 10, 9, 0)
        self.assertTrue(b.est_active_a(samedi_9h))
        self.assertFalse(b.est_active_a(samedi_9h.replace(hour=12)))      # fin exclue
        self.assertFalse(b.est_active_a(datetime(2026, 10, 12, 9, 0)))    # lundi

    def test_plage_qui_passe_minuit(self):
        b = banniere(heure_debut=time(22), heure_fin=time(2), jours=[4])  # vendredi soir
        self.assertTrue(b.est_active_a(datetime(2026, 10, 9, 23, 0)))     # vendredi 23h
        self.assertTrue(b.est_active_a(datetime(2026, 10, 10, 1, 30)))    # samedi 1h30 = nuit de vendredi
        self.assertFalse(b.est_active_a(datetime(2026, 10, 10, 23, 0)))   # samedi 23h
        self.assertFalse(b.est_active_a(datetime(2026, 10, 9, 21, 0)))

    def test_dates(self):
        b = banniere(date_debut=datetime(2026, 12, 20).date(), date_fin=datetime(2026, 12, 31).date())
        self.assertFalse(b.est_active_a(datetime(2026, 12, 19, 9)))
        self.assertTrue(b.est_active_a(datetime(2026, 12, 25, 9)))

    # ── API ──
    def test_api_filtre_ciblage_dates_et_moments(self):
        visible = banniere(cible_villes=['Douala'])
        banniere(nom_interne='Inactive', is_active=False)
        banniere(nom_interne='Finie', date_fin=timezone.localdate() - timedelta(days=5))
        banniere(nom_interne='Yaoundé', cible_villes=['Yaoundé'])
        masque = MomentRepas.objects.create(nom='Masqué', is_active=False)
        banniere(nom_interne='Moment masqué', moments=[masque])
        zone = ZoneCiblage.objects.create(nom='Akwa', latitude=4.05, longitude=9.7, rayon_km=2)
        par_zone = banniere(nom_interne='Zone')
        par_zone.cible_zones.add(zone)

        data = APIClient().get('/api/client/bannieres-moments', {'ville': 'douala'}).json()
        self.assertEqual([b['id'] for b in data], [visible.pk])
        self.assertEqual(data[0]['heure_debut'], '08:00')
        self.assertEqual(data[0]['moments'][0]['nom'], 'Petit-déjeuner')
        data = APIClient().get('/api/client/bannieres-moments', {'ville': 'Kribi', 'lat': 4.051, 'lon': 9.701}).json()
        self.assertEqual([b['id'] for b in data], [par_zone.pk])

    def test_stats_affichages_et_clics(self):
        b = banniere()
        api = APIClient()
        for t in ['affichage', 'affichage', 'clic']:
            self.assertEqual(api.post(f'/api/client/bannieres-moments/{b.pk}/stat', {'type': t}, format='json').status_code, 200)
        self.assertEqual(api.post(f'/api/client/bannieres-moments/{b.pk}/stat', {'type': 'x'}, format='json').status_code, 400)
        s = StatBanniereMoment.objects.get(banniere=b)
        self.assertEqual((s.affichages, s.clics), (2, 1))

    # ── Plats ──
    def test_plats_exposent_leurs_moments_et_formulaire_restaurant(self):
        u = User.objects.create_user(username='r@mo.cm', email='r@mo.cm', password='x', role='restaurant')
        RestaurantProfile.objects.create(user=u, nom='R', adresse='Douala', ville='Douala',
                                                 is_open=True, is_verified=True, commission_rate=10)
        web = Client()
        web.force_login(u)
        url = reverse('core:resto_plat_create')
        self.assertContains(web.get(url), 'Petit-déjeuner')
        web.post(url, {'nom': 'Beignets', 'prix': '500', 'type_plat': 'entree',
                       'moments': [self.petit_dej.pk, self.diner.pk], 'is_available': 'on'})
        plat = Plat.objects.get(nom='Beignets')
        self.assertEqual(set(plat.moments.all()), {self.petit_dej, self.diner})
        data = APIClient().get(f'/api/client/plats/{plat.pk}').json()
        self.assertEqual(sorted(data['moments']), sorted([self.petit_dej.pk, self.diner.pk]))

    # ── Admin ──
    def test_admin_creation_liste_stats_et_moments(self):
        admin = User.objects.create_user(username='a@mo.cm', email='a@mo.cm', password='x', role='admin')
        web = Client()
        web.force_login(admin)
        self.assertEqual(web.get('/admin-panel/moments/nouvelle/').status_code, 200)
        # Sans moment → refus
        res = web.post('/admin-panel/moments/nouvelle/', {'titre': 'Soir', 'heure_debut': '19:00', 'heure_fin': '23:00'})
        self.assertEqual(res.status_code, 200)
        self.assertFalse(BanniereMoment.objects.exists())
        res = web.post('/admin-panel/moments/nouvelle/', {
            'nom_interne': 'Dîner', 'titre': 'Bonsoir 🌙', 'heure_debut': '19:00', 'heure_fin': '01:00',
            'moments': [self.diner.pk], 'jours': ['0', '1', '2', '3', '4', '5', '6'], 'animation': 'nuit_etoilee',
            'anim_couleur_1': '#f4f1de', 'anim_couleur_2': 'pas-une-couleur', 'anim_intensite': '9',
            'fond_type': 'degrade', 'icone': 'moon-star', 'is_active': 'on', 'voile_opacite': '40',
        })
        self.assertEqual(res.status_code, 302)
        b = BanniereMoment.objects.get()
        self.assertEqual((b.animation, b.anim_couleur_1, b.anim_couleur_2, b.anim_intensite), ('nuit_etoilee', '#f4f1de', '#ffffff', 3))
        self.assertEqual((b.jours, b.icone, b.heure_fin), ([], 'moon-star', time(1)))
        StatBanniereMoment.objects.create(banniere=b, jour=timezone.localdate(), affichages=10, clics=3)

        liste = web.get('/admin-panel/moments/')
        self.assertContains(liste, 'Programme de la journée')
        self.assertEqual(liste.context['bannieres'][0].taux, 30.0)
        self.assertEqual(len(liste.context['bannieres'][0].segments), 2)  # passe minuit : 2 segments
        stats = web.get(f'/admin-panel/moments/{b.pk}/statistiques/')
        self.assertEqual((stats.context['total_aff'], stats.context['taux']), (10, 30.0))
        self.assertEqual(web.get(f'/admin-panel/moments/{b.pk}/').status_code, 200)

        # Moments : création, masquage
        web.post('/admin-panel/moments/liste/', {'action': 'enregistrer', 'nom': 'Brunch', 'icone': 'coffee'})
        brunch = MomentRepas.objects.get(nom='Brunch')
        self.assertTrue(brunch.is_active)
        web.post('/admin-panel/moments/liste/', {'action': 'basculer', 'pk': brunch.pk})
        brunch.refresh_from_db()
        self.assertFalse(brunch.is_active)
        self.assertContains(web.get('/admin-panel/moments/liste/'), 'Brunch')

    def test_admin_reserve(self):
        client = User.objects.create_user(username='c@mo.cm', email='c@mo.cm', password='x', role='client')
        web = Client()
        web.force_login(client)
        self.assertEqual(web.get('/admin-panel/moments/').status_code, 302)
