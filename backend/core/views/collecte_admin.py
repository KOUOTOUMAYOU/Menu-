"""Admin — formulaires de collecte de données (création, diffusion, analytique)."""

import csv
import json
from datetime import datetime

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from core.categories_icones import CLES_ICONES, ICONES
from core.ciblage import appliquer_ciblage, contexte_ciblage, enregistrer_zones, resume_ciblage
from core.collecte import donnees_tableau_croise, filtrer_soumissions, statistiques
from core.models import AuditLog
from core.models_collecte import (
    FormulaireCollecte, OptionCollecte, QuestionCollecte, ReponseCollecte, ReponseQuestion,
)
from core.pays import PAYS_NOMS, drapeau
from .dashboard import admin_required

ETATS = {
    'inactif': ('Brouillon', 'badge-gray'),
    'programme': ('Programmé', 'badge-blue'),
    'en_cours': ('En cours', 'badge-green'),
    'termine': ('Terminé', 'badge-amber'),
    'plafond': ('Plafond atteint', 'badge-amber'),
}


def _journal(request, action, f):
    AuditLog.objects.create(
        user=request.user, action=action,
        model_name='FormulaireCollecte', object_id=str(f.pk),
        description={'titre': f.titre},
        ip_address=request.META.get('REMOTE_ADDR'),
    )


# ─── Liste ───────────────────────────────────────────────────
@admin_required
def formulaire_list(request):
    formulaires = list(
        FormulaireCollecte.objects.prefetch_related('cible_zones')
        .annotate(
            nb_questions=Count('questions', distinct=True),
            nb_completes=Count('reponses', filter=Q(reponses__statut=ReponseCollecte.STATUT_COMPLETE), distinct=True),
            nb_non_interesses=Count('reponses', filter=Q(reponses__statut=ReponseCollecte.STATUT_NON_INTERESSE), distinct=True),
        )
    )
    maintenant = timezone.now()
    for f in formulaires:
        f.resume_ciblage = resume_ciblage(f)
        f.etat_libelle, f.etat_badge = ETATS[f.etat(maintenant)]
        total = f.nb_completes + f.nb_non_interesses
        f.taux = round(100 * f.nb_completes / total) if total else None
    return render(request, 'admin_panel/collecte/list.html', {
        'formulaires': formulaires,
        'active_page': 'collecte',
    })


# ─── Création / édition ──────────────────────────────────────
class StructureInvalide(Exception):
    pass


def _structure_initiale(f):
    """Questions et options existantes → JSON pour l'éditeur."""
    if not f:
        return []
    structure = []
    for q in f.questions.prefetch_related('options'):
        structure.append({
            'key': f'q{q.pk}', 'id': q.pk, 'texte': q.texte, 'aide': q.aide, 'type': q.type,
            'obligatoire': q.obligatoire, 'multiple': q.multiple,
            'icone_type': q.icone_type, 'icone': q.icone, 'image_url': q.image.url if q.image else '',
            'nb_reponses': q.reponses.count(),
            'options': [
                {
                    'key': f'o{o.pk}', 'id': o.pk, 'libelle': o.libelle,
                    'icone_type': o.icone_type, 'icone': o.icone, 'image_url': o.image.url if o.image else '',
                }
                for o in q.options.all()
            ],
        })
    return structure


def _appliquer_visuel(obj, donnees, fichiers, cle):
    """Icône Lucide, image importée ou rien — pour une question ou une option."""
    icone_type = donnees.get('icone_type') if donnees.get('icone_type') in ('aucune', 'icone', 'image') else 'aucune'
    fichier = fichiers.get(f'img_{cle}')
    if fichier:
        obj.image = fichier
    elif donnees.get('retirer_image'):
        obj.image = None
    icone = str(donnees.get('icone') or '')
    obj.icone = icone if icone in CLES_ICONES else ''
    if icone_type == 'icone' and not obj.icone:
        icone_type = 'aucune'
    if icone_type == 'image' and not obj.image:
        icone_type = 'aucune'
    obj.icone_type = icone_type


