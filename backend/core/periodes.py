"""Bornes de jour / de mois (heure locale) pour filtrer des DateTimeField.

À utiliser à la place de `champ__date`, `champ__month`, `champ__year` : avec
USE_TZ, Django les traduit en CONVERT_TZ(...), qui renvoie NULL sur un MySQL
sans tables de fuseaux horaires (cas de la prod cPanel). Ces filtres-là
renvoyaient donc silencieusement 0 en prod, alors qu'ils passaient sous
SQLite. Un intervalle `champ__gte=debut, champ__lt=fin` n'a pas ce problème.
"""
from datetime import date, datetime, time, timedelta

from django.utils import timezone


def debut_jour(jour: date) -> datetime:
    """Minuit (heure locale) du jour donné, en datetime « aware »."""
    return timezone.make_aware(datetime.combine(jour, time.min))


def bornes_jour(jour: date) -> tuple[datetime, datetime]:
    """[début, fin[ du jour donné."""
    return debut_jour(jour), debut_jour(jour + timedelta(days=1))


def bornes_mois(annee: int, mois: int) -> tuple[datetime, datetime]:
    """[début, fin[ du mois donné."""
    suivant = date(annee + 1, 1, 1) if mois == 12 else date(annee, mois + 1, 1)
    return debut_jour(date(annee, mois, 1)), debut_jour(suivant)


def mois_precedent(annee: int, mois: int, n: int = 1) -> tuple[int, int]:
    """(année, mois) situé n mois avant (annee, mois)."""
    total = annee * 12 + (mois - 1) - n
    return total // 12, total % 12 + 1
