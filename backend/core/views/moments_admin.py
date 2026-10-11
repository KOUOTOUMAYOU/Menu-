"""Admin — moments de repas et bannières horaires animées."""

from datetime import date, datetime, time, timedelta

from django.contrib import messages
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from core.categories_icones import CLES_ICONES, ICONES
from core.ciblage import appliquer_ciblage, contexte_ciblage, enregistrer_zones, resume_ciblage
from core.models import AuditLog
from core.models_bannieres import hex_color
from core.models_moments import BanniereMoment, MomentRepas, StatBanniereMoment
from .dashboard import admin_required

JOURS = ['Lun', 'Mar', 'Mer', 'Jeu', 'Ven', 'Sam', 'Dim']
COULEURS = [
    'texte_couleur', 'bouton_fond_couleur', 'bouton_texte_couleur', 'fond_couleur',
    'fond_degrade_debut', 'fond_degrade_fin', 'anim_couleur_1', 'anim_couleur_2',
]
# Préréglages proposés dans l'éditeur : un clic remplit animation + couleurs
PRESETS = [
    {'cle': 'matin', 'nom': 'Matin', 'animation': 'lever_soleil', 'anim_couleur_1': '#ffd166', 'anim_couleur_2': '#fff3c4',
     'fond_degrade_debut': '#ffb36b', 'fond_degrade_fin': '#e2603a', 'heure_debut': '06:00', 'heure_fin': '11:00'},
    {'cle': 'midi', 'nom': 'Midi', 'animation': 'soleil_zenith', 'anim_couleur_1': '#ffe066', 'anim_couleur_2': '#ffffff',
     'fond_degrade_debut': '#4fb3e8', 'fond_degrade_fin': '#1f78c1', 'heure_debut': '11:00', 'heure_fin': '15:00'},
    {'cle': 'aprem', 'nom': 'Après-midi', 'animation': 'apres_midi', 'anim_couleur_1': '#ffcf5c', 'anim_couleur_2': '#ffffff',
     'fond_degrade_debut': '#f7b267', 'fond_degrade_fin': '#d9773b', 'heure_debut': '15:00', 'heure_fin': '18:00'},
    {'cle': 'soir', 'nom': 'Coucher de soleil', 'animation': 'coucher_soleil', 'anim_couleur_1': '#ff8c42', 'anim_couleur_2': '#ffd6a5',
     'fond_degrade_debut': '#7b2d6b', 'fond_degrade_fin': '#e8603c', 'heure_debut': '18:00', 'heure_fin': '20:00'},
    {'cle': 'nuit', 'nom': 'Nuit étoilée', 'animation': 'nuit_etoilee', 'anim_couleur_1': '#f4f1de', 'anim_couleur_2': '#ffffff',
     'fond_degrade_debut': '#1b2a5c', 'fond_degrade_fin': '#0a0f24', 'heure_debut': '19:00', 'heure_fin': '23:30'},
]


def _journal(request, action, obj, modele):
    AuditLog.objects.create(
        user=request.user, action=action, model_name=modele, object_id=str(obj.pk),
        description={'nom': str(obj)}, ip_address=request.META.get('REMOTE_ADDR'),
    )


def _minutes(t):
    return t.hour * 60 + t.minute


def _segments(b):
    """Plage horaire en segments [début %, largeur %] sur une frise de 24 h."""
    d, f = _minutes(b.heure_debut), _minutes(b.heure_fin)
    if d < f:
        return [(d / 14.4, (f - d) / 14.4)]
    return [(d / 14.4, (1440 - d) / 14.4), (0, f / 14.4)] if f else [(d / 14.4, (1440 - d) / 14.4)]


def donnees_rendu(b):
    """Champs utiles au rendu JS (static/js/moment_anim.js → renderBanniereMoment)."""
    champs = [
        'badge', 'titre', 'sous_titre', 'icone', 'bouton_texte', 'fond_type', 'voile_opacite',
        'animation', 'anim_vitesse', 'anim_intensite', 'anim_position', *COULEURS,
    ]
    d = {c: getattr(b, c) for c in champs}
    d['fond_image_url'] = b.fond_image.url if b.fond_image else ''
    d['heure_debut'] = b.heure_debut.strftime('%H:%M') if b.heure_debut else ''
    d['heure_fin'] = b.heure_fin.strftime('%H:%M') if b.heure_fin else ''
    return d


