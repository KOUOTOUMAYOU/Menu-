# ═══════════════════════════════════════════════════════════
#  Workspace Restaurant (web) — dashboard, commandes, plats,
#  messages, livreurs, communauté, finances, profil.
# ═══════════════════════════════════════════════════════════

import json
import secrets
from datetime import timedelta
from functools import wraps
from core.temps_reel import messages_lus

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Sum, Count, Q, Prefetch, Exists, OuterRef
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone

from core.models import (
    User, RestaurantProfile, Plat, PlatImage, Categorie, Commande, Livraison,
    Conversation, Message, Favori, Abonnement, RetraitFonds, AuditLog, Transaction,
    RestaurantMedia, Reservation,
    Publication, PublicationMedia, PublicationCommentaire, PublicationLike,
    GroupeComplement, OptionComplement, ElementInclus, MomentRepas,
)
from core import creneaux, fidelite
from core.periodes import bornes_jour, bornes_mois, mois_precedent
from core.delivery import parser_bareme_livraison, remplacer_bareme_livraison
from core.publications_utils import (
    MAX_MEDIAS_PAR_PUBLICATION, MAX_TAILLE_IMAGE_MO, MAX_TAILLE_VIDEO_MO, creer_medias, valider_medias,
)


def _notifier_pool_nouvelle_mission(commande):
    """Push aux livreurs indépendants actifs quand une commande entre au pool."""
    try:
        from core.push import envoyer_push, livreurs_independants_actifs
        envoyer_push(
            livreurs_independants_actifs(), 'Nouvelle mission disponible',
            f'Une course à {int(commande.frais_livraison or 0)} F de frais vient de se libérer.',
            data={'type': 'mission', 'commande_id': commande.pk},
        )
    except Exception:
        pass


def resto_required(view):
    """Réservé aux comptes restaurant possédant un profil."""
    @wraps(view)
    @login_required(login_url='core:login')
    def wrapper(request, *args, **kwargs):
        if request.user.role != 'restaurant' or not hasattr(request.user, 'restaurant_profile'):
            messages.error(request, 'Accès réservé aux restaurants.')
            return redirect('core:login')
        request.resto = request.user.restaurant_profile
        return view(request, *args, **kwargs)
    return wrapper


def _payees_via_plateforme(commandes):
    """Exclut les commandes réglées en espèces (paiement à la livraison,
    commandes partenaires) : leur argent n'a jamais transité par la
    plateforme, le restaurant l'a déjà reçu — il ne peut pas le retirer."""
    especes = Transaction.objects.filter(commande=OuterRef('pk'), type='paiement_client', mode_paiement='especes')
    return commandes.filter(~Exists(especes))


def _solde_disponible(resto):
    """Gains cumulés (commandes payées en ligne, livrées ou récupérées sur
    place) − retraits non refusés − part des remboursements clients imputée
    au restaurant (litiges)."""
    from core.paiements.remboursements import part_restaurant_imputee
    gains = _payees_via_plateforme(resto.commandes.filter(
        statut__in=Commande.STATUTS_FINALISES,
    )).aggregate(t=Sum('montant_restaurant'))['t'] or 0
    retire = resto.retraits.exclude(statut='refuse').aggregate(t=Sum('montant'))['t'] or 0
    return float(gains) - float(retire) - part_restaurant_imputee(resto)


# ─── DASHBOARD ───────────────────────────────────────────────
@resto_required
def dashboard(request):
    resto = request.resto
    today = timezone.localdate()

    # Commandes payées uniquement (les paiements mobile money abandonnés n'existent pas).
    # Intervalles plutôt que __date / __month : cf. core/periodes.py (MySQL prod).
    commandes = resto.commandes.filter(paiement_confirme=True)
    debut, fin = bornes_jour(today)
    cmd_jour = commandes.filter(created_at__gte=debut, created_at__lt=fin).count()
    debut, fin = bornes_mois(today.year, today.month)
    cmd_mois = commandes.filter(created_at__gte=debut, created_at__lt=fin).count()
    en_attente = commandes.filter(statut='en_attente').count()
    revenus = commandes.filter(statut__in=Commande.STATUTS_FINALISES).aggregate(t=Sum('montant_restaurant'))['t'] or 0
    nb_plats = resto.plats.filter(is_visible=True).count()
    nb_abonnes = resto.abonnes.count()
    nb_likes = Favori.objects.filter(plat__restaurant=resto).count()
    non_lus = Message.objects.filter(
        conversation__restaurant=resto, sender='client', is_read=False,
    ).count()

    # Commandes des 7 derniers jours (graphique barres)
    jours, valeurs = [], []
    for i in range(6, -1, -1):
        d = today - timedelta(days=i)
        jours.append(d.strftime('%a %d'))
        debut, fin = bornes_jour(d)
        valeurs.append(commandes.filter(created_at__gte=debut, created_at__lt=fin).count())

    # Répartition des statuts (doughnut)
    statuts = list(commandes.values('statut').annotate(c=Count('id')))

    # Top plats par volume commandé
    top_plats = (
        Plat.objects.filter(restaurant=resto)
        .annotate(vol=Sum('lignecommande__quantite'), likes=Count('favoris', distinct=True))
        .order_by('-vol')[:5]
    )

    recentes = commandes.select_related('client').order_by('-created_at')[:8]

    return render(request, 'resto/dashboard.html', {
        'resto': resto,
        'cmd_jour': cmd_jour, 'cmd_mois': cmd_mois, 'en_attente': en_attente,
        'revenus': int(revenus), 'nb_plats': nb_plats,
        'nb_abonnes': nb_abonnes, 'nb_likes': nb_likes, 'non_lus': non_lus,
        'note': resto.note_moyenne,
        'chart_jours': json.dumps(jours), 'chart_valeurs': json.dumps(valeurs),
        'chart_statuts': json.dumps(statuts),
        'top_plats': top_plats,
        'recentes': recentes,
        'active_page': 'dashboard',
    })


