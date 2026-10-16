"""Devise d'un restaurant déduite de son pays ; prix sans conversion ; panier mono-devise."""
from django.test import Client, TestCase
from rest_framework.test import APIClient

from .models import Categorie, Commande, PaysPaiement, Plat, RestaurantProfile, User


def restaurant(nom, pays, ville):
    patron = User.objects.create_user(username=f'{nom}@r', password='x', role='restaurant')
    resto = RestaurantProfile.objects.create(user=patron, nom=nom, adresse='-', ville=ville, pays=pays,
                                             is_open=True, is_verified=True)
    plat = Plat.objects.create(restaurant=resto, categorie=Categorie.objects.get_or_create(nom='C')[0],
                               nom=f'Plat {nom}', prix=2000, is_available=True, is_visible=True)
    return resto, plat


class DeviseRestaurantTests(TestCase):
    def test_devise_deduite_du_pays(self):
        cas = {'Cameroun': 'XAF', 'Sénégal': 'XOF', "Cote d'ivoire": 'XOF', 'Gabon': 'XAF', 'Ghana': 'GHS', 'CI': 'XOF'}
        for i, (pays, devise) in enumerate(cas.items()):
            resto, _ = restaurant(f'r{i}', pays, 'X')
            self.assertEqual(resto.devise, devise, pays)
        self.assertEqual(RestaurantProfile.objects.get(nom='r1').devise_symbole, 'FCFA')

    def test_changement_de_pays_change_la_devise(self):
        resto, _ = restaurant('mobile', 'Cameroun', 'Douala')
        resto.pays = 'Sénégal'
        resto.save(update_fields=['pays'])
        resto.refresh_from_db()
        self.assertEqual(resto.devise, 'XOF')

    def test_devise_reglee_dans_l_admin_prime(self):
        PaysPaiement.objects.update_or_create(pays_code='GH', defaults={'devise': 'USD'})
        resto, _ = restaurant('accra', 'Ghana', 'Accra')
        self.assertEqual(resto.devise, 'USD')

    def test_commande_figee_dans_la_devise_du_restaurant(self):
        resto, _ = restaurant('dakar', 'Sénégal', 'Dakar')
        client = User.objects.create_user(username='c', password='x', role='client')
        commande = Commande.objects.create(client=client, restaurant=resto, montant_total=3000)
        self.assertEqual((commande.devise, commande.devise_symbole), ('XOF', 'FCFA'))


class DeviseApiTests(TestCase):
    def setUp(self):
        self.douala, self.plat_douala = restaurant('douala', 'Cameroun', 'Douala')
        self.dakar, self.plat_dakar = restaurant('dakar', 'Sénégal', 'Dakar')
        self.client_user = User.objects.create_user(username='c', password='x', role='client')
        self.api = APIClient()
        self.api.force_authenticate(self.client_user)

    def test_prix_exposes_avec_la_devise_du_restaurant(self):
        plat = self.api.get(f'/api/client/plats/{self.plat_dakar.pk}').json()
        self.assertEqual(plat['devise'], 'XOF')
        resto = self.api.get(f'/api/client/restaurants/{self.dakar.pk}').json()
        self.assertEqual(resto['devise'], 'XOF')

    def test_panier_melangeant_deux_devises_refuse(self):
        rep = self.api.post('/api/client/commandes/groupees/', {
            'items': [{'plat_id': self.plat_douala.pk}, {'plat_id': self.plat_dakar.pk}],
            'mode_paiement': 'mtn_money', 'emporter': True,
        }, format='json')
        self.assertEqual(rep.status_code, 400)
        self.assertIn('devises différentes', rep.json()['error'])
        self.assertFalse(Commande.objects.exists())


class FormulaireRestaurantAdminTests(TestCase):
    def test_creation_avec_le_pays_de_la_liste(self):
        admin = User.objects.create_user(username='adm', password='x', role='admin')
        web = Client()
        web.force_login(admin)
        page = web.get('/admin-panel/restaurants/create/').content.decode()
        self.assertIn('data-devise="XOF"', page)
        web.post('/admin-panel/restaurants/create/', {
            'username': 'abidjan', 'email': 'a@ci', 'nom': 'Maquis', 'adresse': '-', 'ville': 'Abidjan',
            'pays': "Côte d'Ivoire", 'commission_rate': 10})
        self.assertEqual(RestaurantProfile.objects.get(nom='Maquis').devise, 'XOF')

    def test_pays_saisi_librement_autrefois_reste_selectionne(self):
        admin = User.objects.create_user(username='adm', password='x', role='admin')
        resto, _ = restaurant('ancien', 'cameroun', 'Douala')
        web = Client()
        web.force_login(admin)
        page = web.get(f'/admin-panel/restaurants/{resto.pk}/edit/').content.decode()
        self.assertIn('value="Cameroun" data-devise="XAF" data-symbole="FCFA"\n            selected', page)
