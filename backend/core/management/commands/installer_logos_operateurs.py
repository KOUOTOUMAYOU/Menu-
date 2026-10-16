"""Installe les logos fournis (core/donnees/logos_operateurs) sur les opérateurs
Mobile Money qui n'en ont pas encore. --remplacer : écrase aussi les logos existants.

    python manage.py installer_logos_operateurs"""
from django.core.management.base import BaseCommand

from core.models import Operateur
from core.paiements.logos import installer_logos


class Command(BaseCommand):
    help = 'Installe les logos des opérateurs Mobile Money fournis avec l’application.'

    def add_arguments(self, parser):
        parser.add_argument('--remplacer', action='store_true', help='Écrase aussi les logos déjà présents.')

    def handle(self, *args, **options):
        faits = installer_logos(Operateur, remplacer=options['remplacer'])
        self.stdout.write(self.style.SUCCESS(f'{len(faits)} logo(s) installé(s) : {", ".join(faits) or "aucun"}'))
