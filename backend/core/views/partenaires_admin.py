# ═══════════════════════════════════════════════════════════
#  Revue KYB des partenaires API — admin-panel (session, pas DRF).
#
#  Un partenaire n'obtient un identifiant API qu'à l'approbation manuelle
#  d'un admin, après examen des pièces jointes (RCCM, NIU, pièce d'identité
#  du dirigeant…). Le secret n'est JAMAIS stocké en clair : il n'est visible
#  qu'une seule fois, juste après son émission (voir credential_emettre).
# ═══════════════════════════════════════════════════════════

import secrets

from django.contrib import messages
from django.db.models import Count, F, Q, Sum
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from core.models import AuditLog, DocumentKYB, Partenaire, PartenaireWebhookConfig
from core.periodes import debut_jour
from core.models_partenaire import APICredential, PLAN_CHOICES, PLANS
from core.partner_secret_unique import memoriser_secret, recuperer_secret
from core.partner_emails import (
    email_decision_partenaire, email_identifiant_api, email_mot_de_passe_portail,
    email_webhook_configure,
)
from .dashboard import admin_required


@admin_required
def partenaires_list(request):
    statut = request.GET.get('statut', '')
    plan = request.GET.get('plan', '')
    q = request.GET.get('q', '').strip()
    demandes = request.GET.get('demandes') == '1'

    debut_mois = timezone.now().date().replace(day=1)
    qs = Partenaire.objects.annotate(
        nb_cles_actives=Count('credentials', filter=Q(credentials__statut=APICredential.STATUT_ACTIVE), distinct=True),
        requetes_mois=Sum('credentials__requetes_mois_courant', filter=Q(credentials__mois_courant=debut_mois)),
    )
    if statut:
        qs = qs.filter(statut=statut)
    if plan in PLANS:
        qs = qs.filter(plan=plan)
    if q:
        qs = qs.filter(
            Q(nom_commercial__icontains=q) | Q(raison_sociale__icontains=q)
            | Q(contact_email__icontains=q) | Q(contact_nom__icontains=q)
        )
    if demandes:
        qs = qs.exclude(plan_souhaite='').exclude(plan_souhaite=F('plan'))

    compteurs = dict(Partenaire.objects.values_list('statut').annotate(n=Count('id')))
    filtres = [
        {'code': code, 'label': label, 'count': compteurs.get(code, 0)}
        for code, label in Partenaire.STATUT_CHOICES
    ]
    cles_actives = APICredential.objects.filter(statut=APICredential.STATUT_ACTIVE)
    par_plan = dict(Partenaire.objects.filter(statut=Partenaire.STATUT_APPROUVE).values_list('plan').annotate(n=Count('id')))
    total_approuves = sum(par_plan.values())
    repartition_plans = [
        {'code': code, 'label': label, 'count': par_plan.get(code, 0),
         'pourcentage': round(100 * par_plan.get(code, 0) / total_approuves) if total_approuves else 0}
        for code, label in PLAN_CHOICES
    ]
    kpis = {
        'total': sum(compteurs.values()),
        'a_examiner': compteurs.get(Partenaire.STATUT_EN_ATTENTE, 0) + compteurs.get(Partenaire.STATUT_EN_VERIFICATION, 0),
        'approuves': compteurs.get(Partenaire.STATUT_APPROUVE, 0),
        'cles_actives': cles_actives.count(),
        'requetes_mois': cles_actives.filter(mois_courant=debut_mois).aggregate(t=Sum('requetes_mois_courant'))['t'] or 0,
        'demandes_plan': Partenaire.objects.exclude(plan_souhaite='').exclude(plan_souhaite=F('plan'))
                                           .filter(statut=Partenaire.STATUT_APPROUVE).count(),
    }
    return render(request, 'admin_panel/partenaires/list.html', {
        'partenaires': qs,
        'statut_filtre': statut,
        'plan_filtre': plan,
        'q': q,
        'demandes_filtre': demandes,
        'filtres': filtres,
        'plans': PLAN_CHOICES,
        'kpis': kpis,
        'repartition_plans': repartition_plans,
        'active_page': 'partenaires',
    })


def _marquer_prochaine_etape(etapes):
    for etape in etapes:
        if not etape['fait'] and not etape.get('ko'):
            etape['prochaine'] = True
            break
    return etapes