# ─── COMMANDES ───────────────────────────────────────────────
@resto_required
def commandes(request):
    resto = request.resto
    statut = request.GET.get('statut', '')
    base = resto.commandes.filter(paiement_confirme=True)
    qs = base.select_related('client', 'livraison', 'livraison__livreur').prefetch_related('lignes__plat', 'lignes__choix')
    if statut:
        qs = qs.filter(statut=statut)
    livreurs = User.objects.filter(role='livreur', restaurant_attache=resto, is_active=True)
    counts = {row['statut']: row['c'] for row in base.values('statut').annotate(c=Count('id'))}
    statut_tabs = [
        (code, label, counts.get(code, 0)) for code, label in Commande.STATUT_CHOICES
    ]
    # Indicateurs du jour (en-tête de la page)
    debut_jour = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    du_jour = base.filter(created_at__gte=debut_jour).exclude(statut__in=('refusee', 'annulee'))
    kpis = {
        'a_traiter': counts.get('en_attente', 0),
        'en_cuisine': counts.get('acceptee', 0) + counts.get('en_preparation', 0),
        'pretes': counts.get('prete', 0),
        'commandes_jour': du_jour.count(),
        'revenus_jour': du_jour.aggregate(t=Sum('montant_restaurant'))['t'] or 0,
    }
    liste = list(qs.select_related('restaurant').order_by('-created_at')[:60])
    for c in liste:
        c.programmee = creneaux.libelle_programme(c)
    return render(request, 'resto/commandes.html', {
        'resto': resto,
        'kpis': kpis,
        'commandes': liste,
        'statut': statut,
        'livreurs': livreurs,
        'statut_tabs': statut_tabs,
        'total_count': base.count(),
        'active_page': 'commandes',
    })


@resto_required
def commande_action(request, pk):
    resto = request.resto
    commande = get_object_or_404(Commande, pk=pk, restaurant=resto)
    action = request.POST.get('action')

    # Une commande dont le paiement mobile money n'a pas abouti n'existe pas
    # vraiment : aucune étape ne peut la faire avancer.
    if not commande.paiement_confirme:
        messages.error(request, 'Cette commande n\'est pas payée.')
        return redirect('core:resto_commandes')

    # Les actions de livraison (livreur maison / pool libre) n'ont pas de sens
    # pour une commande à retirer sur place.
    if commande.emporter and action in ('assigner', 'liberer', 'reprendre_libre'):
        messages.error(request, 'Cette commande est à emporter — aucune livraison à organiser.')
        return redirect('core:resto_commandes')

    if action == 'valider_retrait' and commande.emporter \
            and commande.statut in ('acceptee', 'en_preparation', 'prete'):
        code_saisi = (request.POST.get('code') or '').strip().upper()
        if not commande.code_retrait or code_saisi != commande.code_retrait:
            messages.error(request, 'Code de retrait invalide — demandez au client le code affiché dans son application.')
            return redirect('core:resto_commandes')
        commande.statut = 'recuperee'
        messages.success(
            request,
            f'Commande #{commande.pk} récupérée — les fonds sont débloqués sur votre solde.',
        )
    elif action == 'accepter' and commande.statut == 'en_attente':
        commande.statut = 'acceptee'
        messages.success(request, f'Commande #{commande.pk} acceptée.')
    elif action == 'refuser' and commande.statut == 'en_attente':
        commande.statut = 'refusee'
        # Motif de refus (facultatif) : un motif vide ne doit pas effacer les notes du client
        raison = (request.POST.get('raison') or '').strip()
        if raison:
            commande.notes = raison
        # Commande refusée : le client récupère les points qu'il avait engagés.
        if fidelite.rembourser_points(commande):
            commande.points_utilises = 0
            commande.reduction_points = 0
        messages.warning(request, f'Commande #{commande.pk} refusée.')
    elif action == 'preparation' and commande.statut == 'acceptee':
        commande.statut = 'en_preparation'
        messages.success(request, f'Commande #{commande.pk} en préparation.')
    elif action == 'prete' and commande.statut in ('acceptee', 'en_preparation'):
        commande.statut = 'prete'
        if commande.emporter:
            messages.success(request, f'Commande #{commande.pk} prête — le client peut venir la récupérer.')
        else:
            messages.success(request, f'Commande #{commande.pk} prête — assignez un livreur.')
    elif action == 'assigner' and commande.statut in ('acceptee', 'en_preparation', 'prete'):
        livreur = get_object_or_404(
            User, pk=request.POST.get('livreur'), role='livreur', restaurant_attache=resto,
        )
        if hasattr(commande, 'livraison'):
            commande.livraison.livreur = livreur
            commande.livraison.save()
        else:
            Livraison.objects.create(commande=commande, livreur=livreur, statut='assignee')
        if commande.statut in ('acceptee', 'en_preparation'):
            commande.statut = 'prete'
        # Confiée à un livreur maison : elle n'est plus offerte au pool libre.
        commande.livraison_libre = False
        messages.success(request, f'Livraison #{commande.pk} déléguée à {livreur.get_full_name() or livreur.username}.')
    elif action == 'liberer' and commande.statut in ('acceptee', 'en_preparation', 'prete'):
        # Confie la commande au pool de livreurs INDÉPENDANTS. Sans effet si
        # une livraison est déjà en cours.
        if hasattr(commande, 'livraison'):
            messages.error(request, 'Cette commande a déjà un livreur assigné.')
            return redirect('core:resto_commandes')
        ouverture = creneaux.pool_ouvert_a_partir_de(commande)
        if ouverture:
            messages.error(request, f'Commande programmée : vous pourrez la confier aux livreurs '
                                    f'à partir de {timezone.localtime(ouverture, creneaux.fuseau(resto)):%d/%m à %H:%M}.')
            return redirect('core:resto_commandes')
        commande.livraison_libre = True
        _notifier_pool_nouvelle_mission(commande)
        messages.success(
            request,
            f'Commande #{commande.pk} confiée aux livreurs indépendants. '
            'Le premier disponible pourra la prendre.',
        )
    elif action == 'reprendre_libre' and commande.livraison_libre and not hasattr(commande, 'livraison'):
        # Le restaurant retire la commande du pool (tant qu'aucun livreur ne l'a prise).
        commande.livraison_libre = False
        messages.info(request, f'Commande #{commande.pk} retirée du pool des livreurs indépendants.')
    else:
        messages.error(request, 'Action impossible pour ce statut.')
        return redirect('core:resto_commandes')

    commande.save()
    AuditLog.objects.create(
        user=request.user, action=f'COMMANDE_{(action or "?").upper()}',
        model_name='Commande', object_id=str(commande.pk),
        description={'statut': commande.statut},
        ip_address=request.META.get('REMOTE_ADDR'),
    )
    return redirect('core:resto_commandes')


