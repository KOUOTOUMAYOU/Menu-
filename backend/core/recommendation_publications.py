# ═══════════════════════════════════════════════════════════
#  Classement du fil de publications
#
#  Objectif produit : un fil « tendance mais personnel ». Les publications
#  qui marchent remontent, les récentes ne sont jamais noyées, et chaque
#  utilisateur voit un ordre différent — sans jamais casser la pagination.
#
#  Poids = plancher + Σ (poids × composante normalisée 0..1)
#    · engagement  40 %  — likes×1 + commentaires×2 (échelle log)
#    · fraîcheur   30 %  — décroissance par demi-vie (3 jours)
#    · affinité    30 %  — restaurants suivis + catégories déjà commandées
#    · proximité   25 %  — restaurant tout proche du client (position connue)
#
#  Seules les publications des restaurants du PAYS du client sont proposées,
#  par niveaux (core/zone_client.py) : moins de 15 km d'abord, puis le reste
#  de sa ville, puis le reste du pays ; le tirage pondéré joue à l'intérieur
#  de chaque niveau. Zone vide ou sans publication : toutes, en prévenant
#  l'app (`zone`).
#
#  Ordre = tirage pondéré sans remise (Efraimidis–Spirakis) : clé u^(1/poids)
#  avec u un aléa propre à (utilisateur, créneau de 6 h, publication).
#  Les publications qui marchent passent plus souvent devant, mais deux
#  utilisateurs n'ont jamais le même ordre, l'ordre se renouvelle toutes les
#  6 h, et grâce au plancher TOUTE publication finit par être montrée en haut
#  chez quelqu'un — le fil alterne au lieu de figer un classement.
#
#  L'échelle log de l'engagement reste essentielle : sans elle, une
#  publication virale écraserait toutes les autres.
# ═══════════════════════════════════════════════════════════

import base64
import hashlib
import json
import time
from types import SimpleNamespace

from django.core.cache import cache
from django.db.models import Count, Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .models import Publication, Abonnement, LigneCommande
# Helpers de scoring partagés avec le moteur de recommandation des plats.
from .recommendation import _distance_score, _log_norm

# Poids des composantes
W_ENGAGEMENT = 0.40
W_FRAICHEUR = 0.30
W_AFFINITE = 0.30
W_PROXIMITE = 0.25
PLANCHER = 0.2   # chance minimale de toute publication d'être mise en avant

# Une publication perd la moitié de son bonus fraîcheur au bout de 3 jours.
# (14 jours convient aux plats, c'est bien trop lent pour du contenu social.)
PUB_RECENCY_HALF_DAYS = 3.0

# Fenêtre de candidats : on ne score jamais toute la table.
MAX_CANDIDATS = 1000         # toutes les publications visibles, dans la limite du raisonnable
BUCKET_SECONDES = 6 * 3600   # le mélange évolue toutes les 6 h

# Poids internes de l'affinité
AFF_RESTAURANT = 0.6
AFF_CATEGORIE = 0.4


def _fraicheur(created_at):
    """1.0 à l'instant de la publication → décroît par demi-vie."""
    import math
    age_days = max(0.0, (timezone.now() - created_at).total_seconds() / 86400.0)
    return math.exp(-math.log(2) * age_days / PUB_RECENCY_HALF_DAYS)


def _jitter(seed, bucket, pub_id):
    """Aléa déterministe 0..1 : même (graine, bucket, publication) => même valeur.
    C'est ce qui rend le fil personnel SANS casser la pagination."""
    brut = f'{seed}:{bucket}:{pub_id}'.encode('utf-8')
    digest = hashlib.md5(brut).digest()
    return (int.from_bytes(digest[:4], 'big') + 1) / (0xFFFFFFFF + 2)  # dans ]0, 1[