@admin_required
def partenaire_detail(request, pk):
    partenaire = get_object_or_404(Partenaire, pk=pk)
    debut_mois = timezone.now().date().replace(day=1)
    # Intervalle plutôt que __date : cf. core/periodes.py (MySQL prod).
    commandes_mois = partenaire.commandes.filter(created_at__gte=debut_jour(debut_mois))
    stats_mois = commandes_mois.aggregate(total=Sum('montant_total'), commission=Sum('commission_partenaire'), n=Count('id'))
    credentials = list(partenaire.credentials.all())
    quota = partenaire.plan_config['quota_requetes_mois']
    requetes_mois = sum(c.requetes_mois_courant for c in credentials if c.mois_courant == debut_mois)
    cles = [{
        'obj': c,
        'usage': c.requetes_mois_courant if c.mois_courant == debut_mois else 0,
    } for c in credentials]
    for cle in cles:
        cle['pourcentage'] = min(100, round(100 * cle['usage'] / quota)) if quota else None
    documents = list(partenaire.documents.all())
    approuve = partenaire.statut == Partenaire.STATUT_APPROUVE
    etapes = [
        {'label': 'Candidature', 'fait': True, 'date': partenaire.created_at},
        {'label': 'Pièces KYB', 'fait': bool(documents) and all(d.statut == DocumentKYB.STATUT_VALIDE for d in documents),
         'detail': f"{sum(d.statut == DocumentKYB.STATUT_VALIDE for d in documents)}/{len(documents)} validée(s)" if documents else 'aucune'},
        {'label': 'Approbation', 'fait': approuve or partenaire.statut == Partenaire.STATUT_SUSPENDU,
         'date': partenaire.decide_le if partenaire.statut != Partenaire.STATUT_EN_ATTENTE else None,
         'ko': partenaire.statut in (Partenaire.STATUT_REJETE, Partenaire.STATUT_SUSPENDU)},
        {'label': 'Accès portail', 'fait': bool(partenaire.mot_de_passe_hash)},
        {'label': 'Clé émise', 'fait': bool(credentials)},
        {'label': 'Premier appel', 'fait': any(c.derniere_utilisation for c in credentials),
         'date': max((c.derniere_utilisation for c in credentials if c.derniere_utilisation), default=None)},
    ]
    return render(request, 'admin_panel/partenaires/detail.html', {
        'partenaire': partenaire,
        'plan_config': partenaire.plan_config,
        'plans': PLAN_CHOICES,
        'plans_config': PLANS,
        'commission_ce_mois': int(stats_mois['commission'] or 0),
        'ca_ce_mois': int(stats_mois['total'] or 0),
        'nb_commandes_mois': stats_mois['n'],
        'nb_commandes_total': partenaire.commandes.count(),
        'requetes_mois': requetes_mois,
        'quota': quota,
        'pourcentage_quota': min(100, round(100 * requetes_mois / quota)) if quota else None,
        'documents': documents,
        'credentials': credentials,
        'cles': cles,
        'etapes': _marquer_prochaine_etape(etapes),
        'etapes_faites': sum(e['fait'] for e in etapes),
        'webhook': getattr(partenaire, 'webhook', None),
        'deliveries': partenaire.webhook_deliveries.select_related('commande')[:15],
        'dernieres_commandes': partenaire.commandes.select_related('restaurant').order_by('-created_at')[:8],
        'secret_unique': recuperer_secret(request),
        'active_page': 'partenaires',
    })