# ─── Bannières ───────────────────────────────────────────────
@admin_required
def banniere_moment_list(request):
    depuis = timezone.localdate() - timedelta(days=6)
    bannieres = list(
        BanniereMoment.objects.prefetch_related('moments', 'cible_zones')
        .annotate(
            aff_7j=Sum('stats__affichages', filter=Q(stats__jour__gte=depuis)),
            clics_7j=Sum('stats__clics', filter=Q(stats__jour__gte=depuis)),
        )
    )
    maintenant = timezone.localtime().replace(tzinfo=None)
    for b in bannieres:
        b.resume_ciblage = resume_ciblage(b)
        b.segments = _segments(b)
        b.jours_libelle = ', '.join(JOURS[j] for j in sorted(b.jours)) if b.jours else 'Tous les jours'
        b.en_ce_moment = b.is_active and b.est_active_a(maintenant)
        b.aff_7j, b.clics_7j = b.aff_7j or 0, b.clics_7j or 0
        b.taux = round(100 * b.clics_7j / b.aff_7j, 1) if b.aff_7j else None
    return render(request, 'admin_panel/moments/list.html', {
        'bannieres': bannieres,
        'rendus': {b.pk: donnees_rendu(b) for b in bannieres},
        'heure_actuelle_pct': _minutes(maintenant.time()) / 14.4,
        'nb_moments': MomentRepas.objects.count(),
        'active_page': 'moments',
    })


def _heure(valeur):
    try:
        return time.fromisoformat(valeur)
    except (TypeError, ValueError):
        return None


def _jour(valeur):
    try:
        return date.fromisoformat(valeur) if valeur else None
    except ValueError:
        return None


def _appliquer(b, p, fichiers):
    """Champs du formulaire → bannière. Renvoie un message d'erreur ou None."""
    b.nom_interne = p.get('nom_interne', '').strip()[:100] or 'Bannière sans nom'
    b.badge = p.get('badge', '').strip()[:40]
    b.titre = p.get('titre', '').strip()[:80]
    b.sous_titre = p.get('sous_titre', '').strip()[:160]
    b.bouton_texte = p.get('bouton_texte', '').strip()[:30] or 'Voir les plats'
    icone = p.get('icone', '')
    b.icone = icone if icone in CLES_ICONES else ''
    for champ in COULEURS:
        v = p.get(champ, '')
        try:
            hex_color(v)
            setattr(b, champ, v)
        except Exception:
            pass  # couleur invalide : on garde la précédente
    b.fond_type = p.get('fond_type') if p.get('fond_type') in dict(BanniereMoment.FOND_CHOICES) else 'degrade'
    if 'fond_image' in fichiers:
        b.fond_image = fichiers['fond_image']
    try:
        b.voile_opacite = max(0, min(80, int(p.get('voile_opacite', 35))))
    except ValueError:
        pass
    b.animation = p.get('animation') if p.get('animation') in dict(BanniereMoment.ANIMATION_CHOICES) else 'aucune'
    b.anim_vitesse = p.get('anim_vitesse') if p.get('anim_vitesse') in dict(BanniereMoment.VITESSE_CHOICES) else 'normale'
    b.anim_position = p.get('anim_position') if p.get('anim_position') in dict(BanniereMoment.POSITION_CHOICES) else 'droite'
    try:
        b.anim_intensite = max(1, min(3, int(p.get('anim_intensite', 2))))
    except ValueError:
        pass
    b.jours = sorted({int(j) for j in p.getlist('jours') if j.isdigit() and 0 <= int(j) <= 6})
    if len(b.jours) == 7:
        b.jours = []
    b.date_debut, b.date_fin = _jour(p.get('date_debut')), _jour(p.get('date_fin'))
    b.is_active = p.get('is_active') == 'on'
    appliquer_ciblage(b, p)

    b.heure_debut, b.heure_fin = _heure(p.get('heure_debut')), _heure(p.get('heure_fin'))
    if not b.titre:
        return 'Le titre est obligatoire.'
    if not p.getlist('moments'):
        return 'Choisissez au moins un moment de repas (les plats affichés au clic).'
    if b.heure_debut is None or b.heure_fin is None:
        return 'Indiquez les heures de début et de fin.'
    if b.heure_debut == b.heure_fin:
        return "L'heure de fin doit être différente de l'heure de début."
    if b.fond_type == 'image' and not b.fond_image:
        return "Choisissez une image de fond, ou changez le type de fond."
    if b.date_debut and b.date_fin and b.date_fin < b.date_debut:
        return 'La date de fin doit être après la date de début.'
    return None


@admin_required
def banniere_moment_form(request, pk=None):
    b = get_object_or_404(BanniereMoment, pk=pk) if pk else None
    moments_coches = set(b.moments.values_list('pk', flat=True)) if b else set()

    if request.method == 'POST':
        cible = b or BanniereMoment(ordre=BanniereMoment.objects.count())
        erreur = _appliquer(cible, request.POST, request.FILES)
        if erreur:
            messages.error(request, erreur)
            b = cible if pk else None
            moments_coches = {int(m) for m in request.POST.getlist('moments') if m.isdigit()}
        else:
            cible.save()
            cible.moments.set(MomentRepas.objects.filter(pk__in=request.POST.getlist('moments')))
            enregistrer_zones(cible, request.POST)
            _journal(request, 'EDIT_BANNIERE_MOMENT' if pk else 'CREATE_BANNIERE_MOMENT', cible, 'BanniereMoment')
            messages.success(request, f'Bannière « {cible.nom_interne} » enregistrée.')
            return redirect('core:banniere_moment_list')

    return render(request, 'admin_panel/moments/form.html', {
        'banniere': b,
        'rendu_initial': donnees_rendu(b) if b else None,
        'moments': MomentRepas.objects.annotate(nb_plats=Count('plats')),
        'moments_coches': moments_coches,
        'animations': BanniereMoment.ANIMATION_CHOICES,
        'jours': list(enumerate(JOURS)),
        'icones': ICONES,
        'presets': PRESETS,
        **contexte_ciblage(b),
        'active_page': 'moments',
    })


