"""Adaptateur Campay : jeton, demande sur le téléphone (/collect/), lien de
paiement, webhook signé (JWT HS256) puis statut relu, vérification."""
import json
from unittest.mock import patch

import jwt
import requests
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from .models import (
    Agregateur, Commande, Operateur, RestaurantProfile, RoutePaiement, TentativePaiement, Transaction, User,
)
from .paiements import routeur, traitement
from .paiements.adaptateurs import campay as cm
from .paiements.base import COMPLETE, ECHOUEE, FLUX_PUSH, FLUX_REDIRECTION, DemandePaiement

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'tests-campay'}}
CLES = dict(CAMPAY_USERNAME='u', CAMPAY_PASSWORD='p', CAMPAY_WEBHOOK_KEY='cle-webhook', CAMPAY_PERMANENT_TOKEN='',
            CAMPAY_BASE_URL='https://demo.campay.net/api')


class Reponse:
    def __init__(self, donnees, code=200):
        self.donnees, self.status_code = donnees, code

    def json(self):
        if isinstance(self.donnees, Exception):
            raise self.donnees
        return self.donnees


class FausseCampay:
    def __init__(self):
        self.appels = []
        self.jetons_valides = {'jwt-1'}
        self.prochain_jeton = 'jwt-1'
        self.collect = None
        self.statut = {'reference': 'cp-ref-0001', 'external_reference': 'EEUEZ-1-AAA-AB12', 'status': 'SUCCESSFUL',
                       'amount': 5000.0, 'currency': 'XAF', 'operator': 'MTN', 'code': 'CP123', 'endpoint': 'collect'}

    def __call__(self, methode, url, json=None, headers=None, timeout=None):
        chemin = url.split('/api', 1)[-1]
        self.appels.append((methode, chemin, json, headers))
        if chemin == '/token/':
            if json != {'username': 'u', 'password': 'p'}:
                return Reponse({'detail': 'invalid'}, 401)
            return Reponse({'token': self.prochain_jeton, 'expires_in': 3600})
        if headers.get('Authorization', '').removeprefix('Token ') not in self.jetons_valides:
            return Reponse({'detail': 'Invalid token'}, 401)
        if chemin == '/collect/':
            return self.collect or Reponse({'reference': 'cp-ref-0001', 'ussd_code': '*126#', 'operator': 'MTN'})
        if chemin == '/get_payment_link/':
            return Reponse({'link': 'https://demo.campay.net/pay/xyz', 'reference': 'cp-ref-0002'})
        if chemin.startswith('/transaction/'):
            return Reponse(self.statut)
        if chemin == '/balance/':
            return Reponse({'total_balance': 1200.0, 'mtn_balance': 1000.0, 'orange_balance': 200.0, 'currency': 'XAF'})
        return Reponse({'detail': 'not found'}, 404)

    def chemins(self):
        return [a[1] for a in self.appels]


def demande(**extra):
    base = dict(reference='EEUEZ-1-AAA', montant=5000, devise='XAF', pays_code='CM', operateur='mtn_momo',
                telephone='6 90 11 22 33', email='c@x.cm', nom_client='Awa Ngo', description='Commande MENU',
                url_notification='https://api.menu.cm/api/paiements/campay/notify/',
                url_retour='https://api.menu.cm/payment/success/?ref=EEUEZ-1-AAA')
    base.update(extra)
    return DemandePaiement(**base)


class AvecFausseCampay(TestCase):
    def setUp(self):
        cache.clear()
        self.api = FausseCampay()
        p = patch.object(cm.http, 'request', self.api)
        p.start()
        self.addCleanup(p.stop)
        self.ad = cm.Campay()