@admin_required
def partenaire_plan_changer(request, pk):
    partenaire = get_object_or_404(Partenaire, pk=pk)
    if request.method != 'POST':
        return redirect('core:partenaire_detail', pk=pk)

    if request.POST.get('action') == 'refuser_demande':
        demande = partenaire.plan_souhaite
        partenaire.plan_souhaite = ''
        partenaire.plan_souhaite_le = None
        partenaire.save(update_fields=['plan_souhaite', 'plan_souhaite_le', 'updated_at'])
        AuditLog.objects.create(
            user=request.user, action='PARTENAIRE_DEMANDE_PLAN_REFUSEE',
            model_name='Partenaire', object_id=str(partenaire.pk),
            description={'plan_demande': demande},
            ip_address=request.META.get('REMOTE_ADDR'),
        )
        messages.success(request, "Demande de changement de plan écartée.")
        return redirect('core:partenaire_detail', pk=pk)

    nouveau_plan = request.POST.get('plan')
    if nouveau_plan not in PLANS:
        messages.error(request, "Plan inconnu.")
        return redirect('core:partenaire_detail', pk=pk)

    ancien_plan = partenaire.plan
    partenaire.plan = nouveau_plan
    partenaire.save(update_fields=['plan', 'updated_at'])

    # Une clé live déjà émise devient inutilisable dès la prochaine requête si
    # le nouveau plan n'autorise plus le live (revérifié dans partner_auth.py)
    # — pas besoin de la révoquer ici, mais on prévient l'admin.
    if not PLANS[nouveau_plan]['environnement_live']:
        nb_live = partenaire.credentials.filter(
            environnement=APICredential.ENV_LIVE, statut=APICredential.STATUT_ACTIVE,
        ).count()
        if nb_live:
            messages.warning(request, f"{nb_live} clé(s) live existante(s) cesseront de fonctionner (plan sans accès live).")

    AuditLog.objects.create(
        user=request.user, action='PARTENAIRE_PLAN_CHANGE',
        model_name='Partenaire', object_id=str(partenaire.pk),
        description={'ancien_plan': ancien_plan, 'nouveau_plan': nouveau_plan},
        ip_address=request.META.get('REMOTE_ADDR'),
    )
    messages.success(request, f"Plan changé : « {PLANS[nouveau_plan]['label']} ».")
    return redirect('core:partenaire_detail', pk=pk)


@admin_required
def partenaire_decider(request, pk):
    if request.method != 'POST':
        return redirect('core:partenaire_detail', pk=pk)

    partenaire = get_object_or_404(Partenaire, pk=pk)
    action = request.POST.get('action')
    motif = request.POST.get('motif', '').strip()

    if action == 'en_verification':
        partenaire.statut = Partenaire.STATUT_EN_VERIFICATION
        partenaire.verifie_le = timezone.now()
        partenaire.save(update_fields=['statut', 'verifie_le', 'updated_at'])
        messages.success(request, "Candidature passée en vérification.")
    elif action == 'approuver':
        plan_choisi = request.POST.get('plan') or partenaire.plan_souhaite
        if plan_choisi in PLANS and plan_choisi != partenaire.plan:
            partenaire.plan = plan_choisi
            partenaire.save(update_fields=['plan', 'updated_at'])
        partenaire.approuver(request.user)
        messages.success(
            request,
            f"« {partenaire.nom_commercial} » est approuvé sur le plan « {partenaire.plan_config['label']} » "
            "— émettez son identifiant API ci-dessous.",
        )
    elif action == 'rejeter':
        if not motif:
            messages.error(request, "Un motif de rejet est requis.")
            return redirect('core:partenaire_detail', pk=pk)
        partenaire.rejeter(request.user, motif)
        messages.success(request, f"« {partenaire.nom_commercial} » rejeté.")
    elif action == 'suspendre':
        if not motif:
            messages.error(request, "Un motif de suspension est requis.")
            return redirect('core:partenaire_detail', pk=pk)
        partenaire.suspendre(request.user, motif)
        # Toute clé active de ce partenaire est coupée dès la suspension —
        # PartnerAPIKeyAuthentication revérifie déjà partenaire.est_actif à
        # chaque requête, mais révoquer explicitement évite toute ambiguïté
        # si le statut est un jour restauré sans repasser par une revue.
        partenaire.credentials.filter(statut=APICredential.STATUT_ACTIVE).update(statut=APICredential.STATUT_REVOQUEE)
        messages.success(request, f"« {partenaire.nom_commercial} » suspendu, ses clés API révoquées.")
    else:
        messages.error(request, "Action inconnue.")
        return redirect('core:partenaire_detail', pk=pk)

    if not email_decision_partenaire(partenaire):
        messages.warning(request, "La notification par e-mail n'a pas pu être envoyée (SMTP) — prévenez le partenaire vous-même.")

    AuditLog.objects.create(
        user=request.user, action=f'PARTENAIRE_{action.upper()}',
        model_name='Partenaire', object_id=str(partenaire.pk),
        description={**({'motif': motif} if motif else {}), **({'plan': partenaire.plan} if action == 'approuver' else {})},
        ip_address=request.META.get('REMOTE_ADDR'),
    )
    return redirect('core:partenaire_detail', pk=pk)