# ─── PLATS ───────────────────────────────────────────────────
@resto_required
def plats(request):
    resto = request.resto
    qs = resto.plats.annotate(
        vol=Sum('lignecommande__quantite'),
        nb_likes=Count('favoris', distinct=True),
    ).select_related('categorie').order_by('-created_at')
    return render(request, 'resto/plats.html', {
        'resto': resto, 'plats': qs, 'today': timezone.localdate(),
        'active_page': 'plats',
    })


@resto_required
def plat_delete(request, pk):
    plat = get_object_or_404(Plat, pk=pk, restaurant=request.resto)
    nom = plat.nom
    plat.delete()
    messages.success(request, f'Plat « {nom} » supprimé.')
    return redirect('core:resto_plats')


@resto_required
def plat_du_jour(request, pk):
    """Définit / retire ce plat comme plat du jour (un seul par restaurant)."""
    resto = request.resto
    plat = get_object_or_404(Plat, pk=pk, restaurant=resto)
    today = timezone.localdate()
    if plat.plat_du_jour_le == today:
        plat.plat_du_jour_le = None
        plat.save(update_fields=['plat_du_jour_le'])
        messages.info(request, f'« {plat.nom} » n\'est plus le plat du jour.')
    else:
        # Un seul plat du jour à la fois pour ce restaurant
        resto.plats.exclude(pk=plat.pk).update(plat_du_jour_le=None)
        plat.plat_du_jour_le = today
        plat.is_available = True
        plat.save(update_fields=['plat_du_jour_le', 'is_available'])
        messages.success(request, f'« {plat.nom} » est le plat du jour ! (jusqu\'à minuit)')
    return redirect('core:resto_plats')


def enregistrer_plat(request, plat, resto, admin=False):
    """Valide et enregistre le formulaire de plat (espace restaurant ET admin).
    Renvoie le plat enregistré, ou None si le formulaire est invalide (les
    erreurs sont déjà posées dans `messages`)."""
    nom = request.POST.get('nom', '').strip()
    prix = request.POST.get('prix', '0')
    type_plat = request.POST.get('type_plat', '')
    if not nom or not prix.isdigit() or int(prix) <= 0:
        messages.error(request, 'Nom et prix (nombre positif) sont obligatoires.')
        return None
    if type_plat not in dict(Plat.TYPE_PLAT_CHOICES):
        messages.error(request, 'Veuillez choisir le type de plat.')
        return None
    lignes_creneaux, erreur = creneaux.lire_formulaire(request.POST)
    if erreur:
        messages.error(request, erreur)
        return None

    if plat is None:
        plat = Plat(restaurant=resto)
    plat.nom = nom
    plat.prix = int(prix)
    # Frais de livraison : le barème par distance du restaurant (Profil)
    # a remplacé le frais par plat. On garde le champ (repli historique)
    # mais on ne l'édite plus ici — encore accepté si un ancien
    # formulaire l'envoie.
    frais = request.POST.get('frais_livraison', '')
    if str(frais).isdigit():
        plat.frais_livraison = int(frais)
    plat.description = request.POST.get('description', '')
    plat.ingredients = request.POST.get('ingredients', '')
    plat.allergies = request.POST.get('allergies', '')
    cat = request.POST.get('categorie')
    plat.categorie = Categorie.objects.filter(pk=cat).first() if cat else None
    plat.type_plat = type_plat
    plat.is_available = request.POST.get('is_available') == 'on'
    plat.is_popular = request.POST.get('is_popular') == 'on'
    if admin:
        # Seul l'admin décide de la visibilité (modération)
        plat.is_visible = request.POST.get('is_visible') == 'on'
    elif plat.pk is None:
        plat.is_visible = True  # un nouveau plat est visible ; un plat masqué par l'admin le reste
    if 'image' in request.FILES:
        plat.image = request.FILES['image']
    plat.save()
    # Photos supplémentaires (galerie)
    for f in request.FILES.getlist('photos'):
        PlatImage.objects.create(plat=plat, image=f)

    plat.moments.set(MomentRepas.objects.filter(pk__in=request.POST.getlist('moments')))
    _enregistrer_complements(plat, request.POST)
    _enregistrer_inclus(plat, request.POST)
    creneaux.remplacer(plat, lignes_creneaux)
    return plat


def contexte_formulaire_plat(plat, resto):
    """Contexte du gabarit partials/plat_form_corps.html."""
    return {
        'resto': resto, 'plat': plat,
        # Catégories visibles (+ celle du plat, même masquée, pour ne pas la perdre)
        'categories': Categorie.objects.filter(
            Q(is_active=True) | Q(pk=plat.categorie_id if plat else None)
        ).order_by('ordre', 'id'),
        'types_plat': Plat.TYPE_PLAT_CHOICES,
        # Moments actifs (+ ceux déjà cochés, même désactivés, pour ne pas les perdre)
        'moments': MomentRepas.objects.filter(
            Q(is_active=True) | Q(pk__in=plat.moments.values('pk') if plat else [])
        ),
        'moments_coches': set(plat.moments.values_list('pk', flat=True)) if plat else set(),
        'groupes': (
            plat.groupes_complements.prefetch_related('options') if plat else []
        ),
        'inclus': plat.elements_inclus.all() if plat else [],
        **creneaux.contexte_formulaire(plat),
    }