@admin_required
def banniere_moment_toggle(request, pk):
    if request.method == 'POST':
        b = get_object_or_404(BanniereMoment, pk=pk)
        b.is_active = not b.is_active
        b.save(update_fields=['is_active', 'updated_at'])
        messages.success(request, f'Bannière {"activée" if b.is_active else "désactivée"}.')
    return redirect('core:banniere_moment_list')


@admin_required
def banniere_moment_move(request, pk, direction):
    if request.method == 'POST':
        b = get_object_or_404(BanniereMoment, pk=pk)
        qs = BanniereMoment.objects
        voisine = (qs.filter(ordre__lt=b.ordre).order_by('-ordre', '-id') if direction == 'up'
                   else qs.filter(ordre__gt=b.ordre).order_by('ordre', 'id')).first()
        if voisine:
            b.ordre, voisine.ordre = voisine.ordre, b.ordre
            b.save(update_fields=['ordre'])
            voisine.save(update_fields=['ordre'])
    return redirect('core:banniere_moment_list')


@admin_required
def banniere_moment_delete(request, pk):
    if request.method == 'POST':
        b = get_object_or_404(BanniereMoment, pk=pk)
        _journal(request, 'DELETE_BANNIERE_MOMENT', b, 'BanniereMoment')
        nom = b.nom_interne
        b.delete()
        messages.success(request, f'Bannière « {nom} » supprimée.')
    return redirect('core:banniere_moment_list')


@admin_required
def banniere_moment_stats(request, pk):
    b = get_object_or_404(BanniereMoment, pk=pk)
    try:
        nb_jours = max(7, min(90, int(request.GET.get('jours', 30))))
    except ValueError:
        nb_jours = 30
    fin = timezone.localdate()
    debut = fin - timedelta(days=nb_jours - 1)
    par_jour = {s.jour: s for s in b.stats.filter(jour__gte=debut)}
    serie = []
    for i in range(nb_jours):
        j = debut + timedelta(days=i)
        s = par_jour.get(j)
        serie.append({'jour': j.strftime('%d/%m'), 'affichages': s.affichages if s else 0, 'clics': s.clics if s else 0})
    total_aff = sum(x['affichages'] for x in serie)
    total_clics = sum(x['clics'] for x in serie)
    return render(request, 'admin_panel/moments/stats.html', {
        'banniere': b, 'serie': serie, 'nb_jours': nb_jours,
        'total_aff': total_aff, 'total_clics': total_clics,
        'taux': round(100 * total_clics / total_aff, 1) if total_aff else 0,
        'active_page': 'moments',
    })


# ─── Moments de repas ────────────────────────────────────────
@admin_required
def moment_list(request):
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'enregistrer':
            pk = request.POST.get('pk')
            m = get_object_or_404(MomentRepas, pk=pk) if pk else MomentRepas(ordre=MomentRepas.objects.count())
            nom = request.POST.get('nom', '').strip()[:60]
            if not nom:
                messages.error(request, 'Le nom du moment est obligatoire.')
            else:
                m.nom = nom
                icone = request.POST.get('icone', '')
                m.icone = icone if icone in CLES_ICONES else ''
                m.is_active = request.POST.get('is_active') == 'on' or not pk
                m.save()
                _journal(request, 'EDIT_MOMENT' if pk else 'CREATE_MOMENT', m, 'MomentRepas')
                messages.success(request, f'Moment « {m.nom} » enregistré.')
        elif action in ('monter', 'descendre', 'basculer', 'supprimer'):
            m = get_object_or_404(MomentRepas, pk=request.POST.get('pk'))
            if action == 'basculer':
                m.is_active = not m.is_active
                m.save(update_fields=['is_active'])
            elif action == 'supprimer':
                _journal(request, 'DELETE_MOMENT', m, 'MomentRepas')
                m.delete()
                messages.success(request, 'Moment supprimé.')
            else:
                qs = MomentRepas.objects
                voisin = (qs.filter(ordre__lt=m.ordre).order_by('-ordre', '-id') if action == 'monter'
                          else qs.filter(ordre__gt=m.ordre).order_by('ordre', 'id')).first()
                if voisin:
                    m.ordre, voisin.ordre = voisin.ordre, m.ordre
                    m.save(update_fields=['ordre'])
                    voisin.save(update_fields=['ordre'])
        return redirect('core:moment_list')

    return render(request, 'admin_panel/moments/moments.html', {
        'moments': MomentRepas.objects.annotate(
            nb_plats=Count('plats', distinct=True), nb_bannieres=Count('bannieres', distinct=True),
        ),
        'icones': ICONES,
        'active_page': 'moments',
    })
