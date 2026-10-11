"""Formulaires de collecte : ciblage, éligibilité, réponses, « non intéressé »,
admin (constructeur, analytique, export) et non-régression des bannières."""
import io
import json
import shutil
import tempfile
from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from .models import Banniere, User, ZoneCiblage
from .models_collecte import (
    FormulaireCollecte, OptionCollecte, QuestionCollecte, ReponseCollecte, ReponseQuestion,
)
from .tests import NO_THROTTLE

MEDIA_TEMP = tempfile.mkdtemp()
URL_A_AFFICHER = '/api/client/formulaires/a-afficher'


def image_png(nom='img.png'):
    tampon = io.BytesIO()
    Image.new('RGB', (8, 8), '#f26a1b').save(tampon, 'PNG')
    return SimpleUploadedFile(nom, tampon.getvalue(), content_type='image/png')


def creer_formulaire(**kw):
    kw.setdefault('titre', 'Habitudes')
    kw.setdefault('is_active', True)
    f = FormulaireCollecte.objects.create(**kw)
    q1 = QuestionCollecte.objects.create(formulaire=f, ordre=1, texte='Plat préféré ?', type='choix_unique')
    OptionCollecte.objects.create(question=q1, ordre=1, libelle='Ndolé')
    OptionCollecte.objects.create(question=q1, ordre=2, libelle='Eru')
    QuestionCollecte.objects.create(formulaire=f, ordre=2, texte='Une suggestion ?', type='texte_court', obligatoire=False)
    QuestionCollecte.objects.create(formulaire=f, ordre=3, texte='Note du service', type='note')
    return f