@override_settings(CACHES=LOCMEM, **CLES)
class LancementCampayTests(AvecFausseCampay):
    def test_demande_sur_le_telephone(self):
        r = self.ad.lancer(demande())
        self.assertTrue(r.ok)
        self.assertEqual((r.flux, r.provider_reference, r.payment_url), (FLUX_PUSH, 'cp-ref-0001', ''))
        self.assertIn('*126#', r.message)
        corps = self.api.appels[-1][2]
        self.assertEqual((corps['from'], corps['amount'], corps['currency']), ('237690112233', '5000', 'XAF'))
        # UUID4 unique par tentative (doc Campay), conservé dans le journal
        self.assertRegex(corps['external_reference'], r'^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$')
        self.assertEqual(r.reference_externe, corps['external_reference'])
        self.assertEqual(self.api.appels[-1][3]['Authorization'], 'Token jwt-1')

    def test_reference_externe_unique_par_tentative(self):
        """Campay est idempotent sur external_reference : une relance doit créer une NOUVELLE demande."""
        self.ad.lancer(demande())
        self.ad.lancer(demande())
        refs = [a[2]['external_reference'] for a in self.api.appels if a[1] == '/collect/']
        self.assertEqual(len(set(refs)), 2)

    def test_lien_de_paiement_sans_numero(self):
        r = self.ad.lancer(demande(telephone=''))
        self.assertTrue(r.ok)
        self.assertEqual((r.flux, r.payment_url), (FLUX_REDIRECTION, 'https://demo.campay.net/pay/xyz'))
        corps = self.api.appels[-1][2]
        self.assertIn('/payment/failed/', corps['failure_redirect_url'])

    def test_jeton_cache_puis_reconnexion(self):
        self.ad.lancer(demande())
        self.ad.lancer(demande())
        self.assertEqual(self.api.chemins().count('/token/'), 1)
        self.api.jetons_valides, self.api.prochain_jeton = {'jwt-2'}, 'jwt-2'
        self.assertTrue(self.ad.lancer(demande()).ok)
        self.assertEqual(self.api.chemins().count('/token/'), 2)

    def test_jeton_permanent(self):
        with self.settings(CAMPAY_PERMANENT_TOKEN='jwt-1', CAMPAY_USERNAME='', CAMPAY_PASSWORD=''):
            self.assertTrue(self.ad.lancer(demande()).ok)
        self.assertNotIn('/token/', self.api.chemins())

    def test_numero_refuse_sans_bascule(self):
        self.api.collect = Reponse({'message': 'Invalid phone', 'error_code': 'ER101'}, 400)
        r = self.ad.lancer(demande())
        self.assertFalse(r.ok)
        self.assertFalse(r.panne_agregateur)
        self.assertIn('Numéro', r.erreur)

    def test_panne_reseau_et_5xx_basculent(self):
        with patch.object(cm.http, 'request', side_effect=requests.ConnectionError()):
            self.assertTrue(self.ad.lancer(demande()).panne_agregateur)
        self.api.collect = Reponse(ValueError('html'), 502)
        self.assertTrue(self.ad.lancer(demande()).panne_agregateur)

    def test_identifiants_refuses_sans_fuite(self):
        with self.settings(CAMPAY_PASSWORD='mauvais-mdp'):
            r = self.ad.lancer(demande())
        self.assertFalse(r.ok)
        self.assertTrue(r.panne_agregateur)
        self.assertNotIn('mauvais-mdp', r.erreur)

    def test_hors_cameroun_ou_operateur_non_couvert(self):
        self.assertFalse(self.ad.lancer(demande(pays_code='CI', devise='XOF')).ok)
        self.assertFalse(self.ad.lancer(demande(operateur='wave')).ok)
        self.assertEqual(self.api.appels, [])

    def test_configuration(self):
        self.assertTrue(self.ad.est_configure_pour('CM'))
        self.assertFalse(self.ad.est_configure_pour('CI'))
        with self.settings(CAMPAY_WEBHOOK_KEY=''):
            self.assertFalse(self.ad.est_configure())  # webhook non vérifiable = inutilisable
        self.assertEqual(self.ad.environnement(), 'Bac à sable')
        with self.settings(CAMPAY_BASE_URL='https://www.campay.net/api'):
            self.assertEqual(self.ad.environnement(), 'Production')

    def test_tester_connexion(self):
        [(pays, ok, message)] = self.ad.tester_connexion()
        self.assertTrue(ok)
        self.assertIn('1200', message)

    def test_telephone(self):
        self.assertEqual(cm.telephone_campay('+237 6 90 11 22 33'), '237690112233')
        self.assertEqual(cm.telephone_campay('00237690112233'), '237690112233')
        self.assertEqual(cm.telephone_campay('2250707070707'), '')


