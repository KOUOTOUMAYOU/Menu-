"""Adaptateur CinetPay (API v1) : connexion JWT, lancement, webhook authentifié
par notify_token puis statut relu chez CinetPay, vérification."""
import json
from unittest.mock import patch

import requests
from django.core.cache import cache
from django.test import TestCase, override_settings

from .models import (
    Agregateur, Commande, Operateur, PaysPaiement, RestaurantProfile, RoutePaiement, TentativePaiement,
    Transaction, User,
)
from .paiements import routeur, traitement
from .paiements.adaptateurs import cinetpay as cp
from .paiements.base import COMPLETE, ECHOUEE, FLUX_PUSH, FLUX_REDIRECTION, DemandePaiement

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'tests-cinetpay'}}
CLES = dict(CINETPAY_API_KEY='sk_test_cle', CINETPAY_API_PASSWORD='mdp', CINETPAY_BASE_URL='', CINETPAY_PAYS='CM')


class Reponse:
    def __init__(self, donnees, code=200):
        self.donnees, self.status_code = donnees, code

    def json(self):
        if isinstance(self.donnees, Exception):
            raise self.donnees
        return self.donnees


class FausseCinetPay:
    """Simule l'API v1 ; enregistre les appels."""

    def __init__(self):
        self.appels = []
        self.jetons_valides = {'jwt-1'}
        self.prochain_jeton = 'jwt-1'
        self.paiement = None  # réponse forcée de POST /v1/payment
        self.statut = {'code': 100, 'status': 'SUCCESS', 'transaction_id': 'txn-1', 'merchant_transaction_id': 'EEUEZ-1-AAA-AB12'}

    def __call__(self, methode, url, json=None, headers=None, timeout=None):
        self.appels.append((methode, url, json, headers))
        chemin = url.split('cinetpay.net', 1)[-1]
        if chemin == '/v1/oauth/login':
            if json != {'api_key': 'sk_test_cle', 'api_password': 'mdp'}:
                return Reponse({'code': 1005, 'status': 'INVALID_CREDENTIALS', 'description': 'bad'}, 401)
            return Reponse({'code': 200, 'status': 'OK', 'access_token': self.prochain_jeton, 'expires_in': 86400})
        if headers.get('Authorization', '').removeprefix('Bearer ') not in self.jetons_valides:
            return Reponse({'code': 1003, 'status': 'EXPIRED_TOKEN', 'description': 'Token expired'})
        if chemin == '/v1/payment':
            return self.paiement or Reponse({
                'code': 200, 'status': 'OK', 'payment_token': 'pt-1', 'notify_token': 'nt-secret',
                'transaction_id': 'txn-1', 'merchant_transaction_id': json['merchant_transaction_id'],
                'payment_url': 'https://checkout.cinetpay.net/pay/pt-1',
                'details': {'code': 2001, 'status': 'INITIATED', 'message': '', 'must_be_redirected': True},
            })
        if chemin == '/v1/balances':
            return Reponse(self.statut)
        if chemin.startswith('/v1/payment/'):
            return Reponse(self.statut)
        return Reponse({'code': 404, 'status': 'NOT_FOUND'}, 404)

    def chemins(self):
        return [a[1].split('cinetpay.net', 1)[-1] for a in self.appels]


def demande(**extra):
    base = dict(reference='EEUEZ-1-AAA', montant=5000, devise='XAF', pays_code='CM', operateur='mtn_momo',
                telephone='6 90 11 22 33', email='c@x.cm', nom_client='Awa Ngo Bell', description='Commande',
                url_notification='https://api.menu.cm/api/paiements/cinetpay/notify/',
                url_retour='https://api.menu.cm/payment/success/?ref=EEUEZ-1-AAA')
    base.update(extra)
    return DemandePaiement(**base)


