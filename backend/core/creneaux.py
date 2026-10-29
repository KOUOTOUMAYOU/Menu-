"""Créneaux de livraison : quand un restaurant / un plat peut être livré.

Règles (voir models_creneaux.py pour la donnée) :
  · restaurant sans créneau → livrable à toute heure (comportement historique) ;
  · plat sans créneau → suit son restaurant ; plat avec créneaux → intersection
    des siens et de ceux du restaurant ;
  · plusieurs plats d'une même commande → intersection de tous ;
  · heures évaluées dans le fuseau du PAYS du restaurant, pas celui du serveur.

Représentation interne : un horaire est soit None (« toute heure »), soit une
liste triée d'intervalles [début, fin) en minutes depuis lundi 00:00
(0 ≤ début < fin ≤ SEMAINE). Un créneau qui passe minuit dimanche est coupé en
deux. Ça rend l'intersection, le test d'un instant et le calcul des heures
proposées triviaux, sans cas particulier pour minuit.

Commande programmée (Commande.livraison_prevue_le) : heure choisie par le
client, au moins `temps_livraison_moyen` minutes après maintenant, au plus
HORIZON_JOURS jours plus tard, et dans l'horaire de la commande.
"""

from datetime import datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime

JOUR = 24 * 60
SEMAINE = 7 * JOUR
HORIZON_JOURS = 7
PAS_MINUTES = 15

NOMS_JOURS = ['Lundi', 'Mardi', 'Mercredi', 'Jeudi', 'Vendredi', 'Samedi', 'Dimanche']

# Pays ouverts ou prévus (même périmètre que core/devises.py). Un pays absent
# retombe sur le fuseau du serveur (settings.TIME_ZONE, Douala).
FUSEAU_PAR_PAYS = {
    'CM': 'Africa/Douala', 'CF': 'Africa/Bangui', 'TD': 'Africa/Ndjamena', 'CG': 'Africa/Brazzaville',
    'GQ': 'Africa/Malabo', 'GA': 'Africa/Libreville',
    'BJ': 'Africa/Porto-Novo', 'BF': 'Africa/Ouagadougou', 'CI': 'Africa/Abidjan', 'GW': 'Africa/Bissau',
    'ML': 'Africa/Bamako', 'NE': 'Africa/Niamey', 'SN': 'Africa/Dakar', 'TG': 'Africa/Lome',
    'CD': 'Africa/Kinshasa', 'GN': 'Africa/Conakry', 'GH': 'Africa/Accra', 'NG': 'Africa/Lagos',
    'KE': 'Africa/Nairobi', 'RW': 'Africa/Kigali', 'UG': 'Africa/Kampala', 'TZ': 'Africa/Dar_es_Salaam',
    'ZM': 'Africa/Lusaka', 'MW': 'Africa/Blantyre', 'SL': 'Africa/Freetown',
}


class HeureInvalide(Exception):
    """Heure programmée refusée. `motif` : code stable pour l'app."""
    def __init__(self, motif, message):
        super().__init__(message)
        self.motif = motif
        self.message = message


# ── Fuseau ──────────────────────────────────────────────────

def fuseau(restaurant):
    return _fuseau_du_pays(getattr(restaurant, 'pays', '') or '')


@lru_cache(maxsize=256)
def _fuseau_du_pays(pays):
    # Mis en cache : appelé pour chaque plat d'une liste sérialisée.
    from core.paiements.routeur import pays_code_de
    return ZoneInfo(FUSEAU_PAR_PAYS.get(pays_code_de(pays), settings.TIME_ZONE))