@admin_required
def document_decider(request, pk):
    document = get_object_or_404(DocumentKYB, pk=pk)
    if request.method == 'POST':
        action = request.POST.get('action')
        if action in (DocumentKYB.STATUT_VALIDE, DocumentKYB.STATUT_REJETE):
            document.statut = action
            document.commentaire = request.POST.get('commentaire', '').strip()
            document.save(update_fields=['statut', 'commentaire'])
            messages.success(request, "Document mis à jour.")
    return redirect('core:partenaire_detail', pk=document.partenaire_id)


@admin_required
def document_telecharger(request, pk):
    """Seul point d'accès aux pièces KYB : jamais via /media/ (voir
    core/storage.py DocumentKYBStorage — stockage hors MEDIA_ROOT exprès)."""
    document = get_object_or_404(DocumentKYB, pk=pk)
    try:
        fichier = document.fichier.open('rb')
    except (FileNotFoundError, ValueError):
        raise Http404("Fichier introuvable.")
    return FileResponse(fichier, as_attachment=True, filename=document.fichier.name.rsplit('/', 1)[-1])


@admin_required
def credential_emettre(request, pk):
    partenaire = get_object_or_404(Partenaire, pk=pk)
    if request.method != 'POST':
        return redirect('core:partenaire_detail', pk=pk)
    if not partenaire.est_actif:
        messages.error(request, "Le partenaire doit être approuvé avant d'émettre une clé.")
        return redirect('core:partenaire_detail', pk=pk)

    environnement = request.POST.get('environnement', APICredential.ENV_SANDBOX)
    if environnement == APICredential.ENV_LIVE and not partenaire.plan_config['environnement_live']:
        messages.error(request, f"Le plan « {partenaire.plan_config['label']} » ne permet pas l'environnement live.")
        return redirect('core:partenaire_detail', pk=pk)

    credential, secret_clair = APICredential.emettre(partenaire, environnement=environnement)
    AuditLog.objects.create(
        user=request.user, action='PARTENAIRE_CREDENTIAL_EMIS',
        model_name='Partenaire', object_id=str(partenaire.pk),
        description={'api_key': credential.api_key, 'environnement': environnement},
        ip_address=request.META.get('REMOTE_ADDR'),
    )
    envoye = email_identifiant_api(partenaire, credential, secret_clair)
    memoriser_secret(
        request, f"Identifiant {credential.get_environnement_display()} émis",
        [('Clé API (X-Menu-Key)', credential.api_key), ('Secret de signature', secret_clair)],
        f"Copie envoyée par e-mail à {partenaire.contact_email}." if envoye
        else "L'e-mail n'a pas pu partir : transmettez ce secret au partenaire par un canal sûr.",
    )
    messages.success(request, "Identifiant émis — notez le secret maintenant, il ne sera plus jamais affiché.")
    return redirect('core:partenaire_detail', pk=pk)


@admin_required
def api_keys_list(request):
    """Vue transversale de TOUS les identifiants API, tous partenaires
    confondus — pour gérer « les utilisateurs des clés » sans naviguer
    partenaire par partenaire (suivi d'usage, révocation rapide)."""
    qs = APICredential.objects.select_related('partenaire').order_by('-created_at')

    statut = request.GET.get('statut', '')
    if statut:
        qs = qs.filter(statut=statut)
    environnement = request.GET.get('environnement', '')
    if environnement:
        qs = qs.filter(environnement=environnement)
    q = request.GET.get('q', '').strip()
    if q:
        qs = qs.filter(Q(api_key__icontains=q) | Q(partenaire__nom_commercial__icontains=q))
    debut_mois = timezone.now().date().replace(day=1)

    credentials = []
    for c in qs:
        quota = c.quota_mensuel()
        # Compteur d'un mois révolu = 0 ce mois-ci (il ne sera remis à zéro
        # en base qu'à la prochaine requête de cette clé).
        usage = c.requetes_mois_courant if c.mois_courant == debut_mois else 0
        credentials.append({
            'obj': c,
            'usage': usage,
            'quota': quota,
            'pourcentage': min(100, round(100 * usage / quota)) if quota else None,
        })

    return render(request, 'admin_panel/partenaires/cles.html', {
        'credentials': credentials,
        'statut_filtre': statut,
        'environnement_filtre': environnement,
        'q': q,
        'total_actives': sum(1 for r in credentials if r['obj'].statut == APICredential.STATUT_ACTIVE),
        'total_live': sum(1 for r in credentials if r['obj'].environnement == APICredential.ENV_LIVE and r['obj'].statut == APICredential.STATUT_ACTIVE),
        'total_sandbox': sum(1 for r in credentials if r['obj'].environnement == APICredential.ENV_SANDBOX and r['obj'].statut == APICredential.STATUT_ACTIVE),
        'proches_quota': sum(1 for r in credentials if r['pourcentage'] is not None and r['pourcentage'] >= 80 and r['obj'].statut == APICredential.STATUT_ACTIVE),
        'jamais_utilisees': sum(1 for r in credentials if not r['obj'].derniere_utilisation and r['obj'].statut == APICredential.STATUT_ACTIVE),
        'total_requetes': sum(r['usage'] for r in credentials),
        'active_page': 'partenaires',
    })