@override_settings(CACHES=LOCMEM, **CLES)
class LancementTests(TestCase):
    def setUp(self):
        cache.clear()
        self.api = FausseCinetPay()
        p = patch.object(cp.http, 'request', self.api)
        p.start()
        self.addCleanup(p.stop)
        self.ad = cp.CinetPay()

    def test_lancement_redirection(self):
        r = self.ad.lancer(demande())
        self.assertTrue(r.ok)
        self.assertEqual((r.flux, r.payment_url, r.provider_reference, r.jeton_notification),
                         (FLUX_REDIRECTION, 'https://checkout.cinetpay.net/pay/pt-1', 'txn-1', 'nt-secret'))
        corps = self.api.appels[-1][2]
        self.assertEqual(corps['payment_method'], 'MTN_CM')
        self.assertEqual(corps['client_phone_number'], '+237690112233')
        self.assertEqual((corps['client_first_name'], corps['client_last_name']), ('Awa', 'Ngo Bell'))
        self.assertRegex(corps['merchant_transaction_id'], r'^EEUEZ-1-AAA-[0-9A-F]{4}$')  # ni « . » ni « _ »
        self.assertLessEqual(len(corps['merchant_transaction_id']), 30)
        self.assertIn('/payment/failed/', corps['failed_url'])
        self.assertTrue(self.api.appels[0][1].startswith('https://api.cinetpay.net'))  # sk_test_ → bac à sable

    def test_identifiant_unique_a_chaque_tentative(self):
        self.ad.lancer(demande())
        self.ad.lancer(demande())
        ids = [a[2]['merchant_transaction_id'] for a in self.api.appels if a[1].endswith('/v1/payment')]
        self.assertEqual(len(set(ids)), 2)

    def test_jeton_mis_en_cache(self):
        self.ad.lancer(demande())
        self.ad.lancer(demande())
        self.assertEqual(self.api.chemins().count('/v1/oauth/login'), 1)

    def test_jeton_expire_reconnexion_unique(self):
        self.ad.lancer(demande())
        self.api.jetons_valides = {'jwt-2'}
        self.api.prochain_jeton = 'jwt-2'
        r = self.ad.lancer(demande())
        self.assertTrue(r.ok)
        self.assertEqual(self.api.chemins().count('/v1/oauth/login'), 2)

    def test_flux_push_sans_redirection(self):
        self.api.paiement = cp_reponse_push()
        r = self.ad.lancer(demande())
        self.assertTrue(r.ok)
        self.assertEqual((r.flux, r.payment_url), (FLUX_PUSH, ''))
        self.assertIn('téléphone', r.message)

    def test_parametres_invalides_pas_de_bascule(self):
        self.api.paiement = Reponse({'code': 1004, 'status': 'INVALID_PARAMS', 'description': 'amount'}, 400)
        r = self.ad.lancer(demande())
        self.assertFalse(r.ok)
        self.assertFalse(r.panne_agregateur)

    def test_panne_reseau_bascule(self):
        with patch.object(cp.http, 'request', side_effect=requests.ConnectionError()):
            r = self.ad.lancer(demande())
        self.assertFalse(r.ok)
        self.assertTrue(r.panne_agregateur)

    def test_reponse_illisible_bascule(self):
        self.api.paiement = Reponse(ValueError('html'), 502)
        r = self.ad.lancer(demande())
        self.assertTrue(r.panne_agregateur)

    def test_identifiants_refuses_sans_fuite(self):
        with self.settings(CINETPAY_API_PASSWORD='faux'):
            r = self.ad.lancer(demande())
        self.assertFalse(r.ok)
        self.assertTrue(r.panne_agregateur)
        self.assertNotIn('faux', r.erreur)
        self.assertNotIn('sk_test_cle', r.erreur)

    def test_compte_lie_a_un_seul_pays(self):
        self.assertTrue(self.ad.est_configure_pour('CM'))
        self.assertFalse(self.ad.est_configure_pour('CI'))
        r = self.ad.lancer(demande(pays_code='CI', devise='XOF', operateur='wave'))
        self.assertFalse(r.ok)
        self.assertEqual(self.api.appels, [])

    def test_erreur_422_sans_bascule(self):
        self.api.paiement = Reponse({'code': 422, 'status': 'UNPROCESSABLE', 'message': 'client_email invalide'}, 422)
        r = self.ad.lancer(demande())
        self.assertFalse(r.ok)
        self.assertFalse(r.panne_agregateur)

    def test_refus_dans_details_malgre_http_200(self):
        """Réponse réelle du bac à sable : HTTP 200, code 200… mais demande refusée."""
        self.api.paiement = Reponse({
            'code': 200, 'status': 'OK', 'merchant_transaction_id': 'EEUEZG-1-AB.12',
            'transaction_id': 'ER-P-2339488-EEUEZG-1-AB.12',
            'details': {'code': 1004, 'status': 'INVALID_PARAMS', 'message': 'Params you provides are invalid',
                        'errors': {'merchant_transaction_id': ['Le format du champ merchant transaction id est invalide.']}}})
        r = self.ad.lancer(demande())
        self.assertFalse(r.ok)
        self.assertFalse(r.panne_agregateur)
        self.assertIn('merchant_transaction_id', r.erreur)

    def test_paiement_direct_refuse_d_emblee(self):
        self.api.paiement = Reponse({'code': 200, 'status': 'OK', 'notify_token': 'nt', 'transaction_id': 'txn-9',
                                     'merchant_transaction_id': 'x', 'payment_url': 'https://secure.cinetpay.net/p/1',
                                     'details': {'code': 2010, 'status': 'FAILED', 'message': 'Paiement échoué',
                                                 'must_be_redirected': False}})
        r = self.ad.lancer(demande())
        self.assertFalse(r.ok)
        self.assertFalse(r.panne_agregateur)
        self.assertIn('Paiement échoué', r.erreur)

    def test_ip_non_autorisee_message_clair(self):
        def refus(*a, **k):
            return Reponse({'code': 2011, 'status': 'NOT_ALLOWED', 'description': 'This Ip is not withlisted'}, 422)
        with patch.object(cp.http, 'request', refus):
            r = self.ad.lancer(demande())
        self.assertFalse(r.ok)
        self.assertTrue(r.panne_agregateur)  # le secours peut encaisser à sa place
        self.assertIn('liste blanche', r.erreur)

    def test_tester_connexion(self):
        self.api.statut = {'code': 200, 'status': 'OK', 'available_balance': '1500', 'currency': 'XAF'}
        with patch.object(cp.http, 'request', self.api):
            [(pays, ok, message)] = self.ad.tester_connexion()
        self.assertEqual((pays, ok), ('CM', True))
        self.assertIn('1500 XAF', message)
        self.api.statut = {'code': 200, 'status': 'OK', 'available_balance': '0', 'currency': 'XOF'}
        self.assertFalse(self.ad.tester_connexion()[0][1])  # compte d'un autre pays

    def test_montant_hors_limites(self):
        r = self.ad.lancer(demande(montant=50))
        self.assertFalse(r.ok)
        self.assertFalse(r.panne_agregateur)
        self.assertEqual(self.api.appels, [])

    def test_operateur_non_couvert(self):
        r = self.ad.lancer(demande(operateur='wave'))
        self.assertFalse(r.ok)
        self.assertEqual(self.api.appels, [])

    def test_identifiants_par_pays(self):
        with self.settings(CINETPAY_API_KEY='', CINETPAY_API_PASSWORD='',
                           CINETPAY_API_KEY_CI='sk_test_cle', CINETPAY_API_PASSWORD_CI='mdp'):
            self.assertTrue(self.ad.est_configure_pour('CI'))
            self.assertFalse(self.ad.est_configure_pour('CM'))
            self.assertFalse(self.ad.lancer(demande()).ok)
            self.assertTrue(self.ad.lancer(demande(pays_code='CI', devise='XOF', operateur='wave', telephone='0707070707')).ok)
            self.assertEqual(self.api.appels[-1][2]['client_phone_number'], '+2250707070707')

    def test_production_avec_cle_live(self):
        self.assertEqual(cp.url_api('sk_live_x'), cp.URL_PRODUCTION)
        self.assertEqual(cp.url_api('sk_test_x'), cp.URL_BAC_A_SABLE)
        with self.settings(CINETPAY_API_KEY='sk_live_x'):
            self.assertEqual(self.ad.environnement(), 'Production')
        self.assertEqual(self.ad.environnement(), 'Bac à sable')


