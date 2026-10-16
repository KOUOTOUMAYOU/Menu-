"""Formulaires de collecte : choix du formulaire à montrer, enregistrement
des réponses et statistiques pour l'analytique admin."""

from datetime import date
from decimal import Decimal, InvalidOperation
from statistics import median

from django.db import transaction
from django.db.models import Count, F, Q
from django.utils import timezone

from .models_collecte import (
    FormulaireCollecte, OptionCollecte, QuestionCollecte, ReponseCollecte, ReponseQuestion,
)


class ReponsesInvalides(Exception):
    """`erreurs` : {question_id: message}."""

    def __init__(self, erreurs):
        super().__init__('Réponses invalides')
        self.erreurs = erreurs


# ─── Choix du formulaire à afficher ──────────────────────────
def formulaires_ouverts(maintenant=None):
    """Formulaires actifs, dans leur période et sous leur plafond."""
    maintenant = maintenant or timezone.now()
    qs = (FormulaireCollecte.objects
          .filter(is_active=True)
          .filter(Q(date_debut__isnull=True) | Q(date_debut__lte=maintenant))
          .filter(Q(date_fin__isnull=True) | Q(date_fin__gte=maintenant))
          .annotate(_nb_completes=Count('reponses', filter=Q(reponses__statut=ReponseCollecte.STATUT_COMPLETE)))
          .filter(Q(plafond_reponses__isnull=True) | Q(_nb_completes__lt=F('plafond_reponses')))
          .filter(questions__isnull=False).distinct()
          .prefetch_related('cible_zones')
          .order_by('-priorite', 'created_at'))
    return qs


def formulaire_a_afficher(user, pays='', ville='', lat=None, lon=None):
    """Le formulaire le plus prioritaire que ce client doit voir maintenant (ou None)."""
    maintenant = timezone.now()
    deja = {
        r.formulaire_id: r
        for r in ReponseCollecte.objects.filter(user=user).select_related('formulaire')
    }
    for f in formulaires_ouverts(maintenant):
        r = deja.get(f.id)
        if r and r.bloque_affichage(maintenant):
            continue
        if f.correspond(pays, ville, lat, lon, zones=list(f.cible_zones.all())):
            return f
    return None


def _soumission(formulaire, user, pays, ville):
    soumission, _ = ReponseCollecte.objects.select_for_update().get_or_create(
        formulaire=formulaire, user=user,
        defaults={'statut': ReponseCollecte.STATUT_NON_INTERESSE},
    )
    soumission.pays_code = (pays or '')[:2].upper()
    soumission.ville = (ville or '')[:100]
    return soumission


@transaction.atomic
def marquer_non_interesse(formulaire, user, pays='', ville=''):
    """Fermeture du popup. Ne remplace jamais une réponse complète."""
    soumission = _soumission(formulaire, user, pays, ville)
    if soumission.statut == ReponseCollecte.STATUT_COMPLETE:
        return soumission
    soumission.statut = ReponseCollecte.STATUT_NON_INTERESSE
    soumission.nb_fermetures += 1
    soumission.save()
    return soumission


# ─── Validation des réponses ─────────────────────────────────
def _valider(question, brut):
    """Réponse brute (dict) → champs à enregistrer, ou None si vide.
    Lève ValueError(message) si la valeur est invalide."""
    brut = brut or {}
    t = question.type

    if question.a_options:
        ids = brut.get('options') or []
        if not isinstance(ids, list):
            ids = [ids]
        try:
            ids = {int(i) for i in ids}
        except (TypeError, ValueError):
            raise ValueError('Choix invalide.')
        if not ids:
            return None
        options = list(question.options.filter(pk__in=ids))
        if len(options) != len(ids):
            raise ValueError('Choix invalide.')
        if len(options) > 1 and not question.choix_multiples:
            raise ValueError('Un seul choix possible.')
        return {'options': options}

    if t in ('texte_court', 'texte_long'):
        texte = str(brut.get('texte') or '').strip()
        if not texte:
            return None
        limite = 300 if t == 'texte_court' else 3000
        return {'texte': texte[:limite]}

    if t == 'oui_non':
        v = str(brut.get('texte') or '').strip().lower()
        if not v:
            return None
        if v not in ('oui', 'non'):
            raise ValueError('Répondez par oui ou non.')
        return {'texte': v}

    if t in ('note', 'echelle', 'nombre'):
        v = brut.get('nombre')
        if v in (None, ''):
            return None
        try:
            n = Decimal(str(v).replace(',', '.'))
        except InvalidOperation:
            raise ValueError('Nombre invalide.')
        if not n.is_finite():
            raise ValueError('Nombre invalide.')
        if t == 'note' and not (1 <= n <= 5 and n == int(n)):
            raise ValueError('Note entre 1 et 5.')
        if t == 'echelle' and not (0 <= n <= 10 and n == int(n)):
            raise ValueError('Valeur entre 0 et 10.')
        if abs(n) >= Decimal('1e12'):
            raise ValueError('Nombre trop grand.')
        return {'nombre': n.quantize(Decimal('0.01'))}

    if t == 'date':
        v = str(brut.get('date') or '').strip()
        if not v:
            return None
        try:
            return {'date': date.fromisoformat(v[:10])}
        except ValueError:
            raise ValueError('Date invalide.')

    return None