@override_settings(CACHES=LOCMEM, **CLES)
class WebhookCampayTests(AvecFausseCampay):
    def setUp(self):
        super().setUp()
        ur = User.objects.create_user(username='r@cm.cm', email='r@cm.cm', password='x', role='restaurant')
        resto = RestaurantProfile.objects.create(user=ur, nom='R', adresse='-', ville='Douala', commission_rate=10)
        self.client_user = User.objects.create_user(username='c@cm.cm', email='c@cm.cm', password='x', role='client')
        self.commande = Commande.objects.create(client=self.client_user, restaurant=resto, montant_total=5000, adresse_livraison='-')
        Transaction.objects.create(commande=self.commande, type='paiement_client', montant=5000, mode_paiement='mtn_money',
                                   reference='EEUEZ-1-AAA', agregateur='campay', provider_reference='cp-ref-0001')
        TentativePaiement.objects.create(reference='EEUEZ-1-AAA', objet='commande', agregateur='campay', pays_code='CM',
                                         montant=5000, provider_reference='cp-ref-0001')

    def signature(self, cle='cle-webhook'):
        return jwt.encode({'iat': 1700000000}, cle, algorithm='HS256')

    def notifier(self, methode='get', **extra):
        params = {'status': 'SUCCESSFUL', 'reference': 'cp-ref-0001', 'amount': '5000', 'currency': 'XAF',
                  'operator': 'MTN', 'endpoint': 'collect', 'external_reference': 'EEUEZ-1-AAA-AB12',
                  'signature': self.signature()}
        params.update(extra)
        if methode == 'get':
            return self.client.get('/api/paiements/campay/notify/', params)
        return self.client.post('/api/paiements/campay/notify/', json.dumps(params), content_type='application/json')

    def confirme(self):
        self.commande.refresh_from_db()
        return self.commande.paiement_confirme

    def test_webhook_get_signe_confirme(self):
        self.assertEqual(self.notifier().status_code, 200)
        self.assertTrue(self.confirme())
        self.assertIn('/transaction/cp-ref-0001/', self.api.chemins())
        self.assertEqual(TentativePaiement.objects.get().statut, COMPLETE)

    def test_webhook_post_json(self):
        self.assertEqual(self.notifier('post').status_code, 200)
        self.assertTrue(self.confirme())

    def test_signature_fausse_refusee_sans_appel(self):
        self.assertEqual(self.notifier(signature=self.signature('autre-cle')).status_code, 403)
        self.assertEqual(self.notifier(signature='pas-un-jwt').status_code, 403)
        self.assertFalse(self.confirme())
        self.assertEqual(self.api.appels, [])

    def test_le_statut_du_webhook_ne_fait_pas_foi(self):
        """Signature valide rejouée avec « SUCCESSFUL » alors que Campay dit PENDING."""
        self.api.statut = {**self.api.statut, 'status': 'PENDING'}
        self.assertEqual(self.notifier().status_code, 200)
        self.assertFalse(self.confirme())

    def test_montant_incoherent_refuse(self):
        self.api.statut = {**self.api.statut, 'amount': 100.0}
        self.assertEqual(self.notifier().status_code, 400)
        self.assertFalse(self.confirme())

    def test_reference_inconnue_et_retrait_ignores(self):
        self.assertEqual(self.notifier(reference='inconnue-123').status_code, 200)
        self.assertEqual(self.notifier(endpoint='withdraw').status_code, 200)
        self.assertFalse(self.confirme())

    def test_transaction_d_une_autre_commande(self):
        self.api.statut = {**self.api.statut, 'external_reference': 'EEUEZ-99-ZZZ-AB12'}
        self.assertEqual(self.notifier().status_code, 503)
        self.assertFalse(self.confirme())

    def test_campay_injoignable_503(self):
        with patch.object(cm.http, 'request', side_effect=requests.Timeout()):
            self.assertEqual(self.notifier().status_code, 503)

    def test_echec_et_annulation(self):
        self.api.statut = {**self.api.statut, 'status': 'FAILED'}
        self.assertEqual(self.ad.verifier('cp-ref-0001').statut, ECHOUEE)
        self.assertEqual(traitement.paiement_annulable('campay', 'cp-ref-0001'), (True, ''))
        self.api.statut = {**self.api.statut, 'status': 'PENDING'}
        self.assertFalse(traitement.paiement_annulable('campay', 'cp-ref-0001')[0])

    def test_polling_de_l_app_confirme_sans_webhook(self):
        app = APIClient()
        app.force_authenticate(self.client_user)
        self.assertTrue(app.get(f'/api/client/commandes/{self.commande.id}/').json()['paiement_confirme'])


@override_settings(CACHES=LOCMEM, CAMERPAY_TOKEN='', CAMERPAY_CALLBACK_SECRET='', CINETPAY_API_KEY='', **CLES)
class RoutageCampayTests(AvecFausseCampay):
    def setUp(self):
        super().setUp()
        Agregateur.objects.filter(code='campay').update(actif=True)
        RoutePaiement.objects.create(pays_code='CM', operateur=Operateur.objects.get(code='orange_money'),
                                     agregateur=Agregateur.objects.get(code='campay'), priorite=2)
        routeur.invalider_cache()

    def test_operateur_propose_en_flux_push(self):
        ops = {o['code']: o['flux'] for o in routeur.operateurs_disponibles('CM', 'Douala')}
        self.assertEqual(ops, {'orange_money': FLUX_PUSH})
        resultat, code = routeur.lancer(objet='commande', reference='EEUEZ-1-AAA', montant=5000, pays_code='CM',
                                        ville='Douala', operateur='orange_money', telephone='655112233')
        self.assertEqual((code, resultat.flux), ('campay', FLUX_PUSH))
        self.assertIn('#150*50#', resultat.message)
