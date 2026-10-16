"""Versements (retraits restaurants, paiements livreurs) par agrégateur :
routes « retrait », bascule seulement si l'échec est CERTAIN, jamais de
double versement en cas de doute, vérification et webhooks."""
import json
from unittest.mock import patch

import jwt
import requests
from django.core.cache import cache
from django.test import Client, TestCase, override_settings

from .models import (
    AlerteAdmin, Agregateur, Operateur, RestaurantProfile, RetraitFonds, RoutePaiement, TentativePaiement, User,
)
from .models_livraison import PaiementLivreur
from .paiements import routeur
from .paiements.adaptateurs import campay as cm
from .paiements.versements import verifier_tentative_versement
from .payout import executer_retrait
from .payout_livreur import declencher_paiement_livreur

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'tests-versements'}}
CLES = dict(
    CAMPAY_USERNAME='u', CAMPAY_PASSWORD='p', CAMPAY_WEBHOOK_KEY='cle-webhook', CAMPAY_PERMANENT_TOKEN='',
    CAMPAY_BASE_URL='https://demo.campay.net/api',
    CINETPAY_API_KEY='sk_test_cle', CINETPAY_API_PASSWORD='mdp', CINETPAY_BASE_URL='', CINETPAY_PAYS='CM',
    CAMERPAY_TOKEN='', CAMERPAY_CALLBACK_SECRET='', CAMERPAY_PAYOUT_ENABLED=False,
    EMAIL_ASYNC=False, EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend', ADMIN_ALERT_EMAILS=[],
)


class Reponse:
    def __init__(self, donnees, code=200):
        self.donnees, self.status_code = donnees, code

    def json(self):
        return self.donnees


class FausseAPI:
    """Campay + CinetPay simulés (un seul point d'entrée : requests.request)."""

    def __init__(self):
        self.appels = []
        self.withdraw = []            # réponses successives de Campay /withdraw/
        self.campay_statut = {}       # GET /transaction/<ref>/
        self.transfer = None          # réponse de CinetPay /v1/transfer
        self.transfer_statut = None   # GET /v1/transfer/<id>

    def __call__(self, methode, url, json=None, headers=None, timeout=None):
        self.appels.append((methode, url, json))
        if 'campay' in url:
            chemin = url.split('/api', 1)[-1]
            if chemin == '/token/':
                return Reponse({'token': 'jwt', 'expires_in': 3600})
            if chemin == '/withdraw/':
                r = self.withdraw.pop(0) if self.withdraw else Reponse({'reference': 'cp-w-1', 'status': 'PENDING'})
                if isinstance(r, Exception):
                    raise r
                return r
            if chemin.startswith('/transaction/'):
                return Reponse(self.campay_statut)
        if 'cinetpay' in url:
            chemin = url.split('cinetpay.net', 1)[-1]
            if chemin == '/v1/oauth/login':
                return Reponse({'code': 200, 'status': 'OK', 'access_token': 'jwt-cp', 'expires_in': 86400})
            if chemin == '/v1/transfer':
                return self.transfer or Reponse({
                    'code': 2002, 'status': 'PENDING', 'transaction_id': 'cp-t-1',
                    'merchant_transaction_id': json['merchant_transaction_id'], 'notify_token': 'nt-t'})
            if chemin.startswith('/v1/transfer/'):
                return Reponse(self.transfer_statut or {'code': 100, 'status': 'SUCCESS', 'transaction_id': 'cp-t-1'})
        return Reponse({'detail': 'not found'}, 404)

    def appels_vers(self, morceau):
        return [a for a in self.appels if morceau in a[1]]


@override_settings(CACHES=LOCMEM, **CLES)
class BaseVersement(TestCase):
    def setUp(self):
        cache.clear()
        self.api = FausseAPI()
        p = patch.object(requests, 'request', self.api)
        p.start()
        self.addCleanup(p.stop)
        Agregateur.objects.filter(code__in=['campay', 'cinetpay']).update(actif=True)
        mtn = Operateur.objects.get(code='mtn_momo')
        for code, prio in (('campay', 1), ('cinetpay', 2)):
            RoutePaiement.objects.create(sens='retrait', pays_code='CM', operateur=mtn,
                                         agregateur=Agregateur.objects.get(code=code), priorite=prio)
        routeur.invalider_cache()
        patron = User.objects.create_user(username='p@v.cm', email='p@v.cm', password='x', role='restaurant')
        self.resto = RestaurantProfile.objects.create(user=patron, nom='Chez V', adresse='-', ville='Douala',
                                                      commission_rate=10, is_verified=True)
        self.retrait = RetraitFonds.objects.create(restaurant=self.resto, montant=20000, mode_paiement='mtn_money',
                                                   numero_compte='690112233')

    def tentatives(self):
        return list(TentativePaiement.objects.filter(sens='retrait').order_by('created_at', 'pk'))


