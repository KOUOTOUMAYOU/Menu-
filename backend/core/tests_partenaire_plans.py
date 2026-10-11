"""Plan tarifaire souhaité : choisi à la candidature (web + API), appliqué à
l'approbation par l'admin, et demandé ensuite depuis le portail."""
from django.core import mail
from django.test import TestCase
from django.urls import reverse

from core.models import Partenaire, User
from core.models_partenaire import APICredential, PLAN_BUSINESS, PLAN_CROISSANCE, PLAN_DECOUVERTE

CANDIDATURE = {
    'nom_commercial': 'WebCo', 'contact_nom': 'Marc', 'contact_email': 'marc@webco.cm',
    'description_cas_usage': 'Prise de commande in-app.',
}


class CandidaturePlanTestCase(TestCase):
    def test_formulaire_web_enregistre_le_plan_souhaite(self):
        resp = self.client.post(reverse('partenaire-candidature'), {**CANDIDATURE, 'plan_souhaite': PLAN_BUSINESS})
        self.assertEqual(resp.status_code, 200)
        p = Partenaire.objects.get(nom_commercial='WebCo')
        self.assertEqual(p.plan_souhaite, PLAN_BUSINESS)
        self.assertIsNotNone(p.plan_souhaite_le)
        # Rien n'est accordé avant la revue : le plan effectif reste Découverte.
        self.assertEqual(p.plan, PLAN_DECOUVERTE)
        self.assertIn('Business', mail.outbox[0].body)

    def test_formulaire_web_exige_un_plan(self):
        resp = self.client.post(reverse('partenaire-candidature'), CANDIDATURE)
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(Partenaire.objects.filter(nom_commercial='WebCo').exists())
        self.assertContains(resp, 'plan tarifaire')

    def test_formulaire_web_refuse_un_plan_inconnu(self):
        self.client.post(reverse('partenaire-candidature'), {**CANDIDATURE, 'plan_souhaite': 'platine'})
        self.assertFalse(Partenaire.objects.filter(nom_commercial='WebCo').exists())

    def test_formulaire_affiche_les_plans_et_preselectionne(self):
        resp = self.client.get(reverse('partenaire-candidature') + '?plan=business')
        self.assertContains(resp, 'value="business" checked')
        for label in ('Découverte', 'Croissance', 'Business', 'Scale'):
            self.assertContains(resp, label)

    def test_api_apply_accepte_le_plan_souhaite(self):
        resp = self.client.post(reverse('partners:apply'), {**CANDIDATURE, 'plan_souhaite': PLAN_CROISSANCE})
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.json()['plan_souhaite'], PLAN_CROISSANCE)
        self.assertEqual(Partenaire.objects.get(nom_commercial='WebCo').plan_souhaite, PLAN_CROISSANCE)

    def test_api_apply_refuse_un_plan_inconnu(self):
        resp = self.client.post(reverse('partners:apply'), {**CANDIDATURE, 'plan_souhaite': 'platine'})
        self.assertEqual(resp.status_code, 400)


