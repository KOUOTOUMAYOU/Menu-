# ═══════════════════════════════════════════════════════════
#  Portail self-service partenaire — le partenaire gère lui-même ses clés,
#  son webhook et consulte ses commandes, sans passer par un admin Menu à
#  chaque fois (seule la candidature KYB initiale reste une revue manuelle).
# ═══════════════════════════════════════════════════════════

import json

from django.contrib import messages
from django.db.models import Count, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from core.models import AuditLog, Commande, Partenaire
from core.periodes import debut_jour
from core.models_partenaire import APICredential, PLANS, PartenaireWebhookConfig
from core.partner_emails import email_identifiant_api, email_webhook_configure
from core.partner_secret_unique import memoriser_secret, recuperer_secret
from core.partner_portal_auth import (
    connexion_limitee, enregistrer_tentative_connexion, partenaire_connecte,
    partenaire_required, SESSION_KEY,
)


def login_view(request):
    if partenaire_connecte(request):
        return redirect('partner_portal:dashboard')

    if request.method == 'POST':
        if connexion_limitee(request):
            messages.error(request, "Trop de tentatives — réessayez dans un moment.")
            return render(request, 'partenaire_portal/login.html')

        email = request.POST.get('email', '').strip().lower()
        mot_de_passe = request.POST.get('password', '')
        partenaire = Partenaire.objects.filter(contact_email__iexact=email).first()
        enregistrer_tentative_connexion(request)

        if not partenaire or not partenaire.verifier_mot_de_passe(mot_de_passe):
            messages.error(request, "Identifiants invalides.")
        elif not partenaire.est_actif:
            messages.error(request, "Ce compte partenaire n'est plus actif (suspendu, rejeté, ou en attente d'approbation).")
        else:
            request.session[SESSION_KEY] = partenaire.pk
            return redirect('partner_portal:dashboard')

    return render(request, 'partenaire_portal/login.html')


def logout_view(request):
    request.session.pop(SESSION_KEY, None)
    return redirect('partner_portal:login')


def _usage_credentials(partenaire):
    """Clés du partenaire + usage du MOIS COURANT (un compteur resté sur un
    mois révolu vaut 0 : il n'est remis à zéro en base qu'à la requête suivante)."""
    debut_mois = timezone.now().date().replace(day=1)
    quota = partenaire.plan_config['quota_requetes_mois']
    lignes = []
    for c in partenaire.credentials.all():
        usage = c.requetes_mois_courant if c.mois_courant == debut_mois else 0
        lignes.append({
            'obj': c, 'usage': usage,
            'pourcentage': min(100, round(100 * usage / quota)) if quota else None,
        })
    total = sum(l['usage'] for l in lignes)
    return lignes, total, quota, (min(100, round(100 * total / quota)) if quota else None)


@partenaire_required
def dashboard(request):
    partenaire = request.partenaire_courant
    debut_mois = timezone.now().date().replace(day=1)
    # Intervalle plutôt que __date : cf. core/periodes.py (MySQL prod).
    commandes_ce_mois = partenaire.commandes.filter(created_at__gte=debut_jour(debut_mois))
    stats = commandes_ce_mois.aggregate(commission=Sum('commission_partenaire'), total=Sum('montant_total'))
    credentials, total_requetes, quota, pourcentage = _usage_credentials(partenaire)

    return render(request, 'partenaire_portal/dashboard.html', {
        'active': 'dashboard',
        'partenaire': partenaire,
        'plan_config': partenaire.plan_config,
        'credentials': credentials,
        'nb_cles_actives': sum(1 for c in credentials if c['obj'].statut == APICredential.STATUT_ACTIVE),
        'total_requetes': total_requetes,
        'quota': quota,
        'pourcentage_quota': pourcentage,
        'webhook': getattr(partenaire, 'webhook', None),
        'nb_commandes_mois': commandes_ce_mois.count(),
        'ca_ce_mois': int(stats['total'] or 0),
        'commission_ce_mois': int(stats['commission'] or 0),
        'dernieres_commandes': partenaire.commandes.select_related('restaurant').order_by('-created_at')[:5],
    })