def cp_reponse_push():
    return Reponse({'code': 200, 'status': 'OK', 'notify_token': 'nt', 'transaction_id': 'txn-1',
                    'merchant_transaction_id': 'x', 'payment_url': '',
                    'details': {'code': 2002, 'status': 'PENDING', 'message': '', 'must_be_redirected': False}})


@override_settings(CACHES=LOCMEM, **CLES)
class WebhookEtVerificationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.api = FausseCinetPay()
        p = patch.object(cp.http, 'request', self.api)
        p.start()
        self.addCleanup(p.stop)
        ur = User.objects.create_user(username='r@cp.cm', email='r@cp.cm', password='x', role='restaurant')
        resto = RestaurantProfile.objects.create(user=ur, nom='R', adresse='-', ville='Douala', commission_rate=10)
        client = User.objects.create_user(username='c@cp.cm', email='c@cp.cm', password='x', role='client')
        self.commande = Commande.objects.create(client=client, restaurant=resto, montant_total=5000, adresse_livraison='-')
        self.txn = Transaction.objects.create(
            commande=self.commande, type='paiement_client', montant=5000, mode_paiement='mtn_money',
            reference='EEUEZ-1-AAA', agregateur='cinetpay', provider_reference='txn-1')
        TentativePaiement.objects.create(
            reference='EEUEZ-1-AAA', objet='commande', agregateur='cinetpay', operateur='mtn_momo', pays_code='CM',
            montant=5000, devise='XAF', provider_reference='txn-1', jeton_notification='nt-secret')

    def notifier(self, **corps):
        donnees = {'notify_token': 'nt-secret', 'transaction_id': 'txn-1', 'merchant_transaction_id': 'EEUEZ-1-AAA-AB12'}
        donnees.update(corps)
        return self.client.post('/api/paiements/cinetpay/notify/', json.dumps(donnees), content_type='application/json')

    def test_webhook_authentifie_confirme_apres_relecture_du_statut(self):
        r = self.notifier()
        self.assertEqual(r.status_code, 200)
        self.commande.refresh_from_db()
        self.assertTrue(self.commande.paiement_confirme)
        self.assertIn('/v1/payment/txn-1', self.api.chemins())
        self.assertEqual(TentativePaiement.objects.get().statut, COMPLETE)

    def test_jeton_faux_refuse_sans_appel(self):
        r = self.notifier(notify_token='devine')
        self.assertEqual(r.status_code, 403)
        self.commande.refresh_from_db()
        self.assertFalse(self.commande.paiement_confirme)
        self.assertEqual(self.api.appels, [])

    def test_transaction_inconnue_refusee(self):
        self.assertEqual(self.notifier(transaction_id='txn-autre').status_code, 403)

    def test_webhook_ne_fait_pas_foi_du_statut(self):
        """Un webhook authentique mais un paiement encore en cours ne confirme rien."""
        self.api.statut = {'code': 2002, 'status': 'PENDING', 'transaction_id': 'txn-1', 'merchant_transaction_id': 'EEUEZ-1-AAA-AB12'}
        self.assertEqual(self.notifier().status_code, 200)
        self.commande.refresh_from_db()
        self.assertFalse(self.commande.paiement_confirme)

    def test_cinetpay_injoignable_503_pour_relance(self):
        with patch.object(cp.http, 'request', side_effect=requests.Timeout()):
            self.assertEqual(self.notifier().status_code, 503)
        self.commande.refresh_from_db()
        self.assertFalse(self.commande.paiement_confirme)

    def test_statut_d_une_autre_transaction_ignore(self):
        self.api.statut = {**self.api.statut, 'merchant_transaction_id': 'EEUEZ-99-ZZZ-AB12'}
        self.assertEqual(self.notifier().status_code, 503)
        self.commande.refresh_from_db()
        self.assertFalse(self.commande.paiement_confirme)

    def test_ping_get(self):
        self.assertEqual(self.client.get('/api/paiements/cinetpay/notify/').status_code, 200)

    def test_verifier_et_annulation(self):
        ad = cp.CinetPay()
        self.assertEqual(ad.verifier('txn-1').statut, COMPLETE)
        self.api.statut = {'code': 2010, 'status': 'FAILED', 'transaction_id': 'txn-1', 'merchant_transaction_id': 'EEUEZ-1-AAA-0F0F'}
        self.assertEqual(ad.verifier('txn-1').statut, ECHOUEE)
        self.assertEqual(traitement.paiement_annulable('cinetpay', 'txn-1'), (True, ''))
        self.api.statut = {'code': 2001, 'status': 'INITIATED', 'transaction_id': 'txn-1', 'merchant_transaction_id': 'EEUEZ-1-AAA-0F0F'}
        self.assertIsNone(ad.verifier('txn-1').statut)
        self.assertFalse(traitement.paiement_annulable('cinetpay', 'txn-1')[0])

    def test_reconciliation(self):
        tentative = TentativePaiement.objects.get()
        self.assertEqual(traitement.verifier_tentative(tentative), COMPLETE)
        self.commande.refresh_from_db()
        self.assertTrue(self.commande.paiement_confirme)