class VersementRetraitTests(BaseVersement):
    def test_versement_campay_puis_confirmation_par_webhook(self):
        res = executer_retrait(self.retrait)
        self.retrait.refresh_from_db()
        self.assertEqual((res.status, self.retrait.statut, self.retrait.agregateur), ('en_attente', 'approuve', 'campay'))
        [t] = self.tentatives()
        corps = self.api.appels_vers('/withdraw/')[0][2]
        self.assertEqual((corps['to'], corps['amount']), ('237690112233', '20000'))
        self.assertEqual(corps['external_reference'], t.reference_externe)
        self.assertEqual((t.reference, t.objet, t.provider_reference), ('PAYOUT-%d' % self.retrait.pk, 'retrait_restaurant', 'cp-w-1'))

        self.api.campay_statut = {'reference': 'cp-w-1', 'status': 'SUCCESSFUL', 'endpoint': 'withdraw',
                                  'external_reference': t.reference_externe, 'amount': 20000.0}
        r = Client().get('/api/paiements/campay/notify/', {
            'reference': 'cp-w-1', 'status': 'SUCCESSFUL', 'endpoint': 'withdraw',
            'signature': jwt.encode({'iat': 1}, 'cle-webhook', algorithm='HS256')})
        self.assertEqual(r.status_code, 200)
        self.retrait.refresh_from_db()
        self.assertEqual(self.retrait.statut, 'paye')
        self.assertIsNotNone(self.retrait.processed_at)

    def test_webhook_retrait_falsifie_refuse(self):
        executer_retrait(self.retrait)
        r = Client().get('/api/paiements/campay/notify/', {
            'reference': 'cp-w-1', 'status': 'SUCCESSFUL', 'endpoint': 'withdraw',
            'signature': jwt.encode({'iat': 1}, 'autre-cle', algorithm='HS256')})
        self.assertEqual(r.status_code, 403)
        self.retrait.refresh_from_db()
        self.assertEqual(self.retrait.statut, 'approuve')

    def test_solde_insuffisant_bascule_vers_le_secours(self):
        self.api.withdraw = [Reponse({'message': 'Insufficient balance', 'error_code': 'ER301'}, 400)]
        res = executer_retrait(self.retrait)
        self.retrait.refresh_from_db()
        self.assertEqual((res.status, self.retrait.agregateur), ('en_attente', 'cinetpay'))
        corps = self.api.appels_vers('/v1/transfer')[0][2]
        self.assertEqual((corps['payment_method'], corps['phone_number'], corps['amount']), ('MTN_CM', '+237690112233', 20000))
        statuts = [(t.agregateur, t.statut, t.bascule) for t in self.tentatives()]
        self.assertEqual(statuts, [('campay', 'echec_lancement', False), ('cinetpay', 'en_attente', True)])
        self.assertTrue(AlerteAdmin.objects.filter(titre__icontains='basculé').exists())

    def test_solde_insuffisant_en_401_sans_renvoi(self):
        """Réponse réelle du bac à sable Campay : ER301 avec un HTTP 401."""
        self.api.withdraw = [Reponse({'status': 'error', 'error_code': 'ER301', 'message': 'Insufficient  balance'}, 401)]
        executer_retrait(self.retrait)
        self.assertEqual(len(self.api.appels_vers('/withdraw/')), 1)  # pas de reconnexion + renvoi
        self.retrait.refresh_from_db()
        self.assertEqual(self.retrait.agregateur, 'cinetpay')

    def test_connexion_impossible_bascule(self):
        self.api.withdraw = [requests.ConnectTimeout('connect timeout')]
        executer_retrait(self.retrait)
        self.retrait.refresh_from_db()
        self.assertEqual(self.retrait.agregateur, 'cinetpay')

    def test_doute_aucune_bascule_puis_verification_idempotente(self):
        """Délai de lecture dépassé : l'argent est peut-être parti → JAMAIS renvoyé ailleurs."""
        self.api.withdraw = [requests.ReadTimeout('read timeout')]
        res = executer_retrait(self.retrait)
        self.retrait.refresh_from_db()
        self.assertEqual((res.status, self.retrait.statut, self.retrait.agregateur), ('en_attente', 'approuve', 'campay'))
        self.assertEqual(self.api.appels_vers('/v1/transfer'), [])  # pas de second versement
        self.assertTrue(AlerteAdmin.objects.filter(titre__icontains='incertain', niveau='critique').exists())
        # Réconciliation : on renvoie la MÊME demande (idempotente chez Campay)
        [t] = self.tentatives()
        self.api.withdraw = [Reponse({'reference': 'cp-w-1', 'status': 'SUCCESSFUL'})]
        self.assertEqual(verifier_tentative_versement(t), 'paye')
        refs = {a[2]['external_reference'] for a in self.api.appels_vers('/withdraw/')}
        self.assertEqual(refs, {t.reference_externe})
        self.retrait.refresh_from_db()
        self.assertEqual(self.retrait.statut, 'paye')

    def test_erreur_5xx_consideree_comme_doute(self):
        self.api.withdraw = [Reponse({}, 502)]
        executer_retrait(self.retrait)
        self.assertEqual(self.api.appels_vers('/v1/transfer'), [])

    def test_numero_invalide_pas_de_bascule(self):
        self.api.withdraw = [Reponse({'message': 'Invalid phone', 'error_code': 'ER101'}, 400)]
        res = executer_retrait(self.retrait)
        self.retrait.refresh_from_db()
        self.assertEqual((res.status, self.retrait.statut), ('echec', 'en_attente'))  # l'admin peut corriger et relancer
        self.assertEqual(self.api.appels_vers('/v1/transfer'), [])

    def test_echec_confirme_plus_tard_rend_le_retrait_relancable(self):
        executer_retrait(self.retrait)
        [t] = self.tentatives()
        self.api.campay_statut = {'reference': 'cp-w-1', 'status': 'FAILED', 'endpoint': 'withdraw',
                                  'external_reference': t.reference_externe}
        self.assertEqual(verifier_tentative_versement(t), 'echec')
        self.retrait.refresh_from_db()
        self.assertEqual(self.retrait.statut, 'en_attente')
        self.assertIn('à relancer', self.retrait.payout_message)
        # Idempotent : une 2e confirmation (webhook + vérification) ne change rien
        self.retrait.statut = 'approuve'
        self.retrait.save()
        verifier_tentative_versement(TentativePaiement.objects.get(pk=t.pk))
        self.retrait.refresh_from_db()
        self.assertEqual(self.retrait.statut, 'approuve')

    def test_sans_route_de_retrait_versement_manuel(self):
        RoutePaiement.objects.filter(sens='retrait').delete()
        routeur.invalider_cache()
        res = executer_retrait(self.retrait)
        self.retrait.refresh_from_db()
        self.assertEqual((res.status, self.retrait.statut, self.retrait.agregateur), ('en_attente', 'approuve', ''))
        self.assertEqual(self.api.appels, [])

    def test_routes_d_encaissement_ignorees_pour_un_retrait(self):
        RoutePaiement.objects.filter(sens='retrait').update(sens='encaissement')
        routeur.invalider_cache()
        self.assertEqual(routeur.candidats('CM', 'Douala', 'mtn_momo', sens='retrait'), [])

    def test_restaurant_non_verifie_jamais_verse(self):
        self.resto.is_verified = False
        self.resto.save()
        self.assertEqual(executer_retrait(self.retrait).status, 'echec')
        self.assertEqual(self.api.appels, [])