class AdminPlanTestCase(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(username='admin', password='x', role='admin')
        self.client.force_login(self.admin)
        self.partenaire = Partenaire.objects.create(
            nom_commercial='Candidat', contact_nom='Awa', contact_email='awa@candidat.cm',
            description_cas_usage='x', plan_souhaite=PLAN_BUSINESS,
        )

    def _decider(self, **data):
        return self.client.post(reverse('core:partenaire_decider', args=[self.partenaire.id]), data)

    def test_approbation_applique_le_plan_souhaite_par_defaut(self):
        self._decider(action='approuver')
        self.partenaire.refresh_from_db()
        self.assertEqual(self.partenaire.plan, PLAN_BUSINESS)
        self.assertFalse(self.partenaire.demande_plan_en_attente)

    def test_approbation_avec_un_autre_plan_choisi_par_l_admin(self):
        self._decider(action='approuver', plan=PLAN_CROISSANCE)
        self.partenaire.refresh_from_db()
        self.assertEqual(self.partenaire.plan, PLAN_CROISSANCE)

    def test_detail_affiche_le_plan_demande(self):
        resp = self.client.get(reverse('core:partenaire_detail', args=[self.partenaire.id]))
        self.assertContains(resp, 'Plan demandé')

    def test_refus_d_une_demande_de_plan(self):
        self.partenaire.approuver(self.admin)
        self.client.post(reverse('core:partenaire_plan_changer', args=[self.partenaire.id]), {'action': 'refuser_demande'})
        self.partenaire.refresh_from_db()
        self.assertEqual(self.partenaire.plan_souhaite, '')
        self.assertEqual(self.partenaire.plan, PLAN_DECOUVERTE)

    def test_liste_filtre_recherche_et_demandes(self):
        Partenaire.objects.create(nom_commercial='Autre', contact_nom='B', contact_email='b@b.cm', description_cas_usage='x')
        resp = self.client.get(reverse('core:partenaires_list') + '?q=Candid')
        self.assertContains(resp, 'Candidat')
        self.assertNotContains(resp, 'b@b.cm')
        resp = self.client.get(reverse('core:partenaires_list') + '?demandes=1')
        self.assertContains(resp, 'Candidat')
        self.assertNotContains(resp, 'b@b.cm')

    def test_secret_affiche_une_seule_fois(self):
        self.partenaire.approuver(self.admin)
        resp = self.client.post(
            reverse('core:partenaire_credential_emettre', args=[self.partenaire.id]), {'environnement': 'sandbox'}, follow=True,
        )
        credential = APICredential.objects.get(partenaire=self.partenaire)
        secret = credential.obtenir_secret()
        self.assertContains(resp, secret)
        resp = self.client.get(reverse('core:partenaire_detail', args=[self.partenaire.id]))
        self.assertNotContains(resp, secret)


class PortailPlanTestCase(TestCase):
    def setUp(self):
        self.partenaire = Partenaire.objects.create(
            nom_commercial='SuperApp', contact_nom='Jean', contact_email='jean@superapp.cm',
            description_cas_usage='x', statut=Partenaire.STATUT_APPROUVE, plan=PLAN_DECOUVERTE,
        )
        self.partenaire.definir_mot_de_passe('motdepasse123')
        self.client.post(reverse('partner_portal:login'), {'email': 'jean@superapp.cm', 'password': 'motdepasse123'})

    def test_pages_du_portail_accessibles(self):
        for nom in ('dashboard', 'commandes', 'cles', 'webhook', 'plan', 'console', 'changer_mot_de_passe'):
            resp = self.client.get(reverse(f'partner_portal:{nom}'))
            self.assertEqual(resp.status_code, 200, nom)

    def test_demande_de_changement_de_plan(self):
        self.client.post(reverse('partner_portal:plan'), {'plan': PLAN_BUSINESS})
        self.partenaire.refresh_from_db()
        self.assertEqual(self.partenaire.plan_souhaite, PLAN_BUSINESS)
        # La demande n'accorde aucun droit tant qu'un admin ne l'a pas validée.
        self.assertEqual(self.partenaire.plan, PLAN_DECOUVERTE)

    def test_annulation_de_la_demande(self):
        self.client.post(reverse('partner_portal:plan'), {'plan': PLAN_BUSINESS})
        self.client.post(reverse('partner_portal:plan'), {'action': 'annuler'})
        self.partenaire.refresh_from_db()
        self.assertEqual(self.partenaire.plan_souhaite, '')

    def test_secret_de_cle_affiche_une_seule_fois(self):
        resp = self.client.post(reverse('partner_portal:cles'), {'action': 'emettre', 'environnement': 'sandbox'}, follow=True)
        secret = APICredential.objects.get(partenaire=self.partenaire).obtenir_secret()
        self.assertContains(resp, secret)
        resp = self.client.get(reverse('partner_portal:cles'))
        self.assertNotContains(resp, secret)


class PagesPubliquesTestCase(TestCase):
    def test_accueil_propose_un_bouton_cle_api(self):
        resp = self.client.get('/')
        self.assertContains(resp, reverse('partenaire-documentation'))
        self.assertContains(resp, 'Clé API')

    def test_documentation_couvre_tous_les_endpoints(self):
        resp = self.client.get(reverse('partenaire-documentation'))
        for chemin in ('/restaurants', '/restaurants/{id}', '/plats', '/plats/{id}', '/categories', '/commandes', '/commandes/{id}', '/apply'):
            self.assertContains(resp, chemin)
        self.assertContains(resp, '?plan=business')


class MarqueMenuTestCase(TestCase):
    """La marque affichée est « Menu » : plus aucun « EEUEZ » dans les e-mails
    envoyés aux partenaires ni dans leur gabarit HTML commun."""

    def test_emails_partenaires_sans_eeuez(self):
        from core import partner_emails
        p = Partenaire.objects.create(
            nom_commercial='X', contact_nom='Y', contact_email='y@x.cm', description_cas_usage='z',
            plan_souhaite=PLAN_BUSINESS,
        )
        cred, secret = APICredential.emettre(p)
        partner_emails.email_candidature_recue(p)
        for statut in (Partenaire.STATUT_EN_VERIFICATION, Partenaire.STATUT_APPROUVE,
                       Partenaire.STATUT_REJETE, Partenaire.STATUT_SUSPENDU):
            p.statut = statut
            partner_emails.email_decision_partenaire(p)
        partner_emails.email_identifiant_api(p, cred, secret)
        partner_emails.email_mot_de_passe_portail(p, 'mdp')
        partner_emails.email_webhook_configure(p, 'https://x.cm/hook', 's')
        self.assertGreaterEqual(len(mail.outbox), 8)
        for m in mail.outbox:
            contenu = m.subject + m.body + ''.join(str(a[0]) for a in getattr(m, 'alternatives', []))
            self.assertNotIn('EEUEZ', contenu.upper(), m.subject)
            self.assertIn('Menu', m.subject)

    def test_ticket_reservation_sans_eeuez(self):
        from core import reservation_pdf
        self.assertEqual(reservation_pdf.APP_NAME, 'Menu')
        self.assertNotIn('EEUEZ', open(reservation_pdf.__file__).read().split('def generer_ticket_pdf')[1])
