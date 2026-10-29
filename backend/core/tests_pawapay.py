"""Adaptateur PawaPay v2 : dépôts (PIN sur le téléphone, Wave en redirection,
page de paiement), callbacks relus via l'API, réponse perdue tranchée par
GET …/{id}, versements sans double envoi."""
import json
import uuid
from datetime import timedelta
from unittest.mock import patch

import requests
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from .models import (
    Agregateur, Commande, Operateur, RestaurantProfile, RetraitFonds, RoutePaiement, TentativePaiement,
    Transaction, User,
)
from .paiements import routeur, traitement
from .paiements.adaptateurs import pawapay as pp
from .paiements.base import (
    COMPLETE, ECHEC, ECHOUEE, EN_COURS, FLUX_PUSH, FLUX_REDIRECTION, INCERTAIN, VERSE, DemandePaiement,
    DemandeVersement,
)
from .paiements.versements import verifier_tentative_versement
from .payout import executer_retrait

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'tests-pawapay'}}
CLES = dict(PAWAPAY_API_TOKEN='jeton-test', PAWAPAY_BASE_URL='https://api.sandbox.pawapay.io',
            EMAIL_ASYNC=False, EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend', ADMIN_ALERT_EMAILS=[])


class Reponse:
    def __init__(self, donnees, code=200):
        self.donnees, self.status_code = donnees, code

    def json(self):
        return self.donnees


class FaussePawaPay:
    def __init__(self):
        self.appels = []
        self.depot = None          # réponse forcée de POST /v2/deposits
        self.payout = None         # réponse forcée de POST /v2/payouts
        self.statuts = {}          # id → data (FOUND) ; absent = NOT_FOUND
        self.exception = None      # exception levée par POST

    def __call__(self, methode, url, json=None, headers=None, timeout=None):
        chemin = url.split('pawapay.io', 1)[-1]
        self.appels.append((methode, chemin, json, headers))
        if methode == 'POST' and self.exception:
            exc, self.exception = self.exception, None
            raise exc
        if headers.get('Authorization') != 'Bearer jeton-test':
            return Reponse({'failureReason': {'failureCode': 'AUTHENTICATION_ERROR'}}, 403)
        if chemin == '/v2/deposits':
            return self.depot or Reponse({'depositId': json['depositId'], 'status': 'ACCEPTED', 'nextStep': 'FINAL_STATUS'})
        if chemin == '/v2/payouts':
            return self.payout or Reponse({'payoutId': json['payoutId'], 'status': 'ACCEPTED'})
        if chemin == '/v2/paymentpage':
            return Reponse({'redirectUrl': 'https://paywith.pawapay.io/?token=abc'})
        if chemin == '/v2/wallet-balances':
            return Reponse({'balances': [{'country': 'CMR', 'balance': '5000', 'currency': 'XAF'}]})
        for type_ in ('deposits', 'payouts'):
            if chemin.startswith(f'/v2/{type_}/'):
                ident = chemin.rsplit('/', 1)[-1]
                if ident in self.statuts:
                    return Reponse({'status': 'FOUND', 'data': self.statuts[ident]})
                return Reponse({'status': 'NOT_FOUND'})
        return Reponse({}, 404)

    def chemins(self):
        return [a[1] for a in self.appels]


def demande(**extra):
    base = dict(reference='EEUEZ-1-AAA', montant=5000, devise='XAF', pays_code='CM', operateur='orange_money',
                telephone='6 93 45 67 89', email='c@x.cm', nom_client='Awa', description='Commande MENU',
                url_notification='https://api.menu.cm/api/paiements/pawapay/notify/',
                url_retour='https://api.menu.cm/payment/success/?ref=EEUEZ-1-AAA')
    base.update(extra)
    return DemandePaiement(**base)


@override_settings(CACHES=LOCMEM, **CLES)
class AvecFaussePawaPay(TestCase):
    def setUp(self):
        cache.clear()
        self.api = FaussePawaPay()
        p = patch.object(requests, 'request', self.api)
        p.start()
        self.addCleanup(p.stop)
        self.ad = pp.PawaPay()


class DepotTests(AvecFaussePawaPay):
    def test_depot_pin_sur_le_telephone(self):
        r = self.ad.lancer(demande())
        self.assertTrue(r.ok)
        self.assertEqual(r.flux, FLUX_PUSH)
        self.assertIn('#150*50#', r.message)
        corps = self.api.appels[-1][2]
        self.assertEqual(corps['payer'], {'type': 'MMO', 'accountDetails': {'phoneNumber': '237693456789', 'provider': 'ORANGE_CMR'}})
        self.assertEqual((corps['amount'], corps['currency'], corps['clientReferenceId']), ('5000', 'XAF', 'EEUEZ-1-AAA'))
        self.assertEqual(str(uuid.UUID(corps['depositId'], version=4)), corps['depositId'])
        self.assertEqual(r.provider_reference, corps['depositId'])
        self.assertRegex(corps['customerMessage'], r'^[A-Za-z0-9 ]{4,22}$')
        self.assertNotIn('successfulUrl', corps)  # champ refusé hors Wave (UNSUPPORTED_PARAMETER)

    def test_wave_redirection(self):
        self.api.depot = None
        orig = self.api.__call__

        def avec_url(methode, url, json=None, headers=None, timeout=None):
            reponse = orig(methode, url, json, headers, timeout)
            if methode == 'POST':
                self.api.statuts[json['depositId']] = {'status': 'PROCESSING', 'nextStep': 'REDIRECT_TO_AUTH_URL',
                                                       'authorizationUrl': 'https://pay.wave.com/c/xyz'}
            return reponse
        with patch.object(requests, 'request', avec_url):
            r = self.ad.lancer(demande(pays_code='SN', devise='XOF', operateur='wave', telephone='773456789'))
        self.assertEqual((r.ok, r.flux, r.payment_url), (True, FLUX_REDIRECTION, 'https://pay.wave.com/c/xyz'))
        corps = [a for a in self.api.appels if a[1] == '/v2/deposits'][0][2]
        self.assertEqual(corps['payer']['accountDetails']['phoneNumber'], '221773456789')
        self.assertIn('/payment/failed/', corps['failedUrl'])

    def test_page_de_paiement_sans_numero(self):
        r = self.ad.lancer(demande(telephone=''))
        self.assertEqual((r.ok, r.flux, r.payment_url), (True, FLUX_REDIRECTION, 'https://paywith.pawapay.io/?token=abc'))
        corps = self.api.appels[-1][2]
        self.assertEqual((corps['country'], corps['amountDetails']), ('CMR', {'amount': '5000', 'currency': 'XAF'}))

    def test_refus_de_la_demande_sans_bascule(self):
        self.api.depot = Reponse({'status': 'REJECTED', 'failureReason': {'failureCode': 'INVALID_PHONE_NUMBER',
                                                                          'failureMessage': 'invalid'}})
        r = self.ad.lancer(demande())
        self.assertFalse(r.ok)
        self.assertFalse(r.panne_agregateur)

    def test_operateur_indisponible_bascule(self):
        self.api.depot = Reponse({'status': 'REJECTED', 'failureReason': {'failureCode': 'PROVIDER_TEMPORARILY_UNAVAILABLE'}})
        self.assertTrue(self.ad.lancer(demande()).panne_agregateur)

    def test_jeton_refuse(self):
        with self.settings(PAWAPAY_API_TOKEN='mauvais'):
            r = self.ad.lancer(demande())
        self.assertFalse(r.ok)
        self.assertTrue(r.panne_agregateur)
        self.assertNotIn('mauvais', r.erreur)

    def test_reponse_perdue_mais_depot_accepte(self):
        """Délai dépassé : la doc demande de vérifier par depositId avant de conclure."""
        def perdu(methode, url, json=None, headers=None, timeout=None):
            if methode == 'POST':
                self.api.statuts[json['depositId']] = {'status': 'ACCEPTED', 'nextStep': 'FINAL_STATUS'}
                raise requests.ReadTimeout('read timeout')
            return self.api(methode, url, json, headers, timeout)
        with patch.object(requests, 'request', perdu):
            r = self.ad.lancer(demande())
        self.assertTrue(r.ok)  # pas de bascule : le client a déjà la demande sur son téléphone

    def test_reponse_perdue_et_depot_inconnu_bascule(self):
        self.api.exception = requests.ReadTimeout('read timeout')
        r = self.ad.lancer(demande())
        self.assertFalse(r.ok)
        self.assertTrue(r.panne_agregateur)

    def test_numeros(self):
        self.assertEqual(pp.msisdn('+237 6 93 45 67 89', 'CM'), '237693456789')
        self.assertEqual(pp.msisdn('00237693456789', 'CM'), '237693456789')
        self.assertEqual(pp.msisdn('0712345678', 'KE'), '254712345678')
        self.assertEqual(pp.msisdn('0707070707', 'CI'), '2250707070707')  # zéro conservé en Côte d'Ivoire
        self.assertEqual(pp.msisdn('123', 'CM'), '')

    def test_configuration_et_connexion(self):
        self.assertTrue(self.ad.est_configure_pour('CM'))
        self.assertFalse(self.ad.est_configure_pour('FR'))
        self.assertEqual(self.ad.environnement(), 'Bac à sable')
        [(_p, ok, message)] = self.ad.tester_connexion()
        self.assertTrue(ok)
        self.assertIn('CMR 5000 XAF', message)


@override_settings(CACHES=LOCMEM, **CLES)
class CallbackDepotTests(AvecFaussePawaPay):
    def setUp(self):
        super().setUp()
        ur = User.objects.create_user(username='r@pp.cm', email='r@pp.cm', password='x', role='restaurant')
        resto = RestaurantProfile.objects.create(user=ur, nom='R', adresse='-', ville='Douala', commission_rate=10)
        client = User.objects.create_user(username='c@pp.cm', email='c@pp.cm', password='x', role='client')
        self.commande = Commande.objects.create(client=client, restaurant=resto, montant_total=5000, adresse_livraison='-')
        self.depot_id = str(uuid.uuid4())
        Transaction.objects.create(commande=self.commande, type='paiement_client', montant=5000, mode_paiement='orange_money',
                                   reference='EEUEZ-1-AAA', agregateur='pawapay', provider_reference=self.depot_id)
        self.tentative = TentativePaiement.objects.create(
            reference='EEUEZ-1-AAA', objet='commande', agregateur='pawapay', pays_code='CM', montant=5000,
            provider_reference=self.depot_id, reference_externe=self.depot_id)

    def callback(self, **corps):
        donnees = {'depositId': self.depot_id, 'status': 'COMPLETED', 'amount': '5000.00', 'currency': 'XAF'}
        donnees.update(corps)
        return Client().post('/api/paiements/pawapay/notify/', json.dumps(donnees), content_type='application/json')

    def confirme(self):
        self.commande.refresh_from_db()
        return self.commande.paiement_confirme

    def test_callback_confirme_apres_relecture(self):
        self.api.statuts[self.depot_id] = {'status': 'COMPLETED', 'amount': '5000.00', 'clientReferenceId': 'EEUEZ-1-AAA'}
        self.assertEqual(self.callback().status_code, 200)
        self.assertTrue(self.confirme())
        self.assertIn(f'/v2/deposits/{self.depot_id}', self.api.chemins())

    def test_callback_forge_ne_valide_rien(self):
        """N'importe qui peut appeler l'URL : seul le statut relu chez PawaPay compte."""
        self.api.statuts[self.depot_id] = {'status': 'PROCESSING'}
        self.assertEqual(self.callback(status='COMPLETED').status_code, 200)
        self.assertFalse(self.confirme())

    def test_montant_incoherent_refuse(self):
        self.api.statuts[self.depot_id] = {'status': 'COMPLETED', 'amount': '100.00'}
        self.assertEqual(self.callback().status_code, 400)
        self.assertFalse(self.confirme())

    def test_depot_d_une_autre_commande(self):
        self.api.statuts[self.depot_id] = {'status': 'COMPLETED', 'amount': '5000', 'clientReferenceId': 'EEUEZ-9-ZZZ'}
        self.assertEqual(self.callback().status_code, 503)
        self.assertFalse(self.confirme())

    def test_identifiant_inconnu_ignore(self):
        self.assertEqual(self.callback(depositId=str(uuid.uuid4())).status_code, 200)
        self.assertEqual(self.api.appels, [])

    def test_corps_invalide(self):
        self.assertEqual(self.callback(depositId='pas-un-uuid').status_code, 400)

    def test_echec_et_annulation(self):
        self.api.statuts[self.depot_id] = {'status': 'FAILED', 'failureReason': {'failureCode': 'PAYMENT_NOT_APPROVED'}}
        self.assertEqual(self.ad.verifier(self.depot_id).statut, ECHOUEE)
        self.assertEqual(traitement.paiement_annulable('pawapay', self.depot_id), (True, ''))
        self.api.statuts[self.depot_id] = {'status': 'IN_RECONCILIATION'}
        self.assertFalse(traitement.paiement_annulable('pawapay', self.depot_id)[0])

    def test_jamais_arrive_echoue_apres_5_minutes(self):
        self.assertIsNone(self.ad.verifier(self.depot_id))  # trop tôt : peut-être encore en route
        TentativePaiement.objects.filter(pk=self.tentative.pk).update(created_at=timezone.now() - timedelta(minutes=6))
        self.assertEqual(self.ad.verifier(self.depot_id).statut, ECHOUEE)


@override_settings(CACHES=LOCMEM, CAMPAY_USERNAME='', CAMPAY_PASSWORD='', CAMPAY_PERMANENT_TOKEN='',
                   CINETPAY_API_KEY='', CAMERPAY_PAYOUT_ENABLED=False, **CLES)
class VersementPawaPayTests(AvecFaussePawaPay):
    def setUp(self):
        super().setUp()
        Agregateur.objects.filter(code='pawapay').update(actif=True)
        RoutePaiement.objects.filter(sens='retrait').delete()  # routes de la migration 0054
        RoutePaiement.objects.create(sens='retrait', pays_code='CM', operateur=Operateur.objects.get(code='orange_money'),
                                     agregateur=Agregateur.objects.get(code='pawapay'), priorite=1)
        routeur.invalider_cache()
        patron = User.objects.create_user(username='p@pp.cm', email='p@pp.cm', password='x', role='restaurant')
        resto = RestaurantProfile.objects.create(user=patron, nom='Chez P', adresse='-', ville='Douala',
                                                 commission_rate=10, is_verified=True)
        self.retrait = RetraitFonds.objects.create(restaurant=resto, montant=20000, mode_paiement='orange_money',
                                                   numero_compte='693456789')

    def tentative(self):
        return TentativePaiement.objects.get(sens='retrait')

    def test_versement_puis_callback(self):
        executer_retrait(self.retrait)
        t = self.tentative()
        corps = [a for a in self.api.appels if a[1] == '/v2/payouts'][0][2]
        self.assertEqual(corps['payoutId'], t.reference_externe)
        self.assertEqual(corps['recipient']['accountDetails'], {'phoneNumber': '237693456789', 'provider': 'ORANGE_CMR'})
        self.retrait.refresh_from_db()
        self.assertEqual((self.retrait.statut, self.retrait.agregateur), ('approuve', 'pawapay'))
        self.api.statuts[t.reference_externe] = {'status': 'COMPLETED'}
        r = Client().post('/api/paiements/pawapay/notify/', json.dumps({'payoutId': t.reference_externe, 'status': 'COMPLETED'}),
                          content_type='application/json')
        self.assertEqual(r.status_code, 200)
        self.retrait.refresh_from_db()
        self.assertEqual(self.retrait.statut, 'paye')

    def test_callback_versement_forge(self):
        executer_retrait(self.retrait)
        t = self.tentative()
        self.api.statuts[t.reference_externe] = {'status': 'ENQUEUED'}
        Client().post('/api/paiements/pawapay/notify/', json.dumps({'payoutId': t.reference_externe, 'status': 'COMPLETED'}),
                      content_type='application/json')
        self.retrait.refresh_from_db()
        self.assertEqual(self.retrait.statut, 'approuve')

    def test_reponse_perdue_jamais_echec_immediat(self):
        """NOT_FOUND juste après un délai dépassé : peut-être encore en route → incertain, pas de bascule."""
        self.api.exception = requests.ReadTimeout('read timeout')
        demande_v = DemandeVersement(reference='PAYOUT-1', reference_externe=str(uuid.uuid4()), montant=1000,
                                     devise='XAF', pays_code='CM', operateur='orange_money', telephone='693456789')
        self.assertEqual(self.ad.verser(demande_v).statut, INCERTAIN)

    def test_reponse_perdue_mais_versement_trouve(self):
        ident = str(uuid.uuid4())

        def perdu(methode, url, json=None, headers=None, timeout=None):
            if methode == 'POST':
                self.api.statuts[json['payoutId']] = {'status': 'COMPLETED'}
                raise requests.ReadTimeout('x')
            return self.api(methode, url, json, headers, timeout)
        with patch.object(requests, 'request', perdu):
            r = self.ad.verser(DemandeVersement(reference='PAYOUT-1', reference_externe=ident, montant=1000, devise='XAF',
                                                pays_code='CM', operateur='orange_money', telephone='693456789'))
        self.assertEqual(r.statut, VERSE)

    def test_reconciliation_not_found_ancien_echoue(self):
        self.api.exception = requests.ReadTimeout('read timeout')
        executer_retrait(self.retrait)
        t = self.tentative()
        self.assertEqual(t.statut, 'en_attente')
        self.assertIsNone(verifier_tentative_versement(t))  # trop tôt
        TentativePaiement.objects.filter(pk=t.pk).update(created_at=timezone.now() - timedelta(minutes=6))
        self.assertEqual(verifier_tentative_versement(self.tentative()), ECHEC)
        self.retrait.refresh_from_db()
        self.assertEqual(self.retrait.statut, 'en_attente')  # relançable

    def test_refus_et_numero_faux(self):
        self.api.payout = Reponse({'status': 'REJECTED', 'failureReason': {'failureCode': 'INVALID_PHONE_NUMBER'}})
        d = DemandeVersement(reference='PAYOUT-1', reference_externe=str(uuid.uuid4()), montant=1000, devise='XAF',
                             pays_code='CM', operateur='orange_money', telephone='693456789')
        r = self.ad.verser(d)
        self.assertEqual((r.statut, r.basculer), (ECHEC, False))
        self.api.payout = Reponse({'status': 'REJECTED', 'failureReason': {'failureCode': 'PROVIDER_TEMPORARILY_UNAVAILABLE'}})
        self.assertEqual(self.ad.verser(d).basculer, True)
        self.api.payout = Reponse({'status': 'ENQUEUED'})
        self.assertEqual(self.ad.verser(d).statut, EN_COURS)
