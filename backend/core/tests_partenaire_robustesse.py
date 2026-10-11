"""API Partenaires : une entrée mal formée doit donner une 400 lisible,
jamais une 500 (robustesse face à des intégrations tierces imparfaites)."""
import json

from django.test import TestCase

from core.models import Categorie, Commande, Partenaire, Plat, RestaurantProfile, User
from core.models_partenaire import APICredential, PLAN_BUSINESS
from core.tests_partenaire_api import _headers


class RobustesseApiPartenaireTestCase(TestCase):
    def setUp(self):
        cat = Categorie.objects.create(nom='Plats')
        patron = User.objects.create_user(username='resto', password='x', role='restaurant')
        self.resto = RestaurantProfile.objects.create(
            user=patron, nom='Chez Test', ville='Douala', adresse='Rue A',
            is_verified=True, is_open=True, frais_livraison=700,
            latitude=4.0, longitude=9.0, plats_a_emporter_actifs=True,
        )
        self.plat = Plat.objects.create(
            restaurant=self.resto, categorie=cat, nom='Ndolé', prix=2000,
            frais_livraison=500, is_available=True, is_visible=True,
        )
        self.partenaire = Partenaire.objects.create(
            nom_commercial='SuperApp', contact_nom='Jean', contact_email='jean@superapp.cm',
            description_cas_usage='x', statut=Partenaire.STATUT_APPROUVE, plan=PLAN_BUSINESS,
        )
        self.credential, self.secret = APICredential.emettre(self.partenaire)

    def _get(self, path):
        return self.client.get(path, **_headers(self.credential.api_key, self.secret, 'GET', path))

    def _post(self, payload):
        path = '/api/partners/v1/commandes'
        body = json.dumps(payload).encode()
        return self.client.post(
            path, data=body, content_type='application/json',
            **_headers(self.credential.api_key, self.secret, 'POST', path, body),
        )

    def _commande(self, **extra):
        payload = {
            'restaurant': self.resto.id, 'reference_externe': 'REF-1',
            'items': [{'plat_id': self.plat.id, 'quantite': 1}], 'emporter': True, 'mode_paiement': 'especes',
        }
        payload.update(extra)
        return payload

    def test_filtre_restaurant_non_numerique(self):
        resp = self._get('/api/partners/v1/plats?restaurant=abc')
        self.assertEqual(resp.status_code, 400)

    def test_restaurant_non_numerique_a_la_commande(self):
        resp = self._post(self._commande(restaurant='abc'))
        self.assertEqual(resp.status_code, 400)

    def test_corps_json_qui_n_est_pas_un_objet(self):
        resp = self._post([1, 2, 3])
        self.assertEqual(resp.status_code, 400)

    def test_items_qui_n_est_pas_une_liste(self):
        resp = self._post(self._commande(items='ndole'))
        self.assertEqual(resp.status_code, 400)

    def test_complements_mal_formes(self):
        resp = self._post(self._commande(items=[{'plat_id': self.plat.id, 'quantite': 1, 'complements': ['abc']}]))
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()['motif'], 'complement_invalide')

    def test_reference_externe_trop_longue(self):
        resp = self._post(self._commande(reference_externe='X' * 500))
        self.assertEqual(resp.status_code, 400)

    def test_emporter_chaine_false_signifie_livraison(self):
        self.resto.livraison_active = False
        self.resto.save(update_fields=['livraison_active'])
        resp = self._post(self._commande(emporter='false', adresse_livraison='Akwa', latitude=4.01, longitude=9.01))
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()['motif'], 'livraison_indisponible')
        self.assertFalse(Commande.objects.exists())

    def test_livraison_sans_position_refusee(self):
        resp = self._post(self._commande(emporter=False))
        self.assertEqual(resp.status_code, 400)
        self.assertIn('latitude', resp.json()['error'])
        self.assertFalse(Commande.objects.exists())

    def test_livraison_complete_acceptee(self):
        self.resto.livraison_active = True
        self.resto.save(update_fields=['livraison_active'])
        resp = self._post(self._commande(emporter=False, adresse_livraison='Akwa', latitude=4.01, longitude=9.01))
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertFalse(resp.json()['emporter'])