@override_settings(REST_FRAMEWORK=NO_THROTTLE, MEDIA_ROOT=MEDIA_TEMP)
class CollecteApiTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_TEMP, ignore_errors=True)

    def setUp(self):
        self.client_user = User.objects.create_user(
            username='c@col.cm', email='c@col.cm', password='pass1234', role='client',
            pays_code='CM', ville='Douala',
        )
        self.api = APIClient()
        self.api.force_authenticate(self.client_user)

    def a_afficher(self, **params):
        return self.api.get(URL_A_AFFICHER, params).json()['formulaire']

    # ── Accès ──
    def test_reserve_aux_clients(self):
        creer_formulaire()
        self.assertEqual(APIClient().get(URL_A_AFFICHER).status_code, 401)
        livreur = User.objects.create_user(username='l@col.cm', email='l@col.cm', password='x', role='livreur')
        api = APIClient()
        api.force_authenticate(livreur)
        self.assertEqual(api.get(URL_A_AFFICHER).status_code, 403)

    # ── Éligibilité ──
    def test_formulaire_actif_renvoye_avec_questions_et_options(self):
        f = creer_formulaire()
        data = self.a_afficher()
        self.assertEqual(data['id'], f.pk)
        self.assertEqual(len(data['questions']), 3)
        self.assertEqual([o['libelle'] for o in data['questions'][0]['options']], ['Ndolé', 'Eru'])

    def test_inactif_hors_periode_ou_sans_question_non_renvoye(self):
        creer_formulaire(is_active=False)
        creer_formulaire(date_debut=timezone.now() + timedelta(days=1))
        creer_formulaire(date_fin=timezone.now() - timedelta(days=1))
        FormulaireCollecte.objects.create(titre='Vide', is_active=True)
        self.assertIsNone(self.a_afficher())

    def test_plafond_atteint(self):
        f = creer_formulaire(plafond_reponses=1)
        autre = User.objects.create_user(username='o@col.cm', email='o@col.cm', password='x', role='client')
        ReponseCollecte.objects.create(formulaire=f, user=autre, statut='complete')
        self.assertIsNone(self.a_afficher())

    def test_ciblage_pays_ville_zone(self):
        f = creer_formulaire(cible_villes=['Yaoundé'])
        self.assertIsNone(self.a_afficher())                    # profil : Douala
        self.assertEqual(self.a_afficher(ville='yaounde')['id'], f.pk)  # accents / casse ignorés
        f.cible_villes, f.cible_pays = [], ['CI']
        f.save()
        self.assertIsNone(self.a_afficher())
        self.assertEqual(self.a_afficher(pays='ci')['id'], f.pk)
        f.cible_pays = []
        f.save()
        zone = ZoneCiblage.objects.create(nom='Akwa', latitude=4.05, longitude=9.7, rayon_km=2)
        f.cible_zones.add(zone)
        self.assertIsNone(self.a_afficher(lat=3.86, lon=11.5))  # Yaoundé : hors zone
        self.assertEqual(self.a_afficher(lat=4.051, lon=9.701)['id'], f.pk)

    def test_un_seul_formulaire_le_plus_prioritaire(self):
        creer_formulaire(titre='Bas', priorite=1)
        haut = creer_formulaire(titre='Haut', priorite=5)
        self.assertEqual(self.a_afficher()['id'], haut.pk)

    # ── Fermeture = non intéressé ──
    def test_fermer_enregistre_non_interesse_et_ne_revient_plus(self):
        f = creer_formulaire()
        self.assertEqual(self.api.post(f'/api/client/formulaires/{f.pk}/fermer', {}, format='json').status_code, 200)
        r = ReponseCollecte.objects.get(formulaire=f, user=self.client_user)
        self.assertEqual(r.statut, 'non_interesse')
        self.assertEqual(r.ville, 'Douala')
        self.assertIsNone(self.a_afficher())

    def test_reaffichage_apres_n_jours(self):
        f = creer_formulaire(reaffichage='apres_jours', reaffichage_jours=3)
        self.api.post(f'/api/client/formulaires/{f.pk}/fermer', {}, format='json')
        self.assertIsNone(self.a_afficher())
        ReponseCollecte.objects.filter(formulaire=f).update(updated_at=timezone.now() - timedelta(days=4))
        self.assertEqual(self.a_afficher()['id'], f.pk)
        # Il finit par répondre : la ligne « non intéressé » devient « complété »
        q1, _, q3 = f.questions.all()
        self.api.post(f'/api/client/formulaires/{f.pk}/repondre', {'reponses': [
            {'question': q1.pk, 'options': [q1.options.first().pk]}, {'question': q3.pk, 'nombre': 4},
        ]}, format='json')
        r = ReponseCollecte.objects.get(formulaire=f, user=self.client_user)
        self.assertEqual((r.statut, r.nb_fermetures), ('complete', 1))
        self.assertIsNone(self.a_afficher())

    def test_fermer_ne_remplace_pas_une_reponse_complete(self):
        f = creer_formulaire()
        ReponseCollecte.objects.create(formulaire=f, user=self.client_user, statut='complete')
        self.api.post(f'/api/client/formulaires/{f.pk}/fermer', {}, format='json')
        self.assertEqual(ReponseCollecte.objects.get(formulaire=f).statut, 'complete')

    # ── Réponses ──
    def test_repondre_valide(self):
        f = creer_formulaire()
        q1, q2, q3 = f.questions.all()
        eru = q1.options.get(libelle='Eru')
        res = self.api.post(f'/api/client/formulaires/{f.pk}/repondre', {'reponses': [
            {'question': q1.pk, 'options': [eru.pk]},
            {'question': q2.pk, 'texte': '  Plus de piment  '},
            {'question': q3.pk, 'nombre': 5},
        ], 'ville': 'Kribi'}, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        s = ReponseCollecte.objects.get(formulaire=f)
        self.assertEqual((s.statut, s.ville), ('complete', 'Kribi'))
        self.assertEqual(list(ReponseQuestion.objects.get(question=q1).options.all()), [eru])
        self.assertEqual(ReponseQuestion.objects.get(question=q2).texte, 'Plus de piment')
        self.assertEqual(ReponseQuestion.objects.get(question=q3).nombre, 5)

    def test_repondre_invalide(self):
        f = creer_formulaire()
        q1, _, q3 = f.questions.all()
        autre_option = creer_formulaire().questions.first().options.first()
        ids = list(q1.options.values_list('pk', flat=True))
        cas = [
            ([], {str(q1.pk), str(q3.pk)}),                                                   # obligatoires
            ([{'question': q1.pk, 'options': ids}, {'question': q3.pk, 'nombre': 4}], {str(q1.pk)}),  # 2 choix sur choix unique
            ([{'question': q1.pk, 'options': [autre_option.pk]}, {'question': q3.pk, 'nombre': 4}], {str(q1.pk)}),
            ([{'question': q1.pk, 'options': ids[:1]}, {'question': q3.pk, 'nombre': 6}], {str(q3.pk)}),  # note > 5
        ]
        for reponses, attendues in cas:
            res = self.api.post(f'/api/client/formulaires/{f.pk}/repondre', {'reponses': reponses}, format='json')
            self.assertEqual(res.status_code, 400)
            self.assertEqual(set(res.json()['erreurs']), attendues)
        self.assertFalse(ReponseCollecte.objects.exists())


@override_settings(REST_FRAMEWORK=NO_THROTTLE, MEDIA_ROOT=MEDIA_TEMP)
class CollecteAdminTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(username='a@col.cm', email='a@col.cm', password='x', role='admin')
        self.web = Client()
        self.web.force_login(self.admin)

    def structure(self):
        return [
            {'key': 'nq1', 'id': None, 'texte': 'Quel plat ?', 'type': 'grille_images', 'obligatoire': True,
             'multiple': True, 'icone_type': 'icone', 'icone': 'pizza',
             'options': [
                 {'key': 'no1', 'id': None, 'libelle': 'Ndolé', 'icone_type': 'image'},
                 {'key': 'no2', 'id': None, 'libelle': 'Eru', 'icone_type': 'image'},
             ]},
            {'key': 'nq2', 'id': None, 'texte': 'Votre budget', 'type': 'nombre', 'obligatoire': False,
             'icone_type': 'icone', 'icone': 'inconnue'},
        ]

    def poster(self, url, structure, **extra):
        donnees = {
            'titre': 'Enquête', 'is_active': 'on', 'structure': json.dumps(structure),
            'reaffichage': 'apres_jours', 'reaffichage_jours': '10', 'priorite': '3',
            'cible_villes': ['Douala'], 'cible_pays': ['CM', 'XX'],
        }
        donnees.update(extra)
        return self.web.post(url, donnees)

    def test_creation_complete_avec_images_et_icones(self):
        res = self.poster('/admin-panel/collecte/nouveau/', self.structure(),
                          img_no1=image_png(), img_no2=image_png())
        self.assertEqual(res.status_code, 302)
        f = FormulaireCollecte.objects.get()
        self.assertEqual((f.reaffichage, f.reaffichage_jours, f.priorite), ('apres_jours', 10, 3))
        self.assertEqual((f.cible_pays, f.cible_villes), (['CM'], ['Douala']))
        q1, q2 = f.questions.all()
        self.assertTrue(q1.choix_multiples)
        self.assertEqual((q1.icone_type, q1.icone), ('icone', 'pizza'))
        self.assertEqual(q2.icone_type, 'aucune')  # icône inconnue ignorée
        self.assertTrue(all(o.image and o.icone_type == 'image' for o in q1.options.all()))

    def test_grille_sans_image_refusee_sans_rien_creer(self):
        res = self.poster('/admin-panel/collecte/nouveau/', self.structure())
        self.assertEqual(res.status_code, 200)
        self.assertFalse(FormulaireCollecte.objects.exists())
        self.assertContains(res, 'doit avoir une image')

    def test_edition_supprime_reordonne_et_garde_les_ids(self):
        f = creer_formulaire()
        q1, q2, q3 = f.questions.all()
        structure = [
            {'key': f'q{q3.pk}', 'id': q3.pk, 'texte': 'Note', 'type': 'note', 'obligatoire': True},
            {'key': f'q{q1.pk}', 'id': q1.pk, 'texte': q1.texte, 'type': 'choix_unique', 'obligatoire': True,
             'options': [{'key': f'o{o.pk}', 'id': o.pk, 'libelle': o.libelle} for o in q1.options.all()]
             + [{'key': 'no9', 'id': None, 'libelle': 'Okok'}]},
        ]
        self.assertEqual(self.poster(f'/admin-panel/collecte/{f.pk}/', structure).status_code, 302)
        self.assertEqual(list(f.questions.values_list('pk', flat=True)), [q3.pk, q1.pk])
        self.assertFalse(QuestionCollecte.objects.filter(pk=q2.pk).exists())
        self.assertEqual(list(q1.options.values_list('libelle', flat=True)), ['Ndolé', 'Eru', 'Okok'])

    def test_pages_analytique_reponses_et_export(self):
        f = creer_formulaire()
        q1, q2, q3 = f.questions.all()
        for i, (statut, ville) in enumerate([('complete', 'Douala'), ('complete', 'Yaoundé'), ('non_interesse', 'Douala')]):
            u = User.objects.create_user(username=f'u{i}@col.cm', email=f'u{i}@col.cm', password='x', role='client')
            s = ReponseCollecte.objects.create(formulaire=f, user=u, statut=statut, ville=ville, pays_code='CM')
            if statut == 'complete':
                ReponseQuestion.objects.create(soumission=s, question=q1).options.set([q1.options.first()])
                ReponseQuestion.objects.create(soumission=s, question=q2, texte='=SOMME(A1)')
                ReponseQuestion.objects.create(soumission=s, question=q3, nombre=4 + i)

        res = self.web.get(f'/admin-panel/collecte/{f.pk}/analytique/')
        self.assertEqual(res.status_code, 200)
        stats = res.context['stats']
        self.assertEqual(stats['resume'], {'total': 3, 'completes': 2, 'non_interesses': 1, 'taux_completion': 67})
        bloc_q1, _, bloc_q3 = stats['questions']
        self.assertEqual([o['n'] for o in bloc_q1['options']], [2, 0])
        self.assertEqual(bloc_q3['moyenne'], 4.5)

        filtre = self.web.get(f'/admin-panel/collecte/{f.pk}/analytique/?ville=Douala').context['stats']['resume']
        self.assertEqual((filtre['total'], filtre['completes']), (2, 1))

        rep = self.web.get(f'/admin-panel/collecte/{f.pk}/reponses/')
        self.assertContains(rep, 'Non intéressé')

        csv = self.web.get(f'/admin-panel/collecte/{f.pk}/export.csv').content.decode('utf-8-sig')
        self.assertIn('Non intéressé', csv)
        self.assertIn("'=SOMME(A1)", csv)  # formule neutralisée

        self.assertEqual(self.web.get('/admin-panel/collecte/').status_code, 200)
        self.assertEqual(self.web.get(f'/admin-panel/collecte/{f.pk}/').status_code, 200)

    def test_analytique_et_reponses_avec_tous_les_types(self):
        f = FormulaireCollecte.objects.create(titre='Tous types', is_active=True)
        valeurs = {
            'texte_court': {'texte': 'Bien'}, 'texte_long': {'texte': 'Très bien'},
            'oui_non': {'texte': 'oui'}, 'note': {'nombre': 4}, 'echelle': {'nombre': 9},
            'nombre': {'nombre': 2500}, 'date': {'date': timezone.localdate()},
        }
        u = User.objects.create_user(username='t@col.cm', email='t@col.cm', password='x', role='client')
        s = ReponseCollecte.objects.create(formulaire=f, user=u, statut='complete', ville='Douala', pays_code='CM')
        for i, (type_q, _) in enumerate(QuestionCollecte.TYPE_CHOICES):
            q = QuestionCollecte.objects.create(formulaire=f, ordre=i, texte=type_q, type=type_q, multiple=True)
            if q.a_options:
                o = OptionCollecte.objects.create(question=q, libelle='A', image=image_png() if type_q == 'grille_images' else None)
                OptionCollecte.objects.create(question=q, libelle='B')
                ReponseQuestion.objects.create(soumission=s, question=q).options.set([o])
            else:
                ReponseQuestion.objects.create(soumission=s, question=q, **valeurs[type_q])
        res = self.web.get(f'/admin-panel/collecte/{f.pk}/analytique/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual({b['vue'] for b in res.context['stats']['questions']}, {'options', 'distribution', 'textes'})
        self.assertContains(res, 'Oui')
        self.assertEqual(self.web.get(f'/admin-panel/collecte/{f.pk}/reponses/').status_code, 200)
        self.assertEqual(self.web.get(f'/admin-panel/collecte/{f.pk}/export.csv').status_code, 200)

    def test_tableau_croise(self):
        from .collecte import donnees_tableau_croise
        f = FormulaireCollecte.objects.create(titre='Croisé', is_active=True)
        q_plats = QuestionCollecte.objects.create(formulaire=f, ordre=1, texte='Plats', type='choix_multiple')
        ndole = OptionCollecte.objects.create(question=q_plats, ordre=1, libelle='Ndolé')
        eru = OptionCollecte.objects.create(question=q_plats, ordre=2, libelle='Eru')
        q_note = QuestionCollecte.objects.create(formulaire=f, ordre=2, texte='Note', type='note')
        q_budget = QuestionCollecte.objects.create(formulaire=f, ordre=3, texte='Budget', type='nombre')
        QuestionCollecte.objects.create(formulaire=f, ordre=4, texte='Avis libre', type='texte_long')
        for i, (ville, choix, note, budget) in enumerate([
            ('Douala', [ndole, eru], 4, 1000), ('Yaoundé', [eru], 5, 4000), ('Douala', [], None, None),
        ]):
            u = User.objects.create_user(username=f'x{i}@col.cm', email=f'x{i}@col.cm', password='x', role='client')
            s = ReponseCollecte.objects.create(formulaire=f, user=u, ville=ville, pays_code='CM',
                                               statut='complete' if choix else 'non_interesse')
            if choix:
                ReponseQuestion.objects.create(soumission=s, question=q_plats).options.set(choix)
                ReponseQuestion.objects.create(soumission=s, question=q_note, nombre=note)
                ReponseQuestion.objects.create(soumission=s, question=q_budget, nombre=budget)

        d = donnees_tableau_croise(f)
        cles = [x['cle'] for x in d['dimensions']]
        self.assertEqual(cles, [f'q{q_plats.pk}', f'q{q_note.pk}', f'q{q_budget.pk}', 'ville', 'pays', 'statut', 'mois'])
        dim_note = d['dimensions'][1]
        self.assertEqual((dim_note['modalites'][:5], dim_note['numerique']), (['1', '2', '3', '4', '5'], f'n{q_note.pk}'))
        self.assertEqual(d['dimensions'][3]['modalites'], ['Douala', 'Yaoundé'])  # par fréquence
        par_ville = {l['ville'] + l['statut']: l for l in d['lignes']}
        douala = par_ville['DoualaComplété']
        self.assertEqual(douala[f'q{q_plats.pk}'], ['Ndolé', 'Eru'])
        self.assertEqual((douala[f'q{q_note.pk}'], douala[f'n{q_note.pk}']), (['4'], 4.0))
        self.assertIn(douala[f'q{q_budget.pk}'][0], d['dimensions'][2]['modalites'])
        self.assertEqual(par_ville['DoualaNon intéressé'][f'q{q_plats.pk}'], ['(sans réponse)'])
        self.assertContains(self.web.get(f'/admin-panel/collecte/{f.pk}/analytique/'), 'Tableau croisé dynamique')

    def test_pages_reservees_admin(self):
        f = creer_formulaire()
        client = User.objects.create_user(username='z@col.cm', email='z@col.cm', password='x', role='client')
        web = Client()
        web.force_login(client)
        for url in ['/admin-panel/collecte/', f'/admin-panel/collecte/{f.pk}/analytique/', f'/admin-panel/collecte/{f.pk}/export.csv']:
            self.assertEqual(web.get(url).status_code, 302)


@override_settings(REST_FRAMEWORK=NO_THROTTLE, MEDIA_ROOT=MEDIA_TEMP)
class BanniereCiblageRegressionTests(TestCase):
    """Le bloc ciblage des bannières a été factorisé (core/ciblage.py) : on
    vérifie que le formulaire bannière enregistre toujours le ciblage."""

    def test_formulaire_banniere_enregistre_le_ciblage(self):
        admin = User.objects.create_user(username='b@col.cm', email='b@col.cm', password='x', role='admin')
        web = Client()
        web.force_login(admin)
        zone = ZoneCiblage.objects.create(nom='Akwa', latitude=4.05, longitude=9.7, rayon_km=2)
        self.assertContains(web.get('/admin-panel/bannieres/nouvelle/'), 'Zones réutilisables')
        res = web.post('/admin-panel/bannieres/nouvelle/', {
            'nom_interne': 'Promo', 'titre': 'Promo', 'fond_type': 'couleur', 'image_droite': image_png(),
            'cible_pays': ['CM'], 'cible_villes': ['Douala', 'douala'], 'cible_zones': [zone.pk],
            'cercle_lat': '4,1', 'cercle_lon': '9.7', 'cercle_rayon_km': '3', 'is_active': 'on',
        })
        self.assertEqual(res.status_code, 302)
        b = Banniere.objects.get()
        self.assertEqual((b.cible_pays, b.cible_villes, b.cercle_lat), (['CM'], ['Douala'], 4.1))
        self.assertEqual(list(b.cible_zones.all()), [zone])
        self.assertTrue(b.correspond(lat=4.051, lon=9.701))
        self.assertFalse(b.correspond(pays='CI', lat=3.86, lon=11.5))
