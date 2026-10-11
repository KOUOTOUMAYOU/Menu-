"""Ciblage géographique côté admin (pays, villes, zones, cercle), partagé
par les bannières et les formulaires de collecte.

Gabarit : templates/admin_panel/_ciblage.html — script : static/js/ciblage_form.js.
"""

from django.conf import settings

from .models import RestaurantProfile, User, ZoneCiblage
from .models_bannieres import normaliser_ville
from .pays import PAYS, PAYS_NOMS, drapeau

RAYON_MAX_KM = 500


def coord(valeur, borne):
    """Coordonnée ou rayon saisi → float dans [-borne, borne], sinon None."""
    try:
        v = float(str(valeur).replace(',', '.'))
    except (TypeError, ValueError):
        return None
    return v if -borne <= v <= borne else None


def appliquer_ciblage(obj, donnees):
    """Renseigne cible_pays, cible_villes et cercle_* depuis le POST.
    Les zones (M2M) se posent après la sauvegarde : cf. enregistrer_zones."""
    obj.cible_pays = sorted({c for c in donnees.getlist('cible_pays') if c in PAYS_NOMS})
    villes, vues = [], set()
    for v in donnees.getlist('cible_villes'):
        v = ' '.join(v.split())[:100]
        if v and normaliser_ville(v) not in vues:
            vues.add(normaliser_ville(v))
            villes.append(v)
    obj.cible_villes = villes
    lat = coord(donnees.get('cercle_lat'), 90)
    lon = coord(donnees.get('cercle_lon'), 180)
    rayon = coord(donnees.get('cercle_rayon_km'), RAYON_MAX_KM)
    if lat is not None and lon is not None and rayon and rayon > 0:
        obj.cercle_lat, obj.cercle_lon, obj.cercle_rayon_km = lat, lon, rayon
    else:
        obj.cercle_lat = obj.cercle_lon = obj.cercle_rayon_km = None
    return obj


def enregistrer_zones(obj, donnees):
    obj.cible_zones.set(ZoneCiblage.objects.filter(pk__in=donnees.getlist('cible_zones')))


def resume_ciblage(obj):
    """Libellés courts pour les listes admin."""
    resume = [f'{drapeau(c)} {PAYS_NOMS.get(c, c)}' for c in obj.cible_pays]
    resume += [f'📍 {v}' for v in obj.cible_villes]
    resume += [f'◎ {z.nom}' for z in obj.cible_zones.all()]
    if obj.a_un_cercle:
        resume.append(f'◯ Cercle {obj.cercle_rayon_km:g} km')
    return resume


def contexte_ciblage(obj):
    """Variables attendues par le gabarit _ciblage.html (`cible` = l'objet ciblé)."""
    # Villes déjà connues (restaurants + clients) : suggestions de saisie
    villes_connues = sorted(
        {v.strip() for v in RestaurantProfile.objects.values_list('ville', flat=True) if v and v.strip()}
        | {v.strip() for v in User.objects.exclude(ville='').values_list('ville', flat=True) if v.strip()},
        key=str.lower,
    )
    pays_coches = set(obj.cible_pays) if obj else set()
    zones_cochees = set(obj.cible_zones.values_list('pk', flat=True)) if obj and obj.pk else set()
    return {
        'cible': obj,
        'pays': [
            {'code': c, 'nom': n, 'drapeau': drapeau(c), 'coche': c in pays_coches}
            for c, n in PAYS
        ],
        'villes_connues': villes_connues,
        'zones': [
            {'zone': z, 'cochee': z.pk in zones_cochees} for z in ZoneCiblage.objects.all()
        ],
        'carto_api_key': settings.CARTO_API_KEY,
    }