class VersementCinetPayTests(BaseVersement):
    def setUp(self):
        super().setUp()
        RoutePaiement.objects.filter(sens='retrait', agregateur__code='campay').delete()
        routeur.invalider_cache()

    def test_transfert_puis_webhook_authentifie(self):
        executer_retrait(self.retrait)
        [t] = self.tentatives()
        self.assertEqual((t.agregateur, t.provider_reference, t.jeton_notification), ('cinetpay', 'cp-t-1', 'nt-t'))
        corps = {'notify_token': 'nt-t', 'transaction_id': 'cp-t-1'}
        self.assertEqual(Client().post('/api/paiements/cinetpay/notify/', json.dumps({**corps, 'notify_token': 'x'}),
                                       content_type='application/json').status_code, 403)
        self.assertEqual(Client().post('/api/paiements/cinetpay/notify/', json.dumps(corps),
                                       content_type='application/json').status_code, 200)
        self.retrait.refresh_from_db()
        self.assertEqual(self.retrait.statut, 'paye')

    def test_transfert_deja_existant_traite_comme_doute(self):
        self.api.transfer = Reponse({'code': 1200, 'status': 'TRANSACTION_EXIST', 'description': 'exists'})
        executer_retrait(self.retrait)
        self.retrait.refresh_from_db()
        self.assertEqual(self.retrait.statut, 'approuve')
        self.assertTrue(AlerteAdmin.objects.filter(titre__icontains='incertain').exists())


