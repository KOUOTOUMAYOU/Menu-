"""Logos des opérateurs Mobile Money fournis avec l'application
(core/donnees/logos_operateurs/<code>.png, sources dans SOURCES.md)."""
from pathlib import Path

DOSSIER = Path(__file__).resolve().parent.parent / 'donnees' / 'logos_operateurs'


def logos_disponibles():
    return {f.stem: f for f in sorted(DOSSIER.glob('*.png'))}


def installer_logos(modele_operateur, remplacer=False):
    """Pose le logo fourni sur chaque opérateur qui n'en a pas (ou sur tous
    si `remplacer`). Un logo envoyé par l'admin n'est jamais écrasé par défaut.
    Renvoie la liste des codes mis à jour."""
    from django.core.files import File
    logos = logos_disponibles()
    faits = []
    for op in modele_operateur.objects.filter(code__in=logos):
        if op.logo and not remplacer:
            continue
        with open(logos[op.code], 'rb') as fichier:
            op.logo.save(f'{op.code}.png', File(fichier), save=True)
        faits.append(op.code)
    return faits
