"""Remboursements clients par l'admin : PawaPay (vrai remboursement du dépôt),
autres agrégateurs (versement Mobile Money), manuel, imputation au restaurant,
plafonds, page admin."""
import json
import uuid
from unittest.mock import patch

import jwt
import requests
from django.core.cache import cache
from django.test import Client, TestCase, override_settings

from .models import (
    Agregateur, AuditLog, Commande, Operateur, RemboursementClient, RestaurantProfile, RoutePaiement,
    TentativePaiement, Transaction, User,
)
from .paiements import remboursements as service
from .paiements import routeur
from .views.resto_ws import _solde_disponible

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'tests-remboursements'}}
CLES = dict(
    PAWAPAY_API_TOKEN='jeton-test', PAWAPAY_BASE_URL='https://api.sandbox.pawapay.io',
    CAMPAY_USERNAME='u', CAMPAY_PASSWORD='p', CAMPAY_WEBHOOK_KEY='cle-webhook', CAMPAY_PERMANENT_TOKEN='',
    CAMPAY_BASE_URL='https://demo.campay.net/api', CINETPAY_API_KEY='', CAMERPAY_PAYOUT_ENABLED=False,
    EMAIL_ASYNC=False, EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend', ADMIN_ALERT_EMAILS=[],
)


class Reponse:
    def __init__(self, donnees, code=200):
        self.donnees, self.status_code = donnees, code

    def json(self):
        return self.donnees


class FausseAPI:
    """PawaPay (refunds) + Campay (withdraw) simulés."""

    def __init__(self):
        self.appels = []
        self.refund = None
        self.statuts = {}

    def __call__(self, methode, url, json=None, headers=None, timeout=None):
        self.appels.append((methode, url, json))
        if 'pawapay' in url:
            chemin = url.split('pawapay.io', 1)[-1]
            if chemin == '/v2/refunds':
                return self.refund or Reponse({'refundId': json['refundId'], 'status': 'ACCEPTED'})
            if chemin.startswith('/v2/refunds/'):
                ident = chemin.rsplit('/', 1)[-1]
                return Reponse({'status': 'FOUND', 'data': self.statuts[ident]} if ident in self.statuts else {'status': 'NOT_FOUND'})
        if 'campay' in url:
            chemin = url.split('/api', 1)[-1]
            if chemin == '/token/':
                return Reponse({'token': 'jwt', 'expires_in': 3600})
            if chemin == '/withdraw/':
                return Reponse({'reference': 'cp-w-9', 'status': 'PENDING'})
            if chemin.startswith('/transaction/'):
                return Reponse(self.statuts.get('cp-w-9', {}))
        return Reponse({}, 404)

    def vers(self, morceau):
        return [a for a in self.appels if morceau in a[1]]


@override_settings(CACHES=LOCMEM, **CLES)
class BaseRemboursement(TestCase):
    def setUp(self):
        cache.clear()
        self.api = FausseAPI()
        p = patch.object(requests, 'request', self.api)
        p.start()
        self.addCleanup(p.stop)
        Agregateur.objects.filter(code__in=['pawapay', 'campay']).update(actif=True)
        routeur.invalider_cache()
        patron = User.objects.create_user(username='p@rb.cm', email='p@rb.cm', password='x', role='restaurant')
        self.resto = RestaurantProfile.objects.create(user=patron, nom='Chez R', adresse='-', ville='Douala',
                                                      commission_rate=10, is_verified=True)
        self.client_user = User.objects.create_user(username='c@rb.cm', email='c@rb.cm', password='x', role='client',
                                                    telephone='690112233')
        self.admin = User.objects.create_user(username='a@rb.cm', email='a@rb.cm', password='x', role='admin')
        self.commande = Commande.objects.create(client=self.client_user, restaurant=self.resto, montant_total=5000,
                                                montant_restaurant=4000, statut='livree', paiement_confirme=True,
                                                adresse_livraison='-')

    def paiement(self, agregateur, reference='EEUEZ-1-AAA'):
        self.depot_id = str(uuid.uuid4())
        return Transaction.objects.create(
            commande=self.commande, type='paiement_client', montant=5000, mode_paiement='orange_money',
            statut='complete', reference=reference, agregateur=agregateur, operateur='orange_money',
            provider_reference=self.depot_id if agregateur == 'pawapay' else 'cp-c-1')

    def creer(self, **extra):
        base = dict(reference='EEUEZ-1-AAA', montant=2000, motif='Boisson manquante, confirmé par le restaurant.',
                    imputation='plateforme', admin=self.admin, telephone='690112233', operateur='orange_money')
        base.update(extra)
        return service.creer(**base)