@resto_required
def plat_form(request, pk=None):
    resto = request.resto
    plat = get_object_or_404(Plat, pk=pk, restaurant=resto) if pk else None

    if request.method == 'POST':
        enregistre = enregistrer_plat(request, plat, resto)
        if enregistre:
            messages.success(request, f'Plat « {enregistre.nom} » enregistré.')
            return redirect('core:resto_plats')

    return render(request, 'resto/plat_form.html', {
        **contexte_formulaire_plat(plat, resto),
        'url_retour': reverse('core:resto_plats'),
        'active_page': 'plats',
    })


def _enregistrer_complements(plat, donnees):
    """Remplace les groupes de compléments du plat par ceux du formulaire.

    Les groupes arrivent sous forme de listes parallèles, indexées par un
    identifiant de ligne côté navigateur :
        groupe_nom[3]="Boisson", option_nom[3][]=["Jus"], option_prix[3][]=["1000"]

    On efface puis recrée plutôt que de rapprocher ligne à ligne : c'est plus
    simple à suivre, et les commandes passées ne sont pas affectées puisque
    leurs choix sont recopiés (cf. ChoixLigneCommande).
    """
    plat.groupes_complements.all().delete()

    indices = [
        cle[len('groupe_nom['):-1]
        for cle in donnees
        if cle.startswith('groupe_nom[') and cle.endswith(']')
    ]

    for ordre, index in enumerate(indices):
        nom = (donnees.get(f'groupe_nom[{index}]') or '').strip()
        if not nom:
            continue

        groupe = GroupeComplement.objects.create(
            plat=plat, nom=nom[:80], ordre=ordre,
            obligatoire=donnees.get(f'groupe_obligatoire[{index}]') == 'on',
        )

        noms = donnees.getlist(f'option_nom[{index}][]')
        prix = donnees.getlist(f'option_prix[{index}][]')
        for rang, nom_option in enumerate(noms):
            nom_option = (nom_option or '').strip()
            if not nom_option:
                continue
            brut = (prix[rang] if rang < len(prix) else '') or '0'
            # Un montant vide ou non numérique vaut « offert » : c'est le cas
            # le plus courant, et cela évite de bloquer la saisie.
            supplement = int(brut) if str(brut).strip().isdigit() else 0
            OptionComplement.objects.create(
                groupe=groupe, nom=nom_option[:80],
                supplement=supplement, ordre=rang,
            )

        # Un groupe sans option n'a pas de sens : il piégerait le client sur
        # un choix impossible s'il était marqué obligatoire.
        if not groupe.options.exists():
            groupe.delete()


def _enregistrer_inclus(plat, donnees):
    """Remplace la liste de ce qui vient avec le plat (information seule)."""
    plat.elements_inclus.all().delete()
    for ordre, nom in enumerate(donnees.getlist('inclus_nom[]')):
        nom = (nom or '').strip()
        if nom:
            ElementInclus.objects.create(plat=plat, nom=nom[:120], ordre=ordre)


@resto_required
def plat_toggle(request, pk):
    plat = get_object_or_404(Plat, pk=pk, restaurant=request.resto)
    plat.is_available = not plat.is_available
    plat.save(update_fields=['is_available'])
    messages.success(request, f'« {plat.nom} » {"disponible" if plat.is_available else "indisponible"}.')
    return redirect('core:resto_plats')


# ─── MESSAGES ────────────────────────────────────────────────
@resto_required
def conversations(request):
    resto = request.resto
    convs = (
        Conversation.objects.filter(restaurant=resto)
        .select_related('client', 'plat')
        .annotate(non_lus=Count('messages', filter=Q(messages__sender='client', messages__is_read=False)))
        .order_by('-updated_at')
    )
    return render(request, 'resto/messages.html', {
        'resto': resto, 'conversations': convs, 'active_page': 'messages',
    })


@resto_required
def conversation_detail(request, pk):
    resto = request.resto
    conv = get_object_or_404(
        Conversation.objects.select_related('client', 'plat'), pk=pk, restaurant=resto,
    )
    if request.method == 'POST':
        texte = (request.POST.get('texte') or '').strip()
        if texte:
            Message.objects.create(conversation=conv, sender='restaurant', texte=texte)
            conv.save(update_fields=['updated_at'])
        return redirect('core:resto_conversation', pk=pk)

    # Les messages du client sont lus dès l'ouverture du fil
    if conv.messages.filter(sender='client', is_read=False).update(is_read=True):
        messages_lus(conv)  # accusés de lecture → temps réel (seulement si changement)
    return render(request, 'resto/conversation.html', {
        'resto': resto, 'conv': conv,
        'msgs': conv.messages.all(),
        'active_page': 'messages',
    })


# ─── LIVREURS ────────────────────────────────────────────────
@resto_required
def livreurs(request):
    resto = request.resto

    if request.method == 'POST':
        nom = request.POST.get('nom', '').strip()
        telephone = request.POST.get('telephone', '').strip()
        email = request.POST.get('email', '').strip()
        username = email or f"livreur.{secrets.token_hex(3)}@menu.cm"
        if User.objects.filter(username=username).exists():
            messages.error(request, 'Un compte existe déjà avec cet email.')
        elif not nom:
            messages.error(request, 'Le nom du livreur est obligatoire.')
        else:
            # Mot de passe : saisi par le restaurant, sinon généré automatiquement
            password = (request.POST.get('password') or '').strip()
            generated = False
            if not password:
                password = secrets.token_urlsafe(8)
                generated = True
            parts = nom.split(' ', 1)
            User.objects.create_user(
                username=username, email=email or username, password=password,
                first_name=parts[0], last_name=parts[1] if len(parts) > 1 else '',
                telephone=telephone, role='livreur', restaurant_attache=resto,
            )
            if generated:
                messages.success(
                    request,
                    f'Livreur « {nom} » créé. Mot de passe généré à transmettre — '
                    f'Utilisateur : {username} · Mot de passe : {password} '
                    f'(affiché une seule fois, notez-le maintenant).',
                )
            else:
                messages.success(
                    request,
                    f'Livreur « {nom} » créé avec le mot de passe choisi. '
                    f'Identifiant à transmettre : {username}',
                )
        return redirect('core:resto_livreurs')

    qs = User.objects.filter(role='livreur', restaurant_attache=resto).annotate(
        en_cours=Count('livraisons', filter=Q(livraisons__statut__in=['assignee', 'en_collecte', 'en_livraison'])),
    )
    return render(request, 'resto/livreurs.html', {
        'resto': resto, 'livreurs': qs, 'active_page': 'livreurs',
    })