@override_settings(CACHES=LOCMEM, CAMERPAY_TOKEN='', CAMERPAY_CALLBACK_SECRET='', **CLES)
class RoutageCinetPayTests(TestCase):
    def setUp(self):
        cache.clear()
        self.api = FausseCinetPay()
        p = patch.object(cp.http, 'request', self.api)
        p.start()
        self.addCleanup(p.stop)
        Agregateur.objects.filter(code='cinetpay').update(actif=True)
        cm_mtn = Operateur.objects.get(code='mtn_momo')
        RoutePaiement.objects.create(pays_code='CM', operateur=cm_mtn, agregateur=Agregateur.objects.get(code='cinetpay'), priorite=2)
        routeur.invalider_cache()

    def test_journal_conserve_le_jeton_de_notification(self):
        resultat, code = routeur.lancer(objet='commande', reference='EEUEZ-1-AAA', montant=5000, pays_code='CM',
                                        ville='Douala', operateur='mtn_momo', telephone='690112233')
        self.assertEqual(code, 'cinetpay')  # CamerPay sans clés → CinetPay
        self.assertTrue(resultat.ok)
        self.assertEqual(TentativePaiement.objects.get(agregateur='cinetpay').jeton_notification, 'nt-secret')
        self.assertTrue(PaysPaiement.objects.filter(pays_code='CM').exists())

    def test_bouton_tester_la_connexion(self):
        admin = User.objects.create_user(username='a@cp.cm', email='a@cp.cm', password='x', role='admin')
        self.client.force_login(admin)
        self.api.statut = {'code': 200, 'status': 'OK', 'available_balance': '0', 'currency': 'XAF'}
        r = self.client.post('/admin-panel/paiements/agregateurs/cinetpay/', {'action': 'tester'}, follow=True)
        self.assertContains(r, 'Connexion OK')
        self.assertContains(r, 'Tester la connexion')

    def test_pays_sans_identifiants_ecarte(self):
        with self.settings(CINETPAY_API_KEY='', CINETPAY_API_KEY_CI='sk_test_x', CINETPAY_API_PASSWORD_CI='p'):
            self.assertEqual(routeur.candidats('CM', '', 'mtn_momo'), [])


