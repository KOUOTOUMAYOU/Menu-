"""Préchargement groupé des données d'une liste de plats (anti « N+1 »).

Sans lui, PlatSerializer interroge la base PLAT PAR PLAT pour la note, le
nombre de notes, la note du client, les photos, les compléments (+ leurs
options), les éléments inclus, le favori, les commandes et les likes :
~7 requêtes × N plats (303 requêtes pour 43 plats).

Ici, chaque information est chargée en UNE requête pour toute la liste,
puis rangée sur chaque plat dans un attribut « _… » que le serializer lit
en priorité. Coût constant (~10 requêtes) quel que soit le nombre de plats.

Fonctionne sur une LISTE déjà chargée (pas seulement un QuerySet) : c'est
indispensable pour les listes ordonnées en Python (classement découverte,
recommandations).
"""
from django.db.models import Avg, Count, Prefetch, Sum, prefetch_related_objects

from .models import Favori, LigneCommande, PlatNote
from .models_complements import GroupeComplement


def precharger_plats(plats, user=None):
    plats = list(plats)
    if not plats:
        return plats
    ids = [p.pk for p in plats]
    connecte = user is not None and getattr(user, 'is_authenticated', False)

    # Relations : 1 requête par relation pour TOUTE la liste. Les clés
    # étrangères déjà chargées (select_related) ne sont pas re-demandées.
    prefetch_related_objects(
        plats,
        'restaurant', 'categorie', 'photos', 'elements_inclus', 'moments',
        'creneaux', 'restaurant__creneaux',
        Prefetch('groupes_complements', queryset=GroupeComplement.objects.prefetch_related('options')),
    )

    # Notes : moyenne + nombre, groupées par plat (1 requête)
    stats_notes = {
        r['plat']: r for r in
        PlatNote.objects.filter(plat__in=ids).values('plat').annotate(moy=Avg('note'), n=Count('id'))
    }
    # Données propres au client connecté (1 requête chacune)
    mes_notes = dict(PlatNote.objects.filter(plat__in=ids, client=user).values_list('plat', 'note')) if connecte else {}
    mes_favoris = set(Favori.objects.filter(plat__in=ids, client=user).values_list('plat', flat=True)) if connecte else set()

    # Compteurs de popularité, sauf s'ils sont déjà annotés (classement_plats)
    besoin_compteurs = not hasattr(plats[0], '_nb_commandes')
    if besoin_compteurs:
        commandes = dict(
            LigneCommande.objects.filter(plat__in=ids).values('plat').annotate(t=Sum('quantite')).values_list('plat', 't')
        )
        likes = dict(
            Favori.objects.filter(plat__in=ids).values('plat').annotate(n=Count('id')).values_list('plat', 'n')
        )

    for p in plats:
        stats = stats_notes.get(p.pk)
        p._note_moy = round(stats['moy'], 1) if stats and stats['moy'] is not None else 0
        p._nb_notes = stats['n'] if stats else 0
        p._ma_note = mes_notes.get(p.pk) if connecte else None
        p._est_favori = p.pk in mes_favoris
        if besoin_compteurs:
            p._nb_commandes = commandes.get(p.pk) or 0
            p._nb_likes = likes.get(p.pk) or 0
    return plats


def precharger_restaurants(restos, user=None):
    """Même principe pour RestaurantProfileSerializer : nombre de plats,
    d'abonnés, abonnement du client, plat du jour, paliers et créneaux de
    livraison en ~4 requêtes pour toute la liste (au lieu de 4 par restaurant)."""
    from django.utils import timezone
    from .models import Abonnement, Plat

    restos = [r for r in restos if r is not None]
    uniques = list({r.pk: r for r in restos}.values())
    if not uniques:
        return restos
    ids = [r.pk for r in uniques]
    connecte = user is not None and getattr(user, 'is_authenticated', False)

    prefetch_related_objects(uniques, 'paliers_livraison', 'creneaux')
    nb_plats = dict(
        Plat.objects.filter(restaurant__in=ids, is_available=True, is_visible=True)
        .values('restaurant').annotate(n=Count('id')).values_list('restaurant', 'n')
    )
    nb_abonnes = dict(
        Abonnement.objects.filter(restaurant__in=ids).values('restaurant').annotate(n=Count('id'))
        .values_list('restaurant', 'n')
    )
    suivis = set(Abonnement.objects.filter(restaurant__in=ids, client=user).values_list('restaurant', flat=True)) if connecte else set()
    du_jour = {}
    for resto_id, plat_id in (Plat.objects.filter(restaurant__in=ids, plat_du_jour_le=timezone.localdate(), is_available=True)
                              .order_by('id').values_list('restaurant', 'id')):
        du_jour.setdefault(resto_id, plat_id)

    for r in uniques:
        r._nb_plats = nb_plats.get(r.pk, 0)
        r._nb_abonnes = nb_abonnes.get(r.pk, 0)
        r._est_suivi = r.pk in suivis
        r._plat_du_jour_id = du_jour.get(r.pk)
    # Une même instance peut apparaître plusieurs fois (commandes) : on recopie
    par_id = {r.pk: r for r in uniques}
    for r in restos:
        if r is not par_id[r.pk]:
            for attr in ('_nb_plats', '_nb_abonnes', '_est_suivi', '_plat_du_jour_id'):
                setattr(r, attr, getattr(par_id[r.pk], attr))
            r._prefetched_objects_cache = getattr(par_id[r.pk], '_prefetched_objects_cache', {})
    return restos


def precharger_commandes(commandes, user=None):
    """Liste de commandes (CommandeSerializer) : lignes + plats, restaurant,
    client, livraison et livreur chargés en un nombre constant de requêtes."""
    commandes = list(commandes)
    if not commandes:
        return commandes
    prefetch_related_objects(commandes, 'restaurant', 'client', 'livraison__livreur', 'lignes__plat')
    plats = [l.plat for c in commandes for l in c.lignes.all() if l.plat is not None]
    precharger_plats(plats, user=user)
    precharger_restaurants([c.restaurant for c in commandes], user=user)
    return commandes