# ─── COMMUNAUTÉ (abonnés & likes) ────────────────────────────
@resto_required
def communaute(request):
    resto = request.resto
    abonnes = Abonnement.objects.filter(restaurant=resto).select_related('client').order_by('-created_at')
    plats_likes = (
        resto.plats.annotate(nb_likes=Count('favoris', distinct=True))
        .filter(nb_likes__gt=0).order_by('-nb_likes')
    )
    derniers_likes = (
        Favori.objects.filter(plat__restaurant=resto)
        .select_related('client', 'plat').order_by('-created_at')[:20]
    )
    return render(request, 'resto/communaute.html', {
        'resto': resto,
        'abonnes': abonnes,
        'plats_likes': plats_likes,
        'derniers_likes': derniers_likes,
        'total_likes': Favori.objects.filter(plat__restaurant=resto).count(),
        'active_page': 'communaute',
    })


# ─── FINANCES ────────────────────────────────────────────────
VIREMENT = 'carte'  # mode « virement bancaire » (traité à la main)
DELAI_APRES_CHANGEMENT_COMPTE = timedelta(hours=24)


def _modes_versement(resto):
    """{code: libellé} proposés à ce restaurant : opérateurs Mobile Money de
    son pays (selon les routes de retrait des agrégateurs), puis le virement."""
    from core.paiements import routeur
    pays_code, ville = routeur.lieu_du_restaurant(resto)
    modes = routeur.operateurs_de_versement(pays_code, ville) or {
        o['code']: o['nom'] for o in routeur.config()['operateurs'].values() if o['actif']}
    return {**modes, VIREMENT: 'Virement bancaire'}


def _libelle_mode(mode):
    from core.paiements import routeur
    if mode == VIREMENT:
        return 'Virement bancaire'
    op = routeur.config()['operateurs'].get(mode)
    return op['nom'] if op else mode


def _compte_versement_invalide(mode, numero, modes=None):
    """Message d'erreur, ou '' si le compte de versement est acceptable.
    `modes` : modes proposés (à l'enregistrement) ; sinon tout opérateur connu."""
    from core.paiements import routeur
    connus = modes if modes is not None else {**routeur.config()['operateurs'], VIREMENT: ''}
    if mode not in connus:
        return 'Mode de versement inconnu.'
    if mode == VIREMENT:
        return '' if 5 <= len(numero) <= 50 else 'Références bancaires invalides (5 à 50 caractères).'
    chiffres = ''.join(c for c in numero if c.isdigit())
    if not 8 <= len(chiffres) <= 15 or any(c not in '0123456789 +-.' for c in numero):
        return 'Numéro Mobile Money invalide.'
    return ''


def _retraits_suspendus_jusqua(resto):
    """Fin de la suspension des retraits après un changement de compte, ou None."""
    if not resto.versement_modifie_le:
        return None
    fin = resto.versement_modifie_le + DELAI_APRES_CHANGEMENT_COMPTE
    return fin if fin > timezone.now() else None


def _changer_compte_versement(request, resto):
    mode = request.POST.get('mode_paiement', '')
    numero = ' '.join(request.POST.get('numero_compte', '').split())
    if not request.user.check_password(request.POST.get('mot_de_passe', '')):
        messages.error(request, 'Mot de passe incorrect — compte de versement inchangé.')
        return
    erreur = _compte_versement_invalide(mode, numero, _modes_versement(resto))
    if erreur:
        messages.error(request, erreur)
        return
    if (mode, numero) == (resto.versement_mode, resto.versement_numero):
        messages.info(request, 'Compte de versement inchangé.')
        return
    ancien = resto.versement_numero
    resto.versement_mode, resto.versement_numero = mode, numero
    # Premier enregistrement : pas de délai. Remplacement d'un compte existant :
    # retraits suspendus, le temps que le vrai titulaire soit prévenu.
    resto.versement_modifie_le = timezone.now() if ancien else None
    resto.save(update_fields=['versement_mode', 'versement_numero', 'versement_modifie_le'])
    AuditLog.objects.create(
        user=request.user, action='COMPTE_VERSEMENT_MODIFIE', model_name='RestaurantProfile',
        object_id=str(resto.pk), description={'mode': mode, 'ancien': ancien, 'nouveau': numero},
        ip_address=request.META.get('REMOTE_ADDR'),
    )
    from core.paiements import alertes
    alertes.alerter(
        titre=f'Compte de versement {"modifié" if ancien else "enregistré"} — {resto.nom}',
        message='Vérifiez ce changement avant d’approuver les prochains retraits de ce restaurant.',
        niveau='avertissement' if ancien else 'info', categorie='securite',
        details={'restaurant': resto.nom, 'mode': _libelle_mode(mode), 'ancien': ancien or '—', 'nouveau': numero},
        email=bool(ancien),
    )
    if ancien:
        from core.emailing import envoyer_email
        envoyer_email(
            request.user.email, '[MENU] Compte de versement modifié',
            f'Le compte de versement de « {resto.nom} » vient d’être remplacé par {numero} '
            f'({_libelle_mode(mode)}). Les retraits sont suspendus 24 h.\n\n'
            'Si vous n’êtes pas à l’origine de ce changement, changez votre mot de passe et contactez le support MENU.',
        )
        messages.success(request, 'Compte de versement modifié. Par sécurité, les retraits sont suspendus 24 h.')
    else:
        messages.success(request, 'Compte de versement enregistré.')