class VersementLivreurTests(BaseVersement):
    def setUp(self):
        super().setUp()
        self.livreur = User.objects.create_user(username='l@v.cm', email='l@v.cm', password='x', role='livreur',
                                                paiement_numero='650000000', paiement_operateur='mtn_money',
                                                identite_verifiee=True, gain_total=5000)

    def test_versement_livreur_puis_echec_reconstitue_le_solde(self):
        paiement = declencher_paiement_livreur(self.livreur)
        self.assertEqual((paiement.statut, paiement.agregateur), ('approuve', 'campay'))
        self.livreur.refresh_from_db()
        self.assertEqual(int(self.livreur.solde_livreur), 0)
        [t] = self.tentatives()
        self.assertEqual(t.objet, 'paiement_livreur')
        self.api.campay_statut = {'reference': 'cp-w-1', 'status': 'FAILED', 'endpoint': 'withdraw',
                                  'external_reference': t.reference_externe}
        verifier_tentative_versement(t)
        paiement.refresh_from_db()
        self.livreur.refresh_from_db()
        self.assertEqual(paiement.statut, 'refuse')
        self.assertEqual(int(self.livreur.solde_livreur), 5000)

    def test_versement_livreur_confirme(self):
        paiement = declencher_paiement_livreur(self.livreur)
        [t] = self.tentatives()
        self.api.campay_statut = {'reference': 'cp-w-1', 'status': 'SUCCESSFUL', 'endpoint': 'withdraw',
                                  'external_reference': t.reference_externe}
        with patch('core.push.envoyer_push') as push:
            verifier_tentative_versement(t)
        paiement.refresh_from_db()
        self.assertEqual(paiement.statut, 'paye')
        self.assertTrue(push.called)


class CommandeVerificationTests(BaseVersement):
    def test_commande_verifie_aussi_les_versements(self):
        from datetime import timedelta
        from io import StringIO
        from django.core.management import call_command
        from django.utils import timezone
        executer_retrait(self.retrait)
        [t] = self.tentatives()
        TentativePaiement.objects.filter(pk=t.pk).update(created_at=timezone.now() - timedelta(minutes=10))
        self.api.campay_statut = {'reference': 'cp-w-1', 'status': 'SUCCESSFUL', 'endpoint': 'withdraw',
                                  'external_reference': t.reference_externe}
        sortie = StringIO()
        call_command('verifier_paiements', stdout=sortie)
        self.assertIn('1 versé', sortie.getvalue())
        self.retrait.refresh_from_db()
        self.assertEqual(self.retrait.statut, 'paye')