@transaction.atomic
def enregistrer_reponses(formulaire, user, reponses, pays='', ville=''):
    """`reponses` : [{question: id, texte?, nombre?, date?, options?: [id]}]."""
    par_question = {}
    for r in reponses or []:
        if isinstance(r, dict):
            try:
                par_question[int(r.get('question'))] = r
            except (TypeError, ValueError):
                continue

    questions = list(formulaire.questions.prefetch_related('options'))
    erreurs, valeurs = {}, {}
    for q in questions:
        try:
            v = _valider(q, par_question.get(q.id))
        except ValueError as e:
            erreurs[q.id] = str(e)
            continue
        if v is None:
            if q.obligatoire:
                erreurs[q.id] = 'Réponse obligatoire.'
            continue
        valeurs[q.id] = v
    if erreurs:
        raise ReponsesInvalides(erreurs)

    soumission = _soumission(formulaire, user, pays, ville)
    soumission.statut = ReponseCollecte.STATUT_COMPLETE
    soumission.save()
    soumission.details.all().delete()
    for q in questions:
        v = valeurs.get(q.id)
        if not v:
            continue
        detail = ReponseQuestion.objects.create(
            soumission=soumission, question=q,
            texte=v.get('texte', ''), nombre=v.get('nombre'), date=v.get('date'),
        )
        if v.get('options'):
            detail.options.set(v['options'])
    return soumission


# ─── Statistiques (page analytique) ──────────────────────────
def filtrer_soumissions(formulaire, pays='', ville=''):
    qs = formulaire.reponses.all()
    if pays:
        qs = qs.filter(pays_code=pays.upper())
    if ville:
        qs = qs.filter(ville__iexact=ville)
    return qs