@admin_required
def mot_de_passe_generer(request, pk):
    """Génère (ou régénère) le mot de passe du portail self-service — affiché
    une seule fois, à relayer au partenaire hors-bande, exactement comme un
    secret API. Le partenaire le change ensuite lui-même depuis le portail."""
    partenaire = get_object_or_404(Partenaire, pk=pk)
    if request.method != 'POST':
        return redirect('core:partenaire_detail', pk=pk)
    if not partenaire.est_actif:
        messages.error(request, "Le partenaire doit être approuvé avant d'activer son accès portail.")
        return redirect('core:partenaire_detail', pk=pk)

    mot_de_passe = secrets.token_urlsafe(9)
    partenaire.definir_mot_de_passe(mot_de_passe)
    AuditLog.objects.create(
        user=request.user, action='PARTENAIRE_MDP_PORTAIL_GENERE',
        model_name='Partenaire', object_id=str(partenaire.pk), description={},
        ip_address=request.META.get('REMOTE_ADDR'),
    )
    envoye = email_mot_de_passe_portail(partenaire, mot_de_passe)
    memoriser_secret(
        request, "Accès au portail partenaire",
        [('Identifiant', partenaire.contact_email), ('Mot de passe', mot_de_passe)],
        f"Copie envoyée par e-mail à {partenaire.contact_email}." if envoye
        else "L'e-mail n'a pas pu partir : transmettez ce mot de passe au partenaire par un canal sûr.",
    )
    messages.success(request, "Accès portail activé — notez le mot de passe maintenant.")
    return redirect('core:partenaire_detail', pk=pk)


@admin_required
def credential_revoquer(request, pk):
    credential = get_object_or_404(APICredential, pk=pk)
    if request.method == 'POST':
        credential.revoquer()
        AuditLog.objects.create(
            user=request.user, action='PARTENAIRE_CREDENTIAL_REVOQUE',
            model_name='Partenaire', object_id=str(credential.partenaire_id),
            description={'api_key': credential.api_key},
            ip_address=request.META.get('REMOTE_ADDR'),
        )
        messages.success(request, f"Clé « {credential.api_key} » révoquée.")
    return redirect('core:partenaire_detail', pk=credential.partenaire_id)


@admin_required
def webhook_configurer(request, pk):
    partenaire = get_object_or_404(Partenaire, pk=pk)
    if request.method != 'POST':
        return redirect('core:partenaire_detail', pk=pk)

    if not partenaire.plan_config['webhooks']:
        messages.error(request, f"Le plan « {partenaire.plan_config['label']} » n'inclut pas les webhooks.")
        return redirect('core:partenaire_detail', pk=pk)

    url = request.POST.get('url', '').strip()
    if not url:
        messages.error(request, "URL de webhook requise.")
        return redirect('core:partenaire_detail', pk=pk)

    config, secret_clair = PartenaireWebhookConfig.configurer(partenaire, url)
    AuditLog.objects.create(
        user=request.user, action='PARTENAIRE_WEBHOOK_CONFIGURE',
        model_name='Partenaire', object_id=str(partenaire.pk),
        description={'url': url},
        ip_address=request.META.get('REMOTE_ADDR'),
    )
    envoye = email_webhook_configure(partenaire, url, secret_clair)
    memoriser_secret(
        request, "Webhook configuré",
        [('URL', url), ('Secret de signature webhook', secret_clair)],
        f"Copie envoyée par e-mail à {partenaire.contact_email}." if envoye
        else "L'e-mail n'a pas pu partir : transmettez ce secret au partenaire par un canal sûr.",
    )
    messages.success(request, "Webhook enregistré — notez le secret de signature maintenant.")
    return redirect('core:partenaire_detail', pk=pk)