def _demander_retrait(request, resto):
    from core.paiements.routeur import mode_pour_operateur
    try:
        montant = int(request.POST.get('montant', '0'))
    except ValueError:
        montant = 0
    # Verrou sur le restaurant le temps de contrôler le solde ET de créer
    # le retrait : deux demandes simultanées (double clic, deux onglets)
    # passaient sinon toutes deux le contrôle et dépassaient le solde.
    with transaction.atomic():
        resto = RestaurantProfile.objects.select_for_update().get(pk=resto.pk)
        solde = _solde_disponible(resto)
        suspendu = _retraits_suspendus_jusqua(resto)
        if not resto.versement_numero or _compte_versement_invalide(resto.versement_mode, resto.versement_numero):
            messages.error(request, 'Enregistrez d’abord votre compte de versement.')
        elif suspendu:
            messages.error(request, f'Compte de versement modifié récemment : retraits possibles à partir du '
                                    f'{timezone.localtime(suspendu):%d/%m à %H:%M}.')
        elif montant < 1000:
            messages.error(request, 'Montant minimum de retrait : 1 000 F.')
        elif montant > solde:
            messages.error(request, f'Solde insuffisant ({int(solde)} F disponibles).')
        else:
            # Toujours le compte enregistré : jamais un numéro saisi avec la demande.
            RetraitFonds.objects.create(
                restaurant=resto, montant=montant,
                mode_paiement=VIREMENT if resto.versement_mode == VIREMENT else mode_pour_operateur(resto.versement_mode),
                operateur='' if resto.versement_mode == VIREMENT else resto.versement_mode,
                numero_compte=resto.versement_numero,
            )
            messages.success(request, f'Demande de retrait de {montant} F enregistrée — traitement sous 48 h.')


@resto_required
def finances(request):
    resto = request.resto

    if request.method == 'POST':
        if request.POST.get('form') == 'compte_versement':
            _changer_compte_versement(request, resto)
        else:
            _demander_retrait(request, resto)
        return redirect('core:resto_finances')

    # « Livrées » au sens comptable = livrées par un livreur OU récupérées sur
    # place (commande à emporter validée par le restaurant via le code de retrait).
    livrees = resto.commandes.filter(statut__in=Commande.STATUTS_FINALISES)
    gains_especes = livrees.exclude(pk__in=_payees_via_plateforme(livrees).values('pk')) \
        .aggregate(t=Sum('montant_restaurant'))['t'] or 0
    gains_total = livrees.aggregate(t=Sum('montant_restaurant'))['t'] or 0
    commission_total = livrees.aggregate(t=Sum('commission_eeuez'))['t'] or 0
    # Argent gelé : commandes payées mais pas encore livrées / récupérées (en cours).
    # Le montant n'entre dans le solde disponible qu'à la confirmation de réception
    # (livraison) ou à la saisie du code de retrait (à emporter).
    EN_COURS = ['en_attente', 'acceptee', 'en_preparation', 'prete', 'en_livraison']
    geles = _payees_via_plateforme(resto.commandes.filter(statut__in=EN_COURS, paiement_confirme=True))
    argent_gele = geles.aggregate(t=Sum('montant_restaurant'))['t'] or 0
    nb_gele = geles.count()
    today = timezone.localdate()
    debut, fin = bornes_mois(today.year, today.month)
    gains_mois = livrees.filter(created_at__gte=debut, created_at__lt=fin) \
        .aggregate(t=Sum('montant_restaurant'))['t'] or 0

    # Revenus des 6 derniers mois (graphique)
    labels, values = [], []
    for i in range(5, -1, -1):
        annee, mois = mois_precedent(today.year, today.month, i)
        debut, fin = bornes_mois(annee, mois)
        v = livrees.filter(created_at__gte=debut, created_at__lt=fin) \
            .aggregate(t=Sum('montant_restaurant'))['t'] or 0
        labels.append(debut.strftime('%b'))
        values.append(int(v))

    return render(request, 'resto/finances.html', {
        'resto': resto,
        'solde': int(_solde_disponible(resto)),
        'gains_especes': int(gains_especes),
        'modes_versement': _modes_versement(resto),
        'versement_mode_libelle': _libelle_mode(resto.versement_mode),
        'retraits_suspendus_jusqua': _retraits_suspendus_jusqua(resto),
        'argent_gele': int(argent_gele),
        'nb_gele': nb_gele,
        'gains_total': int(gains_total),
        'gains_mois': int(gains_mois),
        'commission_total': int(commission_total),
        'commission_rate': resto.commission_rate,
        'nb_livrees': livrees.count(),
        'retraits': resto.retraits.all()[:20],
        'chart_labels': json.dumps(labels),
        'chart_values': json.dumps(values),
        'dernieres': livrees.order_by('-created_at')[:10],
        'active_page': 'finances',
    })