def statistiques(formulaire, pays='', ville=''):
    soumissions = filtrer_soumissions(formulaire, pays, ville)
    total = soumissions.count()
    completes = soumissions.filter(statut=ReponseCollecte.STATUT_COMPLETE)
    nb_completes = completes.count()
    resume = {
        'total': total,
        'completes': nb_completes,
        'non_interesses': total - nb_completes,
        'taux_completion': round(100 * nb_completes / total) if total else 0,
    }

    details = ReponseQuestion.objects.filter(soumission__in=completes)
    questions = []
    for q in formulaire.questions.prefetch_related('options'):
        dq = details.filter(question=q)
        nb = dq.count()
        bloc = {'question': q, 'nb_reponses': nb, 'sans_reponse': nb_completes - nb}

        if q.a_options:
            compte = dict(
                OptionCollecte.objects.filter(question=q, reponses__in=dq)
                .values_list('pk').annotate(n=Count('reponses'))
            )
            bloc['options'] = [
                {
                    'libelle': o.libelle, 'image': o.image.url if o.image else '',
                    'n': compte.get(o.pk, 0), 'pct': round(100 * compte.get(o.pk, 0) / nb) if nb else 0,
                }
                for o in q.options.all()
            ]
        elif q.type == 'oui_non':
            oui = dq.filter(texte='oui').count()
            bloc['options'] = [
                {'libelle': 'Oui', 'image': '', 'n': oui, 'pct': round(100 * oui / nb) if nb else 0},
                {'libelle': 'Non', 'image': '', 'n': nb - oui, 'pct': round(100 * (nb - oui) / nb) if nb else 0},
            ]
        elif q.type in ('note', 'echelle', 'nombre'):
            valeurs = [float(v) for v in dq.exclude(nombre__isnull=True).values_list('nombre', flat=True)]
            if valeurs:
                bloc['moyenne'] = round(sum(valeurs) / len(valeurs), 2)
                bloc['mediane'] = round(median(valeurs), 2)
                bloc['min'], bloc['max'] = min(valeurs), max(valeurs)
            if q.type in ('note', 'echelle'):
                bornes = range(1, 6) if q.type == 'note' else range(0, 11)
                bloc['distribution'] = [{'valeur': b, 'n': sum(1 for v in valeurs if v == b)} for b in bornes]
            else:
                bloc['distribution'] = _histogramme(valeurs)
        elif q.type == 'date':
            mois = {}
            for d in dq.exclude(date__isnull=True).values_list('date', flat=True):
                cle = d.strftime('%Y-%m')
                mois[cle] = mois.get(cle, 0) + 1
            bloc['distribution'] = [{'valeur': k, 'n': v} for k, v in sorted(mois.items())]
        else:  # textes libres : les plus récents
            bloc['textes'] = list(
                dq.exclude(texte='').order_by('-soumission__updated_at')
                .values('texte', 'soumission__ville', 'soumission__updated_at')[:200]
            )
        bloc['vue'] = 'options' if 'options' in bloc else 'distribution' if 'distribution' in bloc else 'textes'
        questions.append(bloc)

    # Répartition géographique (toutes soumissions, y compris « non intéressé »)
    villes = list(
        soumissions.exclude(ville='').values('ville')
        .annotate(n=Count('id'), c=Count('id', filter=Q(statut=ReponseCollecte.STATUT_COMPLETE)))
        .order_by('-n')[:12]
    )
    # Évolution quotidienne. Jour calculé en Python : `updated_at__date` passe
    # par CONVERT_TZ, qui renvoie NULL sur un MySQL sans tables de fuseaux
    # horaires (cas de la prod) → None.isoformat() → erreur 500.
    par_jour = {}
    for maj, statut in soumissions.values_list('updated_at', 'statut'):
        jour = timezone.localtime(maj).date()
        entree = par_jour.setdefault(jour.isoformat(), {'complete': 0, 'non_interesse': 0})
        entree[statut] += 1
    evolution = [{'jour': j, **v} for j, v in sorted(par_jour.items())]

    return {'resume': resume, 'questions': questions, 'villes': villes, 'evolution': evolution}


def _histogramme(valeurs, nb_classes=8):
    if not valeurs:
        return []
    lo, hi = min(valeurs), max(valeurs)
    if lo == hi:
        return [{'valeur': f'{lo:g}', 'n': len(valeurs)}]
    pas = (hi - lo) / nb_classes
    classes = [0] * nb_classes
    for v in valeurs:
        classes[min(int((v - lo) / pas), nb_classes - 1)] += 1
    return [
        {'valeur': f'{round(lo + i * pas, 2):g}–{round(lo + (i + 1) * pas, 2):g}', 'n': n}
        for i, n in enumerate(classes)
    ]


# ─── Tableau croisé dynamique (page analytique) ──────────────
SANS_REPONSE = '(sans réponse)'
LIMITE_TABLEAU = 20000  # soumissions envoyées au navigateur