def decalage_minutes(restaurant, instant=None):
    """Décalage UTC du restaurant en minutes (ex. Douala → 60). Envoyé à l'app,
    qui évalue l'horaire en direct sans dépendre du fuseau du téléphone."""
    instant = instant or timezone.now()
    return int(instant.astimezone(fuseau(restaurant)).utcoffset().total_seconds() // 60)


# ── Horaires (listes d'intervalles hebdomadaires) ───────────

def _minutes(t):
    return t.hour * 60 + t.minute


def _fusionner(intervalles):
    resultat = []
    for debut, fin in sorted(intervalles):
        if resultat and debut <= resultat[-1][1]:
            resultat[-1][1] = max(resultat[-1][1], fin)
        else:
            resultat.append([debut, fin])
    return [tuple(i) for i in resultat]


def horaire_de(creneaux):
    """Créneaux (objets ou dicts jour/debut/fin) → horaire, ou None si aucun."""
    intervalles = []
    for c in creneaux:
        jour, debut, fin = (c['jour'], c['debut'], c['fin']) if isinstance(c, dict) else (c.jour, c.debut, c.fin)
        d = jour * JOUR + _minutes(debut)
        duree = (_minutes(fin) - _minutes(debut)) % JOUR or JOUR
        f = d + duree
        if f <= SEMAINE:
            intervalles.append((d, f))
        else:  # dimanche soir → lundi matin
            intervalles += [(d, SEMAINE), (0, f - SEMAINE)]
    return _fusionner(intervalles) if intervalles else None


def intersection(a, b):
    """Intersection de deux horaires (None = toute heure)."""
    if a is None:
        return b
    if b is None:
        return a
    resultat, i, j = [], 0, 0
    while i < len(a) and j < len(b):
        debut, fin = max(a[i][0], b[j][0]), min(a[i][1], b[j][1])
        if debut < fin:
            resultat.append((debut, fin))
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return resultat


def _creneaux(obj):
    # .all() profite d'un prefetch_related('creneaux') posé par l'appelant.
    return list(obj.creneaux.all()) if obj is not None and obj.pk else []


def horaire_restaurant(restaurant):
    return horaire_de(_creneaux(restaurant))


def horaire_plats(restaurant, plats):
    """Horaire effectif d'un ensemble de plats d'un restaurant."""
    horaire = horaire_restaurant(restaurant)
    for plat in plats:
        propre = horaire_de(_creneaux(plat))
        if propre is not None:
            horaire = intersection(horaire, propre)
    return horaire


def contient(horaire, minute):
    return horaire is None or any(d <= minute < f for d, f in horaire)


def _minute_semaine(local):
    return local.weekday() * JOUR + local.hour * 60 + local.minute


# ── Évaluation à un instant ─────────────────────────────────

def livrable_a(restaurant, horaire, instant=None):
    instant = instant or timezone.now()
    return contient(horaire, _minute_semaine(instant.astimezone(fuseau(restaurant))))


def heures_proposees(restaurant, horaire, maintenant=None):
    """Heures programmables (datetimes aware, fuseau du restaurant), par pas
    de PAS_MINUTES, de maintenant + délai de préparation jusqu'à l'horizon."""
    maintenant = (maintenant or timezone.now()).astimezone(fuseau(restaurant))
    delai = int(getattr(restaurant, 'temps_livraison_moyen', 0) or 0)
    depart = (maintenant + timedelta(minutes=delai)).replace(second=0, microsecond=0)
    reste = depart.minute % PAS_MINUTES
    if reste:
        depart += timedelta(minutes=PAS_MINUTES - reste)
    limite = maintenant + timedelta(days=HORIZON_JOURS)
    heures, courant = [], depart
    while courant <= limite:
        if contient(horaire, _minute_semaine(courant)):
            heures.append(courant)
        courant += timedelta(minutes=PAS_MINUTES)
    return heures


def prochain_creneau(restaurant, horaire, maintenant=None):
    """Premier instant livrable à partir de maintenant (maintenant lui-même si
    on est dans un créneau), dans l'horizon ; None si aucun."""
    maintenant = (maintenant or timezone.now()).astimezone(fuseau(restaurant))
    if contient(horaire, _minute_semaine(maintenant)):
        return maintenant
    if not horaire:
        return None
    m = _minute_semaine(maintenant)
    # Début de créneau le plus proche, en tournant sur la semaine.
    attente = min((d - m) % SEMAINE for d, _f in horaire)
    return (maintenant + timedelta(minutes=attente)).replace(second=0, microsecond=0)


def plages_par_jour(horaire):
    """Horaire → [{jour, debut 'HH:MM', fin 'HH:MM'}] pour l'affichage (app,
    espace restaurant). Une plage qui passe minuit garde `fin` < `debut`.
    None (toute heure) → None."""
    if horaire is None:
        return None
    # Recoller le lundi 00:00 qui prolonge un dimanche soir.
    intervalles = list(horaire)
    if len(intervalles) > 1 and intervalles[0][0] == 0 and intervalles[-1][1] == SEMAINE:
        premier = intervalles.pop(0)
        intervalles[-1] = (intervalles[-1][0], SEMAINE + premier[1])

    def hhmm(m):
        m %= JOUR
        return f"{m // 60:02d}:{m % 60:02d}"

    plages = []
    for debut, fin in intervalles:
        while debut < fin:
            # Moins de 24 h : une seule plage (qui peut passer minuit). Sinon
            # on coupe à minuit, puis par journées entières (debut == fin).
            if fin - debut < JOUR:
                bout = fin
            elif debut % JOUR:
                bout = (debut // JOUR + 1) * JOUR
            else:
                bout = debut + JOUR
            plages.append({'jour': (debut // JOUR) % 7, 'debut': hhmm(debut), 'fin': hhmm(bout)})
            debut = bout
    return sorted(plages, key=lambda p: (p['jour'], p['debut']))


def resume(restaurant, horaire, maintenant=None):
    """Bloc envoyé à l'app : de quoi afficher les horaires et les évaluer en
    direct (`decalage_minutes`), plus un état calculé à l'instant de la
    réponse (pratique pour les écrans qui ne recalculent pas)."""
    maintenant = maintenant or timezone.now()
    prochain = prochain_creneau(restaurant, horaire, maintenant)
    return {
        'toute_heure': horaire is None,
        'plages': plages_par_jour(horaire),
        'decalage_minutes': decalage_minutes(restaurant, maintenant),
        'livrable_maintenant': livrable_a(restaurant, horaire, maintenant),
        'prochain_creneau': prochain.isoformat() if prochain else None,
    }


# ── Validation d'une heure programmée (checkout) ────────────

def lire_heure(valeur):
    """Valeur reçue de l'API → datetime aware, None (« dès que possible »), ou
    HeureInvalide si illisible."""
    if valeur in (None, ''):
        return None
    if isinstance(valeur, datetime):
        heure = valeur
    else:
        heure = parse_datetime(str(valeur))
        if heure is None:
            raise HeureInvalide('heure_invalide', "Heure de livraison illisible.")
    if timezone.is_naive(heure):
        raise HeureInvalide('heure_invalide', "Heure de livraison sans fuseau horaire.")
    return heure


def _libelle(restaurant, instant):
    local = instant.astimezone(fuseau(restaurant))
    aujourd_hui = timezone.now().astimezone(fuseau(restaurant)).date()
    if local.date() == aujourd_hui:
        jour = "aujourd'hui"
    elif local.date() == aujourd_hui + timedelta(days=1):
        jour = 'demain'
    else:
        jour = NOMS_JOURS[local.weekday()].lower()
    return f"{jour} à {local:%H:%M}"


def verifier(restaurant, plats, heure, maintenant=None):
    """Valide le moment de livraison d'une commande. `heure` : None (dès que
    possible) ou datetime aware. Lève HeureInvalide sinon ; renvoie l'heure
    (inchangée) si elle est acceptable."""
    maintenant = maintenant or timezone.now()
    horaire = horaire_plats(restaurant, plats)
    nom = restaurant.nom

    if heure is None:
        if livrable_a(restaurant, horaire, maintenant):
            return None
        prochain = prochain_creneau(restaurant, horaire, maintenant)
        if prochain is None:
            raise HeureInvalide('hors_creneau', f"{nom} ne livre pas ces plats ensemble cette semaine.")
        raise HeureInvalide(
            'hors_creneau',
            f"{nom} ne livre pas en ce moment (prochaine livraison {_libelle(restaurant, prochain)}). "
            "Programmez votre commande.",
        )

    delai = int(restaurant.temps_livraison_moyen or 0)
    # Une minute de tolérance : l'heure a été choisie quelques instants avant l'envoi.
    if heure < maintenant + timedelta(minutes=delai - 1):
        raise HeureInvalide('heure_invalide', f"{nom} a besoin d'au moins {delai} min : choisissez une heure plus tardive.")
    if heure > maintenant + timedelta(days=HORIZON_JOURS):
        raise HeureInvalide('heure_invalide', f"Programmation possible jusqu'à {HORIZON_JOURS} jours à l'avance.")
    if not livrable_a(restaurant, horaire, heure):
        raise HeureInvalide('hors_creneau', f"{nom} ne livre pas {_libelle(restaurant, heure)}.")
    return heure


# ── Formulaire web (espace restaurant, admin) ───────────────
# Le gabarit partials/creneaux_editeur.html envoie `creneaux_mode`
# (« toute_heure » / « horaires ») et des lignes parallèles
# creneau_jour[] / creneau_debut[] / creneau_fin[] (« HH:MM »).

def lire_formulaire(post):
    """→ (lignes, erreur). `lignes` : [] pour « toute heure », sinon une liste
    de dicts {jour, debut, fin} (time). `erreur` : texte à afficher, ou None."""
    from datetime import time as dtime
    if post.get('creneaux_mode') != 'horaires':
        return [], None
    lignes = []
    for jour, debut, fin in zip(post.getlist('creneau_jour'), post.getlist('creneau_debut'),
                                post.getlist('creneau_fin')):
        if not (debut or fin):
            continue
        try:
            jour = int(jour)
            h1, m1 = (int(x) for x in debut.split(':')[:2])
            h2, m2 = (int(x) for x in fin.split(':')[:2])
            if not 0 <= jour <= 6:
                raise ValueError
            lignes.append({'jour': jour, 'debut': dtime(h1, m1), 'fin': dtime(h2, m2)})
        except (TypeError, ValueError):
            return None, 'Créneau invalide : indiquez une heure de début et de fin pour chaque plage.'
    if not lignes:
        return None, 'Ajoutez au moins un créneau, ou choisissez « à toute heure ».'
    return lignes, None


def remplacer(cible, lignes):
    """Remplace les créneaux d'un restaurant ou d'un plat ([] = toute heure)."""
    from django.db import transaction
    from core.models import CreneauLivraison, Plat
    lien = {'plat': cible} if isinstance(cible, Plat) else {'restaurant': cible}
    with transaction.atomic():
        CreneauLivraison.objects.filter(**lien).delete()
        CreneauLivraison.objects.bulk_create([CreneauLivraison(**lien, **l) for l in lignes])


def contexte_formulaire(cible):
    """Contexte de partials/creneaux_editeur.html : les 7 jours avec leurs
    plages telles que saisies (non fusionnées)."""
    existants = _creneaux(cible)
    return {
        'creneaux_actifs': bool(existants),
        'creneaux_jours': [
            {'jour': i, 'nom': nom, 'plages': [
                {'debut': f"{c.debut:%H:%M}", 'fin': f"{c.fin:%H:%M}"} for c in existants if c.jour == i
            ]}
            for i, nom in enumerate(NOMS_JOURS)
        ],
    }


def libelle_programme(commande):
    """« Programmée pour aujourd'hui à 12:30 » (heure du restaurant), ou ''
    pour une commande « dès que possible »."""
    if not commande.livraison_prevue_le or not commande.restaurant:
        return ''
    quoi = 'Retrait' if commande.emporter else 'Livraison'
    return f"{quoi} programmée {_libelle(commande.restaurant, commande.livraison_prevue_le)}"


# ── Pool des livreurs indépendants ──────────────────────────
# Une commande programmée n'est offerte aux livreurs qu'à l'approche de son
# heure : avant, un livreur la prendrait des heures (ou des jours) trop tôt.
APPROCHE_POOL_MINUTES = 60


def q_pool_ouvert(maintenant=None):
    """Filtre Commande : « dès que possible », ou heure prévue assez proche."""
    from django.db.models import Q
    limite = (maintenant or timezone.now()) + timedelta(minutes=APPROCHE_POOL_MINUTES)
    return Q(livraison_prevue_le__isnull=True) | Q(livraison_prevue_le__lte=limite)


def pool_ouvert_a_partir_de(commande):
    """Instant à partir duquel la commande peut aller au pool (None = déjà)."""
    if not commande.livraison_prevue_le:
        return None
    ouverture = commande.livraison_prevue_le - timedelta(minutes=APPROCHE_POOL_MINUTES)
    return ouverture if ouverture > timezone.now() else None


def iso_restaurant(commande):
    """Heure programmée en ISO, à l'heure du restaurant (« …T12:30:00+00:00 »
    pour Dakar) : l'app l'affiche telle quelle, sans dépendre du téléphone."""
    if not commande.livraison_prevue_le:
        return None
    fuseau_resto = fuseau(commande.restaurant) if commande.restaurant else timezone.get_current_timezone()
    return commande.livraison_prevue_le.astimezone(fuseau_resto).isoformat()