class AdminRetraitsTests(BaseVersement):
    def setUp(self):
        super().setUp()
        admin = User.objects.create_user(username='a@v.cm', email='a@v.cm', password='x', role='admin')
        self.web = Client()
        self.web.force_login(admin)

    def test_pages(self):
        for url in ['/admin-panel/paiements/?sens=retrait', '/admin-panel/paiements/routes/nouvelle/?sens=retrait',
                    '/admin-panel/paiements/journal/?sens=retrait', '/admin-panel/finances/retraits/']:
            self.assertEqual(self.web.get(url).status_code, 200, url)
        page = self.web.get('/admin-panel/paiements/?sens=retrait').content.decode()
        self.assertIn('Retraits', page)
        self.assertIn('Versement automatique par agrégateur', self.web.get('/admin-panel/finances/retraits/').content.decode())

    def test_creer_route_de_retrait(self):
        orange = Operateur.objects.get(code='orange_money')
        r = self.web.post('/admin-panel/paiements/routes/nouvelle/', {
            'sens': 'retrait', 'pays_code': 'CM', 'operateur': orange.pk,
            'agregateur': Agregateur.objects.get(code='campay').pk, 'priorite': 1, 'actif': 'on'})
        self.assertEqual(r.status_code, 302)
        self.assertIn('sens=retrait', r['Location'])
        self.assertTrue(RoutePaiement.objects.filter(sens='retrait', operateur=orange).exists())
        self.assertFalse(RoutePaiement.objects.filter(sens='encaissement', operateur=orange, agregateur__code='campay').exists())

    def test_bascule_de_crise_des_retraits(self):
        self.web.post('/admin-panel/paiements/bascule/', {'sens': 'retrait', 'pays': 'CM', 'operateur': 'mtn_momo',
                                                          'agregateur': 'cinetpay'})
        self.assertEqual(routeur.candidats('CM', '', 'mtn_momo', sens='retrait'), ['cinetpay', 'campay'])
        self.assertEqual(routeur.candidats('CM', '', 'mtn_momo'), [])  # encaissements inchangés

    def test_agregateur_sans_retrait_refuse_en_bascule(self):
        Agregateur.objects.filter(code='camerpay').update(actif=True)
        with self.settings(CAMERPAY_TOKEN='t', CAMERPAY_CALLBACK_SECRET='s'):
            self.web.post('/admin-panel/paiements/bascule/', {'sens': 'retrait', 'pays': 'CM', 'agregateur': 'camerpay'})
        self.assertFalse(RoutePaiement.objects.filter(sens='retrait', agregateur__code='camerpay').exists())


class VersementsAuditTests(BaseVersement):
    """Versements CamerPay sans suivi, virement bancaire, webhook pendant l'appel."""

    def tentative_camerpay(self, minutes=60):
        from datetime import timedelta
        from django.utils import timezone
        t = TentativePaiement.objects.create(
            sens='retrait', reference=f'PAYOUT-{self.retrait.pk}', objet='retrait_restaurant', agregateur='camerpay',
            montant=20000, pays_code='CM', statut='en_attente', provider_reference='batch-1')
        TentativePaiement.objects.filter(pk=t.pk).update(created_at=timezone.now() - timedelta(minutes=minutes))
        return t

    def test_versement_camerpay_verifie_sans_erreur_ni_appel(self):
        t = self.tentative_camerpay()
        with self.assertNoLogs('core.paiements.versements', level='ERROR'):
            self.assertIsNone(verifier_tentative_versement(t))

    def test_versement_camerpay_alerte_a_confirmer_puis_cloture_par_l_admin(self):
        from io import StringIO
        from django.core.management import call_command
        t = self.tentative_camerpay()
        call_command('verifier_paiements', stdout=StringIO())
        titres = list(AlerteAdmin.objects.values_list('titre', flat=True))
        self.assertTrue(any('à confirmer à la main' in x for x in titres), titres)
        self.assertFalse(any('sans résultat' in x for x in titres), titres)

        admin = User.objects.create_user(username='adm@v.cm', password='x', role='admin')
        web = Client()
        web.force_login(admin)
        web.post('/admin-panel/finances/retraits/', {'retrait_id': self.retrait.pk, 'action': 'payer'})
        t.refresh_from_db()
        self.assertEqual(t.statut, 'complete')

    def test_virement_bancaire_jamais_envoye_a_un_agregateur(self):
        self.retrait.mode_paiement, self.retrait.numero_compte = 'carte', 'CM21 10005 00001 0123456789'
        self.retrait.save()
        with self.settings(CAMERPAY_PAYOUT_ENABLED=True, CAMERPAY_TOKEN='t'), \
                patch('core.payout.initier_payout_batch') as batch:
            res = executer_retrait(self.retrait)
        batch.assert_not_called()
        self.assertEqual(self.api.appels, [])
        self.retrait.refresh_from_db()
        self.assertEqual((res.status, self.retrait.statut), ('en_attente', 'approuve'))
        self.assertIn('Virement bancaire', self.retrait.payout_message)

    def test_hors_cameroun_sans_route_pas_de_camerpay(self):
        self.resto.pays = 'Sénégal'
        self.resto.save()
        with self.settings(CAMERPAY_PAYOUT_ENABLED=True, CAMERPAY_TOKEN='t'), \
                patch('core.payout.initier_payout_batch') as batch:
            res = executer_retrait(self.retrait)
        batch.assert_not_called()
        self.assertEqual(res.status, 'en_attente')

    def test_webhook_arrive_pendant_l_appel_n_est_pas_ecrase(self):
        from core.paiements.base import EN_COURS, ResultatVersement

        def verse_instantanement(**kwargs):
            # Le webhook « versé » est traité avant que la réponse ne revienne.
            RetraitFonds.objects.filter(pk=self.retrait.pk).update(statut='paye', payout_message='Versé via Campay.')
            return ResultatVersement(EN_COURS, provider_reference='cp-w-1'), 'campay'

        with patch('core.paiements.versements.verser', side_effect=verse_instantanement):
            executer_retrait(self.retrait)
        self.retrait.refresh_from_db()
        self.assertEqual((self.retrait.statut, self.retrait.payout_message, self.retrait.agregateur),
                         ('paye', 'Versé via Campay.', 'campay'))