def _enregistrer_structure(f, structure, fichiers):
    """Crée / met à jour / supprime questions et options d'après l'éditeur.
    Lève StructureInvalide (la transaction appelante annule tout)."""
    if not isinstance(structure, list) or not structure:
        raise StructureInvalide('Ajoutez au moins une question.')
    types = {t for t, _ in QuestionCollecte.TYPE_CHOICES}
    existantes = {q.pk: q for q in f.questions.all()}
    gardees = set()

    for i, dq in enumerate(structure, start=1):
        if not isinstance(dq, dict):
            raise StructureInvalide('Données de question invalides.')
        texte = str(dq.get('texte') or '').strip()[:300]
        if not texte:
            raise StructureInvalide(f'Question {i} : le texte est obligatoire.')
        type_q = dq.get('type') if dq.get('type') in types else 'choix_unique'
        q = existantes.get(dq.get('id')) or QuestionCollecte(formulaire=f)
        q.ordre, q.texte, q.type = i, texte, type_q
        q.aide = str(dq.get('aide') or '').strip()[:300]
        q.obligatoire = bool(dq.get('obligatoire'))
        q.multiple = bool(dq.get('multiple'))
        _appliquer_visuel(q, dq, fichiers, dq.get('key'))
        q.save()
        gardees.add(q.pk)

        if type_q not in QuestionCollecte.TYPES_A_OPTIONS:
            q.options.all().delete()
            continue
        options_existantes = {o.pk: o for o in q.options.all()}
        options_gardees = set()
        donnees_options = [o for o in (dq.get('options') or []) if isinstance(o, dict)]
        donnees_options = [o for o in donnees_options if str(o.get('libelle') or '').strip()]
        if len(donnees_options) < 2:
            raise StructureInvalide(f'Question {i} : proposez au moins 2 réponses.')
        for j, do in enumerate(donnees_options, start=1):
            o = options_existantes.get(do.get('id')) or OptionCollecte(question=q)
            o.ordre, o.libelle = j, str(do.get('libelle')).strip()[:200]
            _appliquer_visuel(o, do, fichiers, do.get('key'))
            if type_q == 'grille_images' and not o.image:
                raise StructureInvalide(f'Question {i} : chaque réponse de la grille doit avoir une image (« {o.libelle} »).')
            o.save()
            options_gardees.add(o.pk)
        q.options.exclude(pk__in=options_gardees).delete()

    f.questions.exclude(pk__in=gardees).delete()


def _date(valeur):
    if not valeur:
        return None
    try:
        d = datetime.fromisoformat(valeur)
    except ValueError:
        return None
    return timezone.make_aware(d) if timezone.is_naive(d) else d