@override_settings(CACHES=LOCMEM, **CLES)
class VerificationDirecteTests(TestCase):
    """L'app interroge la commande : le paiement est confirmé même sans webhook."""

    def setUp(self):
        cache.clear()
        self.api = FausseCinetPay()
        p = patch.object(cp.http, 'request', self.api)
        p.start()
        self.addCleanup(p.stop)
        ur = User.objects.create_user(username='r@vd.cm', email='r@vd.cm', password='x', role='restaurant')
        resto = RestaurantProfile.objects.create(user=ur, nom='R', adresse='-', ville='Douala', commission_rate=10)
        self.client_user = User.objects.create_user(username='c@vd.cm', email='c@vd.cm', password='x', role='client')
        self.commande = Commande.objects.create(client=self.client_user, restaurant=resto, montant_total=5000, adresse_livraison='-')
        Transaction.objects.create(commande=self.commande, type='paiement_client', montant=5000, mode_paiement='mtn_money',
                                   reference='EEUEZ-1-AAA', agregateur='cinetpay', provider_reference='txn-1')
        TentativePaiement.objects.create(reference='EEUEZ-1-AAA', objet='commande', agregateur='cinetpay', pays_code='CM',
                                         montant=5000, provider_reference='txn-1', jeton_notification='nt-secret')
        from rest_framework.test import APIClient
        self.app = APIClient()
        self.app.force_authenticate(self.client_user)

    def test_polling_confirme_sans_webhook_et_limite_les_appels(self):
        self.api.statut = {**self.api.statut, 'code': 2001, 'status': 'INITIATED'}
        self.assertFalse(self.app.get(f'/api/client/commandes/{self.commande.id}/').json()['paiement_confirme'])
        self.api.statut = {**self.api.statut, 'code': 100, 'status': 'SUCCESS'}
        # Moins de 10 s plus tard : pas de nouvel appel à CinetPay
        self.assertFalse(self.app.get(f'/api/client/commandes/{self.commande.id}/').json()['paiement_confirme'])
        self.assertEqual(sum(c.startswith('/v1/payment/') for c in self.api.chemins()), 1)
        cache.delete('paiement:verif-directe:EEUEZ-1-AAA')
        self.assertTrue(self.app.get(f'/api/client/commandes/{self.commande.id}/').json()['paiement_confirme'])