@partenaire_required
def commandes(request):
    partenaire = request.partenaire_courant
    base = partenaire.commandes.all()
    statut = request.GET.get('statut', '')
    q = request.GET.get('q', '').strip()
    qs = base.select_related('restaurant').order_by('-created_at')
    if statut:
        qs = qs.filter(statut=statut)
    if q:
        qs = qs.filter(reference_externe__icontains=q)

    compteurs = dict(base.values_list('statut').annotate(n=Count('id')))
    statuts = [
        {'code': code, 'label': label, 'count': compteurs.get(code, 0)}
        for code, label in Commande._meta.get_field('statut').choices if compteurs.get(code)
    ]
    return render(request, 'partenaire_portal/commandes.html', {
        'active': 'commandes', 'partenaire': partenaire, 'commandes': qs[:200],
        'statuts': statuts, 'statut_filtre': statut, 'q': q,
        'total': sum(compteurs.values()),
        'montant_total': int(base.aggregate(t=Sum('montant_total'))['t'] or 0),
    })


@partenaire_required
def cles(request):
    partenaire = request.partenaire_courant

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'emettre':
            environnement = request.POST.get('environnement', APICredential.ENV_SANDBOX)
            if environnement == APICredential.ENV_LIVE and not partenaire.plan_config['environnement_live']:
                messages.error(request, f"Le plan « {partenaire.plan_config['label']} » ne permet pas l'environnement live.")
            else:
                credential, secret_clair = APICredential.emettre(partenaire, environnement=environnement)
                AuditLog.objects.create(
                    action='PARTENAIRE_CREDENTIAL_EMIS_PORTAIL', model_name='Partenaire',
                    object_id=str(partenaire.pk),
                    description={'api_key': credential.api_key, 'environnement': environnement},
                    ip_address=request.META.get('REMOTE_ADDR'),
                )
                envoye = email_identifiant_api(partenaire, credential, secret_clair)
                memoriser_secret(
                    request, f"Nouvel identifiant {credential.get_environnement_display()}",
                    [('Clé API (X-Menu-Key)', credential.api_key), ('Secret de signature', secret_clair)],
                    "Une copie vous a été envoyée par e-mail." if envoye else "",
                )
                messages.success(request, "Identifiant émis — notez le secret maintenant, il ne sera plus jamais affiché.")
        elif action == 'revoquer':
            credential = get_object_or_404(APICredential, pk=request.POST.get('credential_id'), partenaire=partenaire)
            credential.revoquer()
            AuditLog.objects.create(
                action='PARTENAIRE_CREDENTIAL_REVOQUE_PORTAIL', model_name='Partenaire',
                object_id=str(partenaire.pk), description={'api_key': credential.api_key},
                ip_address=request.META.get('REMOTE_ADDR'),
            )
            messages.success(request, f"Clé « {credential.api_key} » révoquée.")
        return redirect('partner_portal:cles')

    credentials, total_requetes, quota, pourcentage = _usage_credentials(partenaire)
    return render(request, 'partenaire_portal/cles.html', {
        'active': 'cles', 'partenaire': partenaire, 'plan_config': partenaire.plan_config,
        'credentials': credentials, 'total_requetes': total_requetes, 'quota': quota,
        'pourcentage_quota': pourcentage, 'secret_unique': recuperer_secret(request),
    })


@partenaire_required
def webhook(request):
    partenaire = request.partenaire_courant

    if request.method == 'POST':
        if not partenaire.plan_config['webhooks']:
            messages.error(request, f"Le plan « {partenaire.plan_config['label']} » n'inclut pas les webhooks.")
            return redirect('partner_portal:webhook')

        url = request.POST.get('url', '').strip()
        if not url:
            messages.error(request, "URL requise.")
            return redirect('partner_portal:webhook')

        config, secret_clair = PartenaireWebhookConfig.configurer(partenaire, url)
        AuditLog.objects.create(
            action='PARTENAIRE_WEBHOOK_CONFIGURE_PORTAIL', model_name='Partenaire',
            object_id=str(partenaire.pk), description={'url': url},
            ip_address=request.META.get('REMOTE_ADDR'),
        )
        envoye = email_webhook_configure(partenaire, url, secret_clair)
        memoriser_secret(
            request, "Webhook enregistré",
            [('URL', url), ('Secret de signature webhook', secret_clair)],
            "Une copie vous a été envoyée par e-mail." if envoye else "",
        )
        messages.success(request, "Webhook enregistré — notez le secret de signature maintenant.")
        return redirect('partner_portal:webhook')

    return render(request, 'partenaire_portal/webhook.html', {
        'active': 'webhook', 'partenaire': partenaire, 'webhook': getattr(partenaire, 'webhook', None),
        'deliveries': partenaire.webhook_deliveries.all()[:20],
        'secret_unique': recuperer_secret(request),
    })