# ─── PROFIL ──────────────────────────────────────────────────
@resto_required
def profil(request):
    resto = request.resto

    if request.method == 'POST':
        form = request.POST.get('form')
        if form == 'infos':
            resto.nom = request.POST.get('nom', resto.nom)
            resto.description = request.POST.get('description', resto.description)
            resto.adresse = request.POST.get('adresse', resto.adresse)
            resto.ville = request.POST.get('ville', resto.ville)
            resto.temps_livraison_moyen = int(request.POST.get('temps_livraison', resto.temps_livraison_moyen) or 30)
            resto.frais_livraison = int(request.POST.get('frais_livraison', resto.frais_livraison) or 500)
            if 'logo' in request.FILES:
                resto.logo = request.FILES['logo']
            if 'cover_image' in request.FILES:
                resto.cover_image = request.FILES['cover_image']
            resto.save()
            messages.success(request, 'Profil mis à jour.')
        elif form == 'bareme':
            _enregistrer_bareme_livraison(request, resto)
        elif form == 'creneaux':
            lignes, erreur = creneaux.lire_formulaire(request.POST)
            if erreur:
                messages.error(request, erreur)
            else:
                creneaux.remplacer(resto, lignes)
                messages.success(request, 'Horaires de livraison enregistrés.' if lignes
                                 else 'Livraison à toute heure.')
        elif form == 'position':
            # Position actuelle capturée par le navigateur (géolocalisation)
            try:
                resto.latitude = round(float(request.POST.get('latitude')), 6)
                resto.longitude = round(float(request.POST.get('longitude')), 6)
                resto.save(update_fields=['latitude', 'longitude'])
                messages.success(request, f'Position enregistrée : {resto.latitude}, {resto.longitude}.')
            except (TypeError, ValueError):
                messages.error(request, 'Coordonnées invalides — autorisez la géolocalisation du navigateur.')
        elif form == 'statut':
            resto.is_open = not resto.is_open
            resto.save(update_fields=['is_open'])
            messages.success(request, 'Restaurant ' + ('ouvert' if resto.is_open else 'fermé') + '.')
        elif form == 'services':
            # Services optionnels : réservation de table, vente à emporter et
            # livraison. Le bouton correspondant n'apparaît dans l'app que s'il
            # est actif ici.
            resto.reservations_actives = request.POST.get('reservations_actives') == 'on'
            resto.plats_a_emporter_actifs = request.POST.get('plats_a_emporter_actifs') == 'on'
            resto.livraison_active = request.POST.get('livraison_active') == 'on'
            resto.save(update_fields=['reservations_actives', 'plats_a_emporter_actifs', 'livraison_active'])
            messages.success(request, 'Services mis à jour.')
        return redirect('core:resto_profil')

    return render(request, 'resto/profil.html', {
        'resto': resto, 'active_page': 'profil',
        'paliers': resto.paliers_livraison.all(),
        **creneaux.contexte_formulaire(resto),
    })


def _enregistrer_bareme_livraison(request, resto):
    """Remplace le barème de livraison par distance du restaurant.

    Le formulaire envoie des lignes parallèles : palier_km[] / palier_prix[].
    """
    lignes, erreur = parser_bareme_livraison(
        request.POST.getlist('palier_km'), request.POST.getlist('palier_prix'),
    )
    if erreur:
        messages.error(request, erreur)
        return

    remplacer_bareme_livraison(resto, lignes)
    if lignes:
        messages.success(request, f'Barème de livraison enregistré ({len(lignes)} tranche(s)).')
    else:
        messages.success(request, 'Barème de livraison retiré — le frais fixe s\'applique.')


# ─── GALERIE ─────────────────────────────────────────────────
@resto_required
def galerie(request):
    resto = request.resto
    if request.method == 'POST':
        files = request.FILES.getlist('medias')
        count = 0
        for f in files:
            ctype = (getattr(f, 'content_type', '') or '').lower()
            name = (f.name or '').lower()
            is_video = ctype.startswith('video') or name.endswith(('.mp4', '.mov', '.webm', '.m4v', '.3gp'))
            RestaurantMedia.objects.create(
                restaurant=resto, type='video' if is_video else 'image', fichier=f,
            )
            count += 1
        if count:
            messages.success(request, f'{count} média(s) ajouté(s) à la galerie.')
        else:
            messages.error(request, 'Aucun fichier sélectionné.')
        return redirect('core:resto_galerie')

    return render(request, 'resto/galerie.html', {
        'resto': resto, 'medias': resto.medias.all(), 'active_page': 'galerie',
    })


@resto_required
def galerie_delete(request, pk):
    media = get_object_or_404(RestaurantMedia, pk=pk, restaurant=request.resto)
    media.delete()
    messages.info(request, 'Média supprimé.')
    return redirect('core:resto_galerie')


# ─── PUBLICATIONS (fil social) ───────────────────────────────
@resto_required
def publications(request):
    """Liste des publications du restaurant + file de validation des
    contributions clients (onglet « En attente »)."""
    resto = request.resto

    if request.method == 'POST':
        action = request.POST.get('action')
        pub = get_object_or_404(
            Publication, pk=request.POST.get('publication_id'), restaurant=resto,
        )
        if action == 'valider' and pub.statut == 'en_attente':
            pub.statut = 'publiee'
            pub.save(update_fields=['statut'])
            # Le contributeur est récompensé (une seule fois, même en cas de
            # re-validation : le grand livre garantit l'unicité).
            mouvement = fidelite.crediter_publication_validee(pub)
            if mouvement:
                messages.success(
                    request,
                    f'Publication validée — elle est visible dans l\'app. '
                    f'{mouvement.montant} points crédités à {pub.auteur.get_full_name() or pub.auteur.username}.',
                )
            else:
                messages.success(request, 'Publication validée — elle est visible dans l\'app.')
        elif action == 'refuser' and pub.statut == 'en_attente':
            pub.statut = 'refusee'
            pub.save(update_fields=['statut'])
            messages.warning(request, 'Contribution refusée.')
        else:
            messages.error(request, 'Action impossible pour ce statut.')
        return redirect('core:resto_publications')

    onglet = request.GET.get('onglet', 'publiees')
    tri = request.GET.get('tri', 'recentes')
    base = Publication.objects.du_restaurant(resto)

    # Compteurs annotés et commentaires préchargés : quelques requêtes pour
    # toute la page au lieu de deux ou trois par publication.
    commentaires_actifs = Prefetch(
        'commentaires',
        queryset=PublicationCommentaire.objects.filter(supprime_par='')
        .select_related('auteur').order_by('-created_at'),
        to_attr='commentaires_actifs',
    )
    liste = (
        base.filter(statut='en_attente' if onglet == 'attente' else 'publiee')
        .select_related('auteur', 'plat')
        .prefetch_related('medias', commentaires_actifs)
        .annotate(
            n_likes=Count('likes', distinct=True),
            n_commentaires=Count('commentaires', filter=Q(commentaires__supprime_par=''), distinct=True),
        )
    )
    liste = liste.order_by('-n_likes', '-created_at') if tri == 'populaires' else liste.order_by('-created_at')

    publiees = base.filter(statut='publiee')
    stats = {
        'likes': PublicationLike.objects.filter(publication__in=publiees).count(),
        'commentaires': PublicationCommentaire.objects.filter(publication__in=publiees, supprime_par='').count(),
    }
    return render(request, 'resto/publications.html', {
        'resto': resto,
        'publications': liste,
        'onglet': onglet,
        'tri': tri,
        'stats': stats,
        'nb_publiees': publiees.count(),
        'nb_attente': base.filter(statut='en_attente').count(),
        'points_contribution': fidelite.config().points_publication_validee,
        'max_medias': MAX_MEDIAS_PAR_PUBLICATION,
        'max_video_mo': MAX_TAILLE_VIDEO_MO,
        'max_image_mo': MAX_TAILLE_IMAGE_MO,
        'plats': resto.plats.filter(is_visible=True).order_by('nom'),
        'active_page': 'publications',
    })