def bucket_courant():
    return int(time.time() // BUCKET_SECONDES)


# ─── Curseur de pagination ───────────────────────────────────
# Le curseur fige le bucket ET la borne haute de date. Sans lui, le bucket
# pourrait basculer en plein défilement et de nouvelles publications
# s'insérer entre deux pages → doublons et trous.

def encoder_curseur(bucket, avant):
    payload = json.dumps({'b': bucket, 'a': avant.isoformat()})
    return base64.urlsafe_b64encode(payload.encode('utf-8')).decode('ascii')


def decoder_curseur(curseur):
    """Retourne (bucket, avant) ou (None, None) si le curseur est absent/illisible."""
    if not curseur:
        return None, None
    try:
        payload = json.loads(base64.urlsafe_b64decode(curseur.encode('ascii')).decode('utf-8'))
        avant = parse_datetime(payload['a'])
        if avant is None:
            return None, None
        return int(payload['b']), avant
    except Exception:
        return None, None


# ─── Affinité utilisateur ────────────────────────────────────

def _profil_affinite(user):
    """Pré-charge en 2 requêtes ce qu'on sait des goûts de l'utilisateur :
    restaurants suivis + poids par catégorie (déduits de ses commandes)."""
    if not user or user.is_anonymous:
        return set(), {}

    suivis = set(
        Abonnement.objects.filter(client=user).values_list('restaurant_id', flat=True)
    )

    # Aucune table de préférences n'existe : on déduit les goûts de l'historique.
    lignes = (
        LigneCommande.objects
        .filter(commande__client=user, plat__categorie__isnull=False)
        .values('plat__categorie')
        .annotate(n=Count('id'))
    )
    compteurs = {row['plat__categorie']: row['n'] for row in lignes}
    maxi = max(compteurs.values(), default=0)
    categories = {cid: n / maxi for cid, n in compteurs.items()} if maxi else {}
    return suivis, categories


def _affinite(pub, suivis, categories):
    suit = 1.0 if pub.restaurant_id in suivis else 0.0
    cat = categories.get(pub.categorie_id, 0.0) if pub.categorie_id else 0.0
    return AFF_RESTAURANT * suit + AFF_CATEGORIE * cat


# ─── Sélection des candidats ─────────────────────────────────

def _annoter_compteurs(qs):
    return qs.annotate(
        n_likes=Count('likes', distinct=True),
        n_commentaires=Count('commentaires', filter=Q(commentaires__supprime_par=''), distinct=True),
    )


def _candidats(avant, restaurant_ids=None):
    """Pré-filtre du classement, en version LÉGÈRE : seules les colonnes utiles
    au score (date, restaurant, catégorie du plat, compteurs) — ni objets liés
    ni médias. Les publications complètes ne sont chargées que pour la page
    affichée (cf. classer_publications)."""
    lignes = (
        _annoter_compteurs(Publication.objects.visibles().filter(
            created_at__lte=avant,
            **({'restaurant_id__in': restaurant_ids} if restaurant_ids is not None else {}),
        ))
        .order_by('-created_at')
        .values('pk', 'created_at', 'restaurant_id', 'plat__categorie_id', 'n_likes', 'n_commentaires')
        [:MAX_CANDIDATS]
    )
    return [
        SimpleNamespace(pk=l['pk'], created_at=l['created_at'], restaurant_id=l['restaurant_id'],
                        categorie_id=l['plat__categorie_id'], n_likes=l['n_likes'], n_commentaires=l['n_commentaires'])
        for l in lignes
    ]


def _ordre_classe(user, graine, bucket, avant, zone=None):
    """(identifiants de toutes les publications candidates dans l'ordre du fil,
    état de la zone : 'ok' / 'vide' / 'inconnue')."""
    etat = 'inconnue' if zone is None or not zone.connue else 'ok'
    candidats = _candidats(avant, zone.ids) if etat == 'ok' and zone.ids else []
    if etat == 'ok' and not candidats:
        etat = 'vide'  # aucun restaurant ou aucune publication près du client
    if not candidats:
        candidats = _candidats(avant)
    if not candidats:
        return [], etat
    position = zone is not None and zone.position
    suivis, categories = _profil_affinite(user)
    max_engagement = max((p.n_likes + 2 * p.n_commentaires for p in candidats), default=0)
    scores = []
    for pub in candidats:
        engagement = _log_norm(pub.n_likes + 2 * pub.n_commentaires, max_engagement)
        poids = (
            PLANCHER
            + W_ENGAGEMENT * engagement
            + W_FRAICHEUR * _fraicheur(pub.created_at)
            + W_AFFINITE * _affinite(pub, suivis, categories)
            + (W_PROXIMITE * _distance_score(zone.distance(pub.restaurant_id)) if position else 0.0)
        )
        # Tirage pondéré : clé u^(1/poids), triée par ordre décroissant
        scores.append((pub.pk, _jitter(graine, bucket, pub.pk) ** (1.0 / poids)))
    # Niveau de zone d'abord (15 km, ville, pays), puis tirage pondéré ; le pk
    # départage les ex æquo pour garantir la stabilité.
    niveau_de = {p.pk: (zone.niveau(p.restaurant_id) if etat == 'ok' else 0) for p in candidats}
    scores.sort(key=lambda t: (niveau_de[t[0]], -t[1], -t[0]))
    return [pk for pk, _ in scores], etat


# ─── Point d'entrée ──────────────────────────────────────────

def classer_publications(user=None, curseur=None, page=1, taille=10, zone=None):
    """Retourne (publications_de_la_page, curseur, a_suivant, état de la zone).

    L'ordre est une fonction pure de (graine utilisateur, bucket, borne de date),
    donc rejouable à l'identique d'une page à l'autre. Il est calculé une fois
    par curseur puis gardé en cache : les pages suivantes ne font que
    découper la liste et charger leurs 10 publications.
    """
    bucket, avant = decoder_curseur(curseur)
    if bucket is None:
        bucket, avant = bucket_courant(), timezone.now()

    # Graine de mélange : propre à l'utilisateur, stable dans le temps.
    if user and not user.is_anonymous:
        graine = str(getattr(user, 'feed_seed', '') or user.pk)
    else:
        graine = 'anonyme'

    # La zone fait partie de la clé : un autre lieu = un autre fil
    signature_zone = ''
    if zone is not None and zone.connue:
        position = f'{round(zone.lat, 2)},{round(zone.lon, 2)}' if zone.position else ''
        signature_zone = f'{position}|{zone.ville}|{zone.pays}|{",".join(map(str, sorted(zone.ids)))}'
    cle = 'feed:' + hashlib.sha1(
        f'{graine}|{getattr(user, "pk", "")}|{bucket}|{avant.isoformat()}|{signature_zone}'.encode()).hexdigest()
    en_cache = cache.get(cle)
    if en_cache is None:
        en_cache = _ordre_classe(user, graine, bucket, avant, zone)
        cache.set(cle, en_cache, 30 * 60)  # durée de vie d'une session de défilement
    ordre, etat_zone = en_cache

    page = max(1, int(page or 1))
    taille = max(1, min(50, int(taille or 10)))
    debut = (page - 1) * taille
    ids = ordre[debut:debut + taille]
    a_suivant = len(ordre) > debut + taille

    # Publications complètes pour la page seulement (une publication masquée
    # entre-temps disparaît simplement de la page).
    par_id = {
        p.pk: p for p in _annoter_compteurs(
            Publication.objects.visibles().filter(pk__in=ids)
            .select_related('restaurant', 'auteur', 'plat', 'plat__categorie')
            .prefetch_related('medias')
        )
    }
    return [par_id[i] for i in ids if i in par_id], encoder_curseur(bucket, avant), a_suivant, etat_zone