class MultiAgregateurRetraitTests(BaseVersement):
    """Compte de versement selon les opérateurs du pays, trésorerie par agrégateur."""

    def setUp(self):
        super().setUp()
        self.resto.user.set_password('mdp')
        self.resto.user.save()
        self.web = Client()
        self.web.force_login(self.resto.user)

    def enregistrer(self, mode, numero='0701020304'):
        self.web.post('/admin-panel/resto/finances/', {'form': 'compte_versement', 'mode_paiement': mode,
                                                       'numero_compte': numero, 'mot_de_passe': 'mdp'})
        self.resto.refresh_from_db()

    def test_operateur_hors_routes_du_pays_refuse(self):
        self.enregistrer('wave')  # Cameroun : seules les routes MTN existent
        self.assertEqual(self.resto.versement_mode, '')
        self.enregistrer('mtn_momo', '690112233')
        self.assertEqual(self.resto.versement_mode, 'mtn_momo')

    def test_wave_en_cote_d_ivoire_verse_par_l_operateur_exact(self):
        from core.models import Commande
        Agregateur.objects.filter(code='pawapay').update(actif=True)
        wave, _ = Operateur.objects.get_or_create(code='wave', defaults={'nom': 'Wave'})
        RoutePaiement.objects.create(sens='retrait', pays_code='CI', operateur=wave,
                                     agregateur=Agregateur.objects.get(code='pawapay'), priorite=1)
        routeur.invalider_cache()
        self.resto.pays = "Côte d'Ivoire"
        self.resto.save()
        client = User.objects.create_user(username='cl@v.ci', password='x', role='client')
        Commande.objects.create(client=client, restaurant=self.resto, statut='livree', montant_total=60000,
                                montant_restaurant=50000, paiement_confirme=True, adresse_livraison='-')
        RetraitFonds.objects.all().delete()
        with self.settings(PAWAPAY_API_TOKEN='jeton'):
            self.assertIn('wave', self.web.get('/admin-panel/resto/finances/').context['modes_versement'])
            self.enregistrer('wave')
            self.assertEqual(self.resto.versement_mode, 'wave')
            self.web.post('/admin-panel/resto/finances/', {'montant': 20000})
            retrait = RetraitFonds.objects.get()
            self.assertEqual((retrait.operateur, retrait.mode_paiement, retrait.libelle_mode),
                             ('wave', 'mobile_money', 'Wave'))
            with patch('core.paiements.versements.verser', return_value=(None, None)) as verser:
                executer_retrait(retrait)
        self.assertEqual(verser.call_args.kwargs['operateur'], 'wave')
        self.assertEqual(verser.call_args.kwargs['pays_code'], 'CI')

    def test_tresorerie_signale_un_solde_insuffisant(self):
        from core.paiements.adaptateurs.campay import Campay
        from core.paiements.adaptateurs.cinetpay import CinetPay
        from core.paiements.versements import tresorerie
        with patch.object(Campay, 'soldes', return_value=[{'pays': 'CM', 'montant': 15000, 'devise': 'XAF'}]), \
                patch.object(CinetPay, 'soldes', side_effect=RuntimeError('injoignable')):
            [cm] = tresorerie()
        self.assertEqual((cm['pays'], cm['a_verser'], cm['disponible'], cm['insuffisant']), ('CM', 20000, 15000, True))
        self.assertEqual({s['agregateur']: s['erreur'] for s in cm['soldes']}, {'Campay': '', 'CinetPay': 'injoignable'})