@resto_required
def publication_create(request):
    """Nouvelle publication du restaurant. Immuable une fois créée."""
    resto = request.resto
    if request.method != 'POST':
        return redirect('core:resto_publications')

    texte = (request.POST.get('texte') or '').strip()
    fichiers = request.FILES.getlist('medias')
    if not texte and not fichiers:
        messages.error(request, 'Ajoutez au moins un texte ou un média.')
        return redirect('core:resto_publications')

    erreur = valider_medias(fichiers)
    if erreur:
        messages.error(request, erreur)
        return redirect('core:resto_publications')

    plat = None
    plat_id = request.POST.get('plat')
    if plat_id:
        plat = resto.plats.filter(pk=plat_id).first()

    pub = Publication.objects.create(
        restaurant=resto, auteur=None, texte=texte, plat=plat, statut='publiee',
    )
    creer_medias(pub, fichiers)
    messages.success(request, 'Publication en ligne.')
    return redirect('core:resto_publications')


@resto_required
def publication_delete(request, pk):
    """Suppression douce : masquée partout dans l'app, conservée en base et
    visible par l'administrateur avec le statut « supprimée »."""
    pub = get_object_or_404(Publication, pk=pk, restaurant=request.resto)
    pub.supprime_par = 'restaurant'
    pub.supprime_le = timezone.now()
    pub.save(update_fields=['supprime_par', 'supprime_le'])
    messages.info(request, 'Publication retirée de l\'application.')
    return redirect('core:resto_publications')


@resto_required
def publication_commentaire_delete(request, pk):
    """Modération d'un commentaire sur une publication du restaurant."""
    commentaire = get_object_or_404(
        PublicationCommentaire.objects.select_related('publication'),
        pk=pk, publication__restaurant=request.resto,
    )
    commentaire.supprime_par = 'restaurant'
    commentaire.supprime_le = timezone.now()
    commentaire.save(update_fields=['supprime_par', 'supprime_le'])
    messages.info(request, 'Commentaire supprimé.')
    return redirect('core:resto_publications')


# ─── RÉSERVATIONS ────────────────────────────────────────────
@resto_required
def reservations(request):
    resto = request.resto
    if request.method == 'POST':
        form = request.POST.get('form')
        if form == 'toggle_actif':
            resto.reservations_actives = not resto.reservations_actives
            resto.save(update_fields=['reservations_actives'])
            messages.success(
                request,
                'Réservation de table activée — le bouton apparaît dans l\'application.'
                if resto.reservations_actives else
                'Réservation de table désactivée — le bouton est masqué dans l\'application.',
            )
        elif form == 'prix':
            try:
                resto.prix_reservation = int(request.POST.get('prix_reservation', resto.prix_reservation) or 0)
                resto.save(update_fields=['prix_reservation'])
                messages.success(request, f'Prix de réservation mis à jour : {int(resto.prix_reservation)} F.')
            except (TypeError, ValueError):
                messages.error(request, 'Prix invalide.')
        else:
            resa = get_object_or_404(Reservation, pk=request.POST.get('reservation_id'), restaurant=resto)
            action = request.POST.get('action')
            if action == 'accepter' and resa.statut == 'en_attente':
                # Le resto peut ajuster le prix au moment d'accepter
                prix = request.POST.get('prix')
                if prix and str(prix).isdigit():
                    resa.prix = int(prix)
                if int(resa.prix) <= 0:
                    # Réservation gratuite → confirmée directement (aucun paiement)
                    resa.statut = 'payee'
                    if not resa.code:
                        resa.code = Livraison.generer_code()
                    resa.save(update_fields=['statut', 'prix', 'code', 'updated_at'])
                    messages.success(request, f'Réservation #{resa.pk} acceptée (gratuite) — confirmée.')
                else:
                    resa.statut = 'acceptee'
                    resa.save(update_fields=['statut', 'prix', 'updated_at'])
                    messages.success(request, f'Réservation #{resa.pk} acceptée ({int(resa.prix)} F).')
            elif action == 'refuser' and resa.statut == 'en_attente':
                resa.statut = 'refusee'
                resa.save(update_fields=['statut', 'updated_at'])
                messages.info(request, f'Réservation #{resa.pk} refusée.')
            AuditLog.objects.create(
                user=request.user, action=f'RESERVATION_{(action or "?").upper()}',
                model_name='Reservation', object_id=str(resa.pk),
                description={'statut': resa.statut},
                ip_address=request.META.get('REMOTE_ADDR'),
            )
        return redirect('core:resto_reservations')

    resas = resto.reservations.select_related('client').all()
    return render(request, 'resto/reservations.html', {
        'resto': resto,
        'reservations': resas,
        'en_attente': resas.filter(statut='en_attente').count(),
        'active_page': 'reservations',
    })
