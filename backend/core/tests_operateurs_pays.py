"""Opérateurs autorisés par pays (décision de l'admin) et logos fournis."""
from django.core.cache import cache
from django.test import Client, TestCase, override_settings

from .models import Agregateur, Operateur, OperateurPays, PaysPaiement, RoutePaiement, User
from .paiements import routeur

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'tests-op-pays'}}


@override_settings(CACHES=LOCMEM, PAWAPAY_API_TOKEN='jeton')
class OperateursParPaysTests(TestCase):
    def setUp(self):
        cache.clear()
        Agregateur.objects.filter(code='pawapay').update(actif=True)
        PaysPaiement.objects.filter(pays_code='CI').update(actif=True)
        self.pawapay = Agregateur.objects.get(code='pawapay')
        for code in ('orange_money', 'wave'):
            RoutePaiement.objects.create(pays_code='CI', operateur=Operateur.objects.get(code=code),
                                         agregateur=self.pawapay, priorite=1)
        routeur.invalider_cache()
        self.admin = User.objects.create_user(username='adm', password='x', role='admin')
        self.web = Client()
        self.web.force_login(self.admin)

    def codes_proposes(self):
        return [o['code'] for o in routeur.operateurs_disponibles('CI')]

    def test_pays_prepares_par_la_migration_restent_fermes(self):
        ci, sn = PaysPaiement.objects.get(pays_code='CI'), PaysPaiement.objects.get(pays_code='SN')
        self.assertFalse(sn.actif)
        self.assertEqual(ci.devise, 'XOF')
        self.assertEqual(set(OperateurPays.objects.filter(pays_code='SN').values_list('operateur__code', flat=True)),
                         {'orange_money', 'wave', 'free_money', 'expresso'})

    def test_operateur_decoche_n_est_plus_propose_ni_utilisable(self):
        self.assertEqual(self.codes_proposes(), ['orange_money', 'wave'])
        orange = Operateur.objects.get(code='orange_money')
        self.web.post('/admin-panel/paiements/referentiels/', {
            'quoi': 'operateurs_pays', 'pays_code': 'CI', 'autorise': [orange.pk]})
        self.assertEqual(self.codes_proposes(), ['orange_money'])
        self.assertEqual(routeur.candidats('CI', '', 'wave'), [])
        resultat, code = routeur.lancer(objet='commande', reference='EEUEZ-1-X', montant=1000, pays_code='CI',
                                        ville='', operateur='wave', telephone='0701020304')
        self.assertFalse(resultat.ok)
        self.assertIsNone(code)

    def test_nouvelle_route_ne_reautorise_pas_un_operateur_refuse(self):
        wave = Operateur.objects.get(code='wave')
        OperateurPays.objects.filter(pays_code='CI', operateur=wave).update(actif=False)
        RoutePaiement.objects.create(sens='retrait', pays_code='CI', operateur=wave, agregateur=self.pawapay)
        self.assertFalse(OperateurPays.objects.get(pays_code='CI', operateur=wave).actif)

    def test_route_dans_un_nouveau_pays_autorise_son_operateur(self):
        mtn = Operateur.objects.get(code='mtn_momo')
        RoutePaiement.objects.create(pays_code='BJ', operateur=mtn, agregateur=self.pawapay)
        self.assertTrue(OperateurPays.objects.get(pays_code='BJ', operateur=mtn).actif)

    def test_format_du_numero_propre_au_pays_envoye_a_l_app(self):
        from .models import RestaurantProfile
        patron = User.objects.create_user(username='r@ci', password='x', role='restaurant')
        resto = RestaurantProfile.objects.create(user=patron, nom='Abidjan', adresse='-', ville='Abidjan',
                                                 pays="Côte d'Ivoire")
        wave = Operateur.objects.get(code='wave')
        self.web.post('/admin-panel/paiements/referentiels/', {
            'quoi': 'operateurs_pays', 'pays_code': 'CI', 'autorise': [wave.pk], f'format_{wave.pk}': '07 00 00 00 00'})
        rep = Client().get('/api/client/paiement/moyens', {'restaurant': resto.pk}).json()
        self.assertEqual([(o['code'], o['format_numero']) for o in rep['operateurs']], [('wave', '07 00 00 00 00')])
        self.assertTrue(rep['operateurs'][0]['logo'].endswith('.png'))

    def test_operateur_qu_aucun_agregateur_ne_gere_ne_peut_pas_etre_autorise(self):
        mpesa = Operateur.objects.get(code='mpesa')  # aucun agrégateur intégré ne le traite en Côte d'Ivoire
        orange = Operateur.objects.get(code='orange_money')
        rep = self.web.post('/admin-panel/paiements/referentiels/', {
            'quoi': 'operateurs_pays', 'pays_code': 'CI', 'autorise': [mpesa.pk, orange.pk]}, follow=True)
        self.assertFalse(OperateurPays.objects.get(pays_code='CI', operateur=mpesa).actif)
        self.assertTrue(OperateurPays.objects.get(pays_code='CI', operateur=orange).actif)
        self.assertIn('aucun agrégateur ne les gère', rep.content.decode())

    def test_page_admin_indique_les_agregateurs_capables(self):
        from .views.paiements_admin import _operateurs_du_pays
        lignes = {l['op'].code: l for l in _operateurs_du_pays('CI')}
        self.assertEqual({a['nom'] for a in lignes['wave']['agregateurs']}, {'CinetPay', 'PawaPay'})
        self.assertTrue(next(a for a in lignes['wave']['agregateurs'] if a['nom'] == 'PawaPay')['pret'])
        self.assertFalse(lignes['mpesa']['gerable'])
        cm = {l['op'].code: l for l in _operateurs_du_pays('CM')}
        self.assertTrue(cm['mtn_momo']['autorise'] and cm['orange_money']['autorise'])  # Cameroun inchangé

    def test_page_admin(self):
        page = self.web.get('/admin-panel/paiements/referentiels/')
        self.assertEqual(page.status_code, 200)
        self.assertIn('Enregistrer les opérateurs', page.content.decode())


class LogosOperateursTests(TestCase):
    def test_logos_installes_par_la_migration(self):
        for code in ('mtn_momo', 'orange_money', 'wave', 'moov_money', 'free_money', 'expresso', 'tmoney', 'mpesa',
                     'airtel_money'):
            self.assertTrue(Operateur.objects.get(code=code).logo, code)

    def test_logo_de_l_admin_jamais_ecrase_sauf_remplacement(self):
        from .paiements.logos import installer_logos
        wave = Operateur.objects.get(code='wave')
        wave.logo.name = 'operateurs/mon-logo.png'
        wave.save()
        self.assertNotIn('wave', installer_logos(Operateur))
        wave.refresh_from_db()
        self.assertEqual(wave.logo.name, 'operateurs/mon-logo.png')
        self.assertIn('wave', installer_logos(Operateur, remplacer=True))