@admin_required
def formulaire_form(request, pk=None):
    f = get_object_or_404(FormulaireCollecte, pk=pk) if pk else None
    structure = _structure_initiale(f)

    if request.method == 'POST':
        p = request.POST
        try:
            structure_postee = json.loads(p.get('structure') or '[]')
        except ValueError:
            structure_postee = []
        titre = p.get('titre', '').strip()[:150]
        debut, fin = _date(p.get('date_debut')), _date(p.get('date_fin'))
        erreur = None
        if not titre:
            erreur = 'Le titre du formulaire est obligatoire.'
        elif debut and fin and fin <= debut:
            erreur = 'La date de fin doit être après la date de début.'
        if not erreur:
            try:
                with transaction.atomic():
                    nouveau = f is None
                    f = f or FormulaireCollecte()
                    f.titre = titre
                    f.description = p.get('description', '').strip()[:1000]
                    if 'image_entete' in request.FILES:
                        f.image_entete = request.FILES['image_entete']
                    elif p.get('retirer_entete'):
                        f.image_entete = None
                    f.is_active = p.get('is_active') == 'on'
                    f.date_debut, f.date_fin = debut, fin
                    plafond = p.get('plafond_reponses', '').strip()
                    f.plafond_reponses = int(plafond) if plafond.isdigit() and int(plafond) > 0 else None
                    priorite = p.get('priorite', '0').strip()
                    f.priorite = min(int(priorite), 1000) if priorite.isdigit() else 0
                    f.reaffichage = 'apres_jours' if p.get('reaffichage') == 'apres_jours' else 'jamais'
                    jours = p.get('reaffichage_jours', '7').strip()
                    f.reaffichage_jours = max(1, min(int(jours), 365)) if jours.isdigit() else 7
                    appliquer_ciblage(f, p)
                    f.save()
                    enregistrer_zones(f, p)
                    _enregistrer_structure(f, structure_postee, request.FILES)
            except StructureInvalide as e:
                erreur = str(e)
                if nouveau:
                    f = None
                else:
                    f.refresh_from_db()
            else:
                _journal(request, 'CREATE_FORMULAIRE' if nouveau else 'EDIT_FORMULAIRE', f)
                messages.success(request, f'Formulaire « {f.titre} » enregistré.')
                return redirect('core:formulaire_list')
        messages.error(request, erreur + ' Les images nouvellement choisies doivent être sélectionnées à nouveau.')
        structure = structure_postee  # on garde la saisie en cours

    return render(request, 'admin_panel/collecte/form.html', {
        'formulaire': f,
        'structure_json': structure,
        'types_question': QuestionCollecte.TYPE_CHOICES,
        'icones': ICONES,
        'nb_reponses': f.reponses.count() if f else 0,
        **contexte_ciblage(f),
        'active_page': 'collecte',
    })


@admin_required
def formulaire_toggle(request, pk):
    if request.method != 'POST':
        return redirect('core:formulaire_list')
    f = get_object_or_404(FormulaireCollecte, pk=pk)
    if not f.is_active and not f.questions.exists():
        messages.error(request, 'Ajoutez au moins une question avant de diffuser ce formulaire.')
        return redirect('core:formulaire_list')
    f.is_active = not f.is_active
    f.save(update_fields=['is_active', 'updated_at'])
    messages.success(request, f'Formulaire {"diffusé" if f.is_active else "mis en pause"}.')
    return redirect('core:formulaire_list')


@admin_required
def formulaire_delete(request, pk):
    if request.method != 'POST':
        return redirect('core:formulaire_list')
    f = get_object_or_404(FormulaireCollecte, pk=pk)
    _journal(request, 'DELETE_FORMULAIRE', f)
    titre = f.titre
    f.delete()
    messages.success(request, f'Formulaire « {titre} » supprimé.')
    return redirect('core:formulaire_list')


# ─── Analytique ──────────────────────────────────────────────
def _filtres(request):
    return request.GET.get('pays', '').strip().upper()[:2], request.GET.get('ville', '').strip()[:100]


def _options_filtres(f):
    pays = sorted({c for c in f.reponses.exclude(pays_code='').values_list('pays_code', flat=True)})
    villes = sorted({v for v in f.reponses.exclude(ville='').values_list('ville', flat=True)}, key=str.lower)
    return [{'code': c, 'nom': f'{drapeau(c)} {PAYS_NOMS.get(c, c)}'} for c in pays], villes


@admin_required
def formulaire_analytique(request, pk):
    f = get_object_or_404(FormulaireCollecte, pk=pk)
    pays, ville = _filtres(request)
    stats = statistiques(f, pays, ville)

    # Données des graphes, sérialisées pour Chart.js
    graphes = []
    for bloc in stats['questions']:
        q = bloc['question']
        g = {'id': q.pk, 'type': q.type}
        if 'options' in bloc:
            g['labels'] = [o['libelle'] for o in bloc['options']]
            g['valeurs'] = [o['n'] for o in bloc['options']]
        elif 'distribution' in bloc:
            g['labels'] = [str(d['valeur']) for d in bloc['distribution']]
            g['valeurs'] = [d['n'] for d in bloc['distribution']]
        else:
            continue
        graphes.append(g)

    pays_dispo, villes_dispo = _options_filtres(f)
    return render(request, 'admin_panel/collecte/analytique.html', {
        'formulaire': f,
        'stats': stats,
        'graphes': graphes,
        'evolution': stats['evolution'],
        'tableau_croise': donnees_tableau_croise(f, pays, ville),
        'filtre_pays': pays, 'filtre_ville': ville,
        'pays_dispo': pays_dispo, 'villes_dispo': villes_dispo,
        'etat_libelle': ETATS[f.etat()][0], 'etat_badge': ETATS[f.etat()][1],
        'active_page': 'collecte',
    })