@partenaire_required
def plan(request):
    """Comparatif des plans + demande de changement. La demande n'applique
    RIEN : elle pose `plan_souhaite`, qu'un admin valide ou écarte depuis la
    fiche partenaire (le plan conditionne la facturation et les droits)."""
    partenaire = request.partenaire_courant

    if request.method == 'POST':
        demande = request.POST.get('plan', '')
        if request.POST.get('action') == 'annuler':
            partenaire.plan_souhaite = ''
            partenaire.plan_souhaite_le = None
            partenaire.save(update_fields=['plan_souhaite', 'plan_souhaite_le', 'updated_at'])
            messages.success(request, "Demande de changement de plan annulée.")
        elif demande not in PLANS:
            messages.error(request, "Plan inconnu.")
        elif demande == partenaire.plan:
            messages.info(request, f"Vous êtes déjà sur le plan « {PLANS[demande]['label']} ».")
        else:
            partenaire.plan_souhaite = demande
            partenaire.plan_souhaite_le = timezone.now()
            partenaire.save(update_fields=['plan_souhaite', 'plan_souhaite_le', 'updated_at'])
            AuditLog.objects.create(
                action='PARTENAIRE_DEMANDE_PLAN_PORTAIL', model_name='Partenaire',
                object_id=str(partenaire.pk),
                description={'plan_actuel': partenaire.plan, 'plan_demande': demande},
                ip_address=request.META.get('REMOTE_ADDR'),
            )
            messages.success(
                request,
                f"Demande de passage au plan « {PLANS[demande]['label']} » envoyée — "
                "notre équipe vous recontacte pour l'activer.",
            )
        return redirect('partner_portal:plan')

    return render(request, 'partenaire_portal/plan.html', {
        'active': 'plan', 'partenaire': partenaire, 'plans': PLANS, 'plan_config': partenaire.plan_config,
    })


@partenaire_required
def console(request):
    """Console de test : signe et envoie de vraies requêtes depuis le
    navigateur (Web Crypto). Le secret saisi n'est JAMAIS envoyé au serveur —
    seule la signature HMAC calculée localement part avec la requête."""
    from core.models import Plat

    partenaire = request.partenaire_courant
    # Exemples préremplis avec de VRAIS identifiants : un « /restaurants/1 »
    # codé en dur renverrait 404 dès que cet id n'existe pas en production.
    plat = (Plat.objects.filter(is_available=True, is_visible=True, restaurant__is_verified=True,
                                restaurant__is_open=True, restaurant__plats_a_emporter_actifs=True)
            .select_related('restaurant').prefetch_related('groupes_complements__options')
            .order_by('-id').first())
    exemple_commande = None
    if plat:
        # Une option disponible par groupe OBLIGATOIRE, sinon l'exemple serait
        # refusé (complement_invalide).
        complements = []
        for groupe in plat.groupes_complements.all():
            option = next((o for o in groupe.options.all() if o.disponible), None)
            if groupe.obligatoire and option:
                complements.append(option.id)
        ligne = {'plat_id': plat.id, 'quantite': 1}
        if complements:
            ligne['complements'] = complements
        exemple_commande = json.dumps({
            'restaurant': plat.restaurant_id, 'reference_externe': 'TEST-__TS__', 'items': [ligne],
            'emporter': True, 'mode_paiement': 'especes', 'notes': 'Commande de test',
        })
    return render(request, 'partenaire_portal/console.html', {
        'active': 'console', 'partenaire': partenaire, 'plan_config': partenaire.plan_config,
        'credentials': partenaire.credentials.filter(statut=APICredential.STATUT_ACTIVE),
        'exemple_plat': plat,
        'exemple_commande': exemple_commande,
        'derniere_commande': partenaire.commandes.order_by('-id').first(),
    })


@partenaire_required
def changer_mot_de_passe(request):
    partenaire = request.partenaire_courant

    if request.method == 'POST':
        actuel = request.POST.get('actuel', '')
        nouveau = request.POST.get('nouveau', '')
        confirmation = request.POST.get('confirmation', '')

        if not partenaire.verifier_mot_de_passe(actuel):
            messages.error(request, "Mot de passe actuel incorrect.")
        elif len(nouveau) < 8:
            messages.error(request, "Le nouveau mot de passe doit faire au moins 8 caractères.")
        elif nouveau != confirmation:
            messages.error(request, "La confirmation ne correspond pas.")
        else:
            partenaire.definir_mot_de_passe(nouveau)
            messages.success(request, "Mot de passe changé.")
        return redirect('partner_portal:changer_mot_de_passe')

    return render(request, 'partenaire_portal/mot_de_passe.html', {'active': 'mdp', 'partenaire': partenaire})