def donnees_tableau_croise(formulaire, pays='', ville=''):
    """Une ligne par client (valeurs déjà converties en libellés) et la liste
    des dimensions croisables. Le croisement lui-même se fait dans le navigateur.

    Ligne : {'statut', 'ville', 'pays', 'mois', 'q<id>': [libellés], 'n<id>': nombre}.
    Une question à choix multiples donne plusieurs libellés : le client
    compte alors dans chaque réponse choisie.
    """
    from .pays import PAYS_NOMS

    soumissions = list(
        filtrer_soumissions(formulaire, pays, ville).order_by('-updated_at')[:LIMITE_TABLEAU]
    )
    questions = [q for q in formulaire.questions.prefetch_related('options')
                 if q.type not in ('texte_court', 'texte_long')]
    details = (ReponseQuestion.objects
               .filter(soumission__in=[s.pk for s in soumissions], question__in=questions)
               .prefetch_related('options'))
    par_soumission = {}
    for d in details:
        par_soumission.setdefault(d.soumission_id, {})[d.question_id] = d

    # Classes des questions « nombre » (mêmes bornes que l'histogramme)
    classes = {}
    for q in questions:
        if q.type == 'nombre':
            vals = [float(d.nombre) for v in par_soumission.values()
                    if (d := v.get(q.pk)) and d.nombre is not None]
            classes[q.pk] = _bornes_classes(vals)

    lignes = []
    for s in soumissions:
        ligne = {
            'statut': s.get_statut_display(),
            'ville': s.ville or '(inconnue)',
            'pays': PAYS_NOMS.get(s.pays_code, s.pays_code) or '(inconnu)',
            'mois': timezone.localtime(s.updated_at).strftime('%Y-%m'),
        }
        reponses = par_soumission.get(s.pk, {})
        for q in questions:
            d = reponses.get(q.pk)
            libelles = _libelles(q, d, classes.get(q.pk)) if d else []
            ligne[f'q{q.pk}'] = libelles or [SANS_REPONSE]
            if d is not None and d.nombre is not None:
                ligne[f'n{q.pk}'] = float(d.nombre)
        lignes.append(ligne)

    def modalites_vues(cle):
        vues = {}
        for ligne in lignes:
            for v in (ligne[cle] if isinstance(ligne[cle], list) else [ligne[cle]]):
                vues[v] = vues.get(v, 0) + 1
        return vues

    dimensions = []
    for q in questions:
        cle = f'q{q.pk}'
        if q.a_options:
            ordre = [o.libelle for o in q.options.all()]
        elif q.type == 'oui_non':
            ordre = ['Oui', 'Non']
        elif q.type == 'note':
            ordre = [str(n) for n in range(1, 6)]
        elif q.type == 'echelle':
            ordre = [str(n) for n in range(0, 11)]
        elif q.type == 'nombre':
            ordre = [lib for lib, _, _ in classes.get(q.pk, [])]
        else:  # date : mois triés
            ordre = sorted(v for v in modalites_vues(cle) if v != SANS_REPONSE)
        dimensions.append({
            'cle': cle, 'libelle': q.texte, 'groupe': 'Questions',
            'modalites': ordre + [SANS_REPONSE],
            'numerique': f'n{q.pk}' if q.type in ('note', 'echelle', 'nombre') else None,
        })
    for cle, libelle in [('ville', 'Ville'), ('pays', 'Pays'), ('statut', 'Statut'), ('mois', 'Mois')]:
        vues = modalites_vues(cle)
        ordre = sorted(vues) if cle == 'mois' else sorted(vues, key=lambda v: (-vues[v], v))
        dimensions.append({'cle': cle, 'libelle': libelle, 'groupe': 'Clients', 'modalites': ordre, 'numerique': None})

    return {'dimensions': dimensions, 'lignes': lignes, 'tronque': len(soumissions) >= LIMITE_TABLEAU}


def _bornes_classes(valeurs, nb_classes=6):
    """[(libellé, min, max)] — classes de largeur égale."""
    if not valeurs:
        return []
    lo, hi = min(valeurs), max(valeurs)
    if lo == hi:
        return [(f'{lo:g}', lo, hi)]
    pas = (hi - lo) / nb_classes
    return [
        (f'{round(lo + i * pas, 2):g} – {round(lo + (i + 1) * pas, 2):g}', lo + i * pas, lo + (i + 1) * pas)
        for i in range(nb_classes)
    ]


def _libelles(q, d, bornes=None):
    options = list(d.options.all())
    if options:
        return [o.libelle for o in options]
    if q.type == 'oui_non' and d.texte:
        return ['Oui' if d.texte == 'oui' else 'Non']
    if d.nombre is not None:
        if q.type == 'nombre':
            v = float(d.nombre)
            for i, (lib, lo, hi) in enumerate(bornes or []):
                if v <= hi or i == len(bornes) - 1:
                    return [lib]
            return [f'{v:g}']
        return [f'{float(d.nombre):g}']
    if d.date:
        return [d.date.strftime('%Y-%m')]
    return []