def _valeur_affichee(detail):
    options = list(detail.options.all())  # préchargées : pas de requête
    if options:
        return ', '.join(o.libelle for o in options)
    if detail.nombre is not None:
        return f'{float(detail.nombre):g}'
    if detail.date:
        return detail.date.strftime('%d/%m/%Y')
    return {'oui': 'Oui', 'non': 'Non'}.get(detail.texte, detail.texte)


@admin_required
def formulaire_reponses(request, pk):
    f = get_object_or_404(FormulaireCollecte, pk=pk)
    pays, ville = _filtres(request)
    statut = request.GET.get('statut', '')
    qs = filtrer_soumissions(f, pays, ville).select_related('user')
    if statut in (ReponseCollecte.STATUT_COMPLETE, ReponseCollecte.STATUT_NON_INTERESSE):
        qs = qs.filter(statut=statut)
    page = Paginator(qs, 25).get_page(request.GET.get('page'))
    questions = list(f.questions.all())
    details = (ReponseQuestion.objects.filter(soumission__in=list(page.object_list))
               .prefetch_related('options'))
    par_soumission = {}
    for d in details:
        par_soumission.setdefault(d.soumission_id, {})[d.question_id] = _valeur_affichee(d)
    for s in page.object_list:
        valeurs = par_soumission.get(s.pk, {})
        s.lignes = [(q.texte, valeurs.get(q.pk, '—')) for q in questions]

    pays_dispo, villes_dispo = _options_filtres(f)
    return render(request, 'admin_panel/collecte/reponses.html', {
        'formulaire': f,
        'page': page,
        'filtre_pays': pays, 'filtre_ville': ville, 'filtre_statut': statut,
        'pays_dispo': pays_dispo, 'villes_dispo': villes_dispo,
        'active_page': 'collecte',
    })


@admin_required
def formulaire_export_csv(request, pk):
    f = get_object_or_404(FormulaireCollecte, pk=pk)
    pays, ville = _filtres(request)
    questions = list(f.questions.all())
    soumissions = filtrer_soumissions(f, pays, ville).select_related('user').order_by('created_at')
    details = ReponseQuestion.objects.filter(soumission__formulaire=f).prefetch_related('options')
    valeurs = {}
    for d in details:
        valeurs.setdefault(d.soumission_id, {})[d.question_id] = _valeur_affichee(d)

    reponse = HttpResponse(content_type='text/csv; charset=utf-8')
    reponse['Content-Disposition'] = f'attachment; filename="formulaire-{f.pk}-reponses.csv"'
    reponse.write('﻿')  # BOM : accents corrects à l'ouverture dans Excel
    w = csv.writer(reponse, delimiter=';')
    w.writerow(['Date', 'Client', 'Email', 'Pays', 'Ville', 'Statut'] + [q.texte for q in questions])
    for s in soumissions:
        v = valeurs.get(s.pk, {})
        w.writerow([
            timezone.localtime(s.updated_at).strftime('%d/%m/%Y %H:%M'),
            s.user.get_full_name() or s.user.username, s.user.email,
            s.pays_code, s.ville, s.get_statut_display(),
        ] + [_securiser_csv(v.get(q.pk, '')) for q in questions])
    return reponse


def _securiser_csv(valeur):
    """Neutralise l'injection de formules dans Excel (texte libre des clients)."""
    valeur = str(valeur)
    return "'" + valeur if valeur[:1] in ('=', '+', '-', '@', '\t', '\r') else valeur