class PawaPayRemboursementTests(BaseRemboursement):
    def test_vrai_remboursement_du_depot_puis_callback(self):
        self.paiement('pawapay')
        r = service.executer(self.creer())
        self.assertEqual((r.mode, r.statut, r.agregateur), ('api', 'en_cours', 'pawapay'))
        corps = self.api.vers('/v2/refunds')[0][2]
        self.assertEqual((corps['depositId'], corps['amount'], corps['currency']), (self.depot_id, '2000', 'XAF'))
        t = TentativePaiement.objects.get(objet='remboursement')
        self.assertEqual(corps['refundId'], t.reference_externe)
        self.api.statuts[t.reference_externe] = {'status': 'COMPLETED'}
        with patch('core.push.envoyer_push') as push:
            with self.captureOnCommitCallbacks(execute=True):
                rep = Client().post('/api/paiements/pawapay/notify/', json.dumps({'refundId': t.reference_externe, 'status': 'COMPLETED'}),
                                    content_type='application/json')
        self.assertEqual(rep.status_code, 200)
        r.refresh_from_db()
        self.assertEqual(r.statut, 'rembourse')
        self.assertTrue(push.called)

    def test_callback_forge_ne_rembourse_pas(self):
        self.paiement('pawapay')
        service.executer(self.creer())
        t = TentativePaiement.objects.get(objet='remboursement')
        self.api.statuts[t.reference_externe] = {'status': 'PROCESSING'}
        Client().post('/api/paiements/pawapay/notify/', json.dumps({'refundId': t.reference_externe, 'status': 'COMPLETED'}),
                      content_type='application/json')
        self.assertEqual(RemboursementClient.objects.get().statut, 'en_cours')

    def test_refus_pawapay_sans_bascule(self):
        self.paiement('pawapay')
        self.api.refund = Reponse({'status': 'REJECTED', 'rejectionReason': {
            'rejectionCode': 'DEPOSIT_ALREADY_REFUNDED', 'rejectionMessage': 'Requested deposit has been already refunded'}})
        r = service.executer(self.creer())
        self.assertEqual(r.statut, 'echoue')
        self.assertIn('DEPOSIT_ALREADY_REFUNDED', r.message)
        self.assertEqual(self.api.vers('campay'), [])  # jamais versé autrement

    def test_verification_planifiee(self):
        self.paiement('pawapay')
        r = service.executer(self.creer())
        t = TentativePaiement.objects.get(objet='remboursement')
        self.api.statuts[t.reference_externe] = {'status': 'COMPLETED'}
        r = service.verifier(r)
        self.assertEqual(r.statut, 'rembourse')


class VersementRemboursementTests(BaseRemboursement):
    def setUp(self):
        super().setUp()
        RoutePaiement.objects.filter(sens='retrait').delete()  # routes de la migration 0054
        RoutePaiement.objects.create(sens='retrait', pays_code='CM', operateur=Operateur.objects.get(code='orange_money'),
                                     agregateur=Agregateur.objects.get(code='campay'), priorite=1)
        routeur.invalider_cache()

    def test_paiement_campay_rembourse_par_versement(self):
        self.paiement('campay')
        r = service.executer(self.creer())
        self.assertEqual((r.mode, r.statut, r.agregateur), ('versement', 'en_cours', 'campay'))
        corps = self.api.vers('/withdraw/')[0][2]
        self.assertEqual((corps['to'], corps['amount']), ('237690112233', '2000'))
        t = TentativePaiement.objects.get(objet='remboursement')
        self.api.statuts['cp-w-9'] = {'reference': 'cp-w-9', 'status': 'SUCCESSFUL', 'endpoint': 'withdraw',
                                      'external_reference': t.reference_externe}
        rep = Client().get('/api/paiements/campay/notify/', {
            'reference': 'cp-w-9', 'status': 'SUCCESSFUL', 'endpoint': 'withdraw',
            'signature': jwt.encode({'iat': 1}, 'cle-webhook', algorithm='HS256')})
        self.assertEqual(rep.status_code, 200)
        r.refresh_from_db()
        self.assertEqual(r.statut, 'rembourse')

    def test_numero_obligatoire_pour_un_versement(self):
        self.paiement('campay')
        with self.assertRaises(service.RemboursementImpossible):
            self.creer(telephone='')


class ManuelEtPlafondsTests(BaseRemboursement):
    def test_sans_agregateur_a_verser_a_la_main(self):
        RoutePaiement.objects.filter(sens='retrait').delete()
        self.paiement('campay')  # aucune route de retrait
        r = service.executer(self.creer())
        self.assertEqual((r.mode, r.statut), ('manuel', 'a_traiter'))
        with self.assertRaises(service.RemboursementImpossible):
            service.marquer_rembourse_manuellement(r, '')
        r = service.marquer_rembourse_manuellement(r, 'MP251011.1203.A1')
        self.assertEqual((r.statut, r.reference_manuelle), ('rembourse', 'MP251011.1203.A1'))

    def test_jamais_plus_que_le_montant_paye(self):
        self.paiement('campay')
        service.executer(self.creer(montant=3000))
        self.assertEqual(service.source('EEUEZ-1-AAA').restant, 2000)
        with self.assertRaises(service.RemboursementImpossible):
            self.creer(montant=2500)
        self.creer(montant=2000)
        self.assertEqual(service.source('EEUEZ-1-AAA').restant, 0)

    def test_un_echec_libere_le_montant(self):
        self.paiement('pawapay')
        self.api.refund = Reponse({'status': 'REJECTED', 'failureReason': {'failureCode': 'REFUND_IN_PROGRESS'}})
        service.executer(self.creer(montant=5000))
        self.assertEqual(service.source('EEUEZ-1-AAA').restant, 5000)

    def test_validations(self):
        self.paiement('campay')
        with self.assertRaises(service.RemboursementImpossible):
            self.creer(motif='court')
        with self.assertRaises(service.RemboursementImpossible):
            self.creer(montant=0)
        with self.assertRaises(service.RemboursementImpossible):
            self.creer(imputation='partage', part_restaurant=2000)  # doit être < montant
        with self.assertRaises(service.RemboursementImpossible):
            self.creer(reference='EEUEZ-404')

    def test_paiement_non_paye_non_remboursable(self):
        t = self.paiement('campay')
        t.statut = 'en_attente'
        t.save()
        self.assertIsNone(service.source('EEUEZ-1-AAA'))


class ImputationTests(BaseRemboursement):
    def test_part_du_restaurant_deduite_de_son_solde(self):
        self.paiement('campay')
        self.assertEqual(_solde_disponible(self.resto), 4000)
        r = service.executer(self.creer(imputation='partage', part_restaurant=500))
        self.assertEqual(r.part_restaurant, 500)
        self.assertEqual(_solde_disponible(self.resto), 3500)
        r.statut = 'echoue'
        r.save()
        self.assertEqual(_solde_disponible(self.resto), 4000)  # échec : rien n'est retenu

    def test_imputation_totale_et_plateforme(self):
        self.paiement('campay')
        r = self.creer(imputation='restaurant')
        self.assertEqual((r.part_restaurant, r.restaurant), (2000, self.resto))
        r2 = self.creer(imputation='plateforme', montant=1000)
        self.assertEqual((r2.part_restaurant, r2.restaurant), (0, None))


class AdminRemboursementsTests(BaseRemboursement):
    def setUp(self):
        super().setUp()
        self.paiement('pawapay')
        self.web = Client()
        self.web.force_login(self.admin)

    def test_parcours_complet(self):
        page = self.web.get('/admin-panel/remboursements/?q=c@rb.cm')
        self.assertContains(page, 'EEUEZ-1-AAA')
        self.assertContains(self.web.get('/admin-panel/remboursements/nouveau/?ref=EEUEZ-1-AAA'), 'vrai remboursement')
        rep = self.web.post('/admin-panel/remboursements/nouveau/', {
            'reference': 'EEUEZ-1-AAA', 'montant': 1500, 'imputation': 'restaurant', 'restaurant': self.resto.pk,
            'motif': 'Plat froid à la livraison, geste commercial validé.'})
        r = RemboursementClient.objects.get()
        self.assertRedirects(rep, f'/admin-panel/remboursements/{r.pk}/')
        self.assertEqual((r.statut, r.part_restaurant, r.cree_par), ('en_cours', 1500, self.admin))
        self.assertTrue(AuditLog.objects.filter(action='REMBOURSEMENT_CLIENT', object_id=str(r.pk)).exists())
        self.assertEqual(self.web.get(f'/admin-panel/remboursements/{r.pk}/').status_code, 200)
        t = TentativePaiement.objects.get(objet='remboursement')
        self.api.statuts[t.reference_externe] = {'status': 'COMPLETED'}
        self.web.post(f'/admin-panel/remboursements/{r.pk}/action/', {'action': 'verifier'})
        r.refresh_from_db()
        self.assertEqual(r.statut, 'rembourse')
        self.assertEqual(self.web.get('/admin-panel/remboursements/?statut=rembourse').status_code, 200)

    def test_erreur_affichee_sans_creation(self):
        rep = self.web.post('/admin-panel/remboursements/nouveau/', {
            'reference': 'EEUEZ-1-AAA', 'montant': 9999, 'imputation': 'plateforme', 'motif': 'Motif suffisamment long.'})
        self.assertContains(rep, 'Montant trop élevé')
        self.assertFalse(RemboursementClient.objects.exists())

    def test_relance_apres_echec(self):
        self.api.refund = Reponse({'status': 'REJECTED', 'failureReason': {'failureCode': 'REFUND_IN_PROGRESS'}})
        r = service.executer(self.creer())
        self.api.refund = None
        rep = self.web.post(f'/admin-panel/remboursements/{r.pk}/action/', {'action': 'relancer'})
        nouveau = RemboursementClient.objects.exclude(pk=r.pk).get()
        self.assertRedirects(rep, f'/admin-panel/remboursements/{nouveau.pk}/')
        self.assertEqual(nouveau.statut, 'en_cours')

    def test_reserve_aux_admins(self):
        web = Client()
        web.force_login(self.client_user)
        self.assertNotEqual(web.get('/admin-panel/remboursements/').status_code, 200)
        web.post('/admin-panel/remboursements/nouveau/', {'reference': 'EEUEZ-1-AAA', 'montant': 100,
                                                          'imputation': 'plateforme', 'motif': 'tentative frauduleuse'})
        self.assertFalse(RemboursementClient.objects.exists())
