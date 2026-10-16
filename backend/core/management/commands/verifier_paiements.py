"""Filet de sécurité des paiements : interroge les agrégateurs pour les
paiements — et les VERSEMENTS aux restaurants / livreurs — restés « en
attente » (webhook perdu, retard réseau, réponse jamais reçue) et applique
le résultat définitif. À lancer toutes les 5 minutes (cron / planificateur) :

    python manage.py verifier_paiements

Sans effet sur un paiement déjà confirmé (le traitement est idempotent)."""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from core.models import TentativePaiement
from core.paiements import alertes
from core.paiements.traitement import verifier_tentative
from core.paiements.versements import agregateurs_sans_verification, verifier_tentative_versement

AGE_MINIMUM = timedelta(minutes=3)      # laisse au webhook le temps d'arriver
AGE_MAXIMUM = timedelta(hours=48)       # au-delà, l'opérateur a abandonné
INTERVALLE = timedelta(minutes=2)       # pas plus d'une vérification toutes les 2 min par paiement
SEUIL_ALERTE = timedelta(minutes=45)    # paiement bloqué : alerte admin
LOT_MAX = 200


class Command(BaseCommand):
    help = 'Revérifie auprès des agrégateurs les paiements restés en attente.'

    def handle(self, *args, **options):
        maintenant = timezone.now()
        en_attente = (
            TentativePaiement.objects
            .filter(statut='en_attente', created_at__lte=maintenant - AGE_MINIMUM,
                    created_at__gte=maintenant - AGE_MAXIMUM)
            .filter(Q(derniere_verification__isnull=True) | Q(derniere_verification__lte=maintenant - INTERVALLE))
            .order_by('created_at')
        )
        # Versements : même sans référence agrégateur (réponse perdue), on
        # retrouve le versement par notre identifiant externe.
        versements = {'verifies': 0, 'verses': 0, 'echoues': 0}
        manuels = agregateurs_sans_verification()
        for tentative in en_attente.filter(sens='retrait').exclude(agregateur__in=manuels)[:LOT_MAX]:
            statut = verifier_tentative_versement(tentative)
            versements['verifies'] += 1
            versements['verses'] += statut == 'paye'
            versements['echoues'] += statut == 'echec'

        a_verifier = en_attente.filter(sens='encaissement').exclude(provider_reference='')[:LOT_MAX]
        bilan = {'verifies': 0, 'confirmes': 0, 'echoues': 0}
        for tentative in a_verifier:
            statut = verifier_tentative(tentative)
            bilan['verifies'] += 1
            if statut == 'complete':
                bilan['confirmes'] += 1
            elif statut in ('echouee', 'remboursee'):
                bilan['echoues'] += 1

        retraits_anciens = TentativePaiement.objects.filter(
            sens='retrait', statut='en_attente', created_at__lte=maintenant - SEUIL_ALERTE,
            created_at__gte=maintenant - AGE_MAXIMUM,
        )
        versements_bloques = retraits_anciens.exclude(agregateur__in=manuels).count()
        a_confirmer = retraits_anciens.filter(agregateur__in=manuels).count()
        if a_confirmer:
            alertes.alerter(
                titre=f'{a_confirmer} versement(s) à confirmer à la main',
                message=("Ces versements passent par un agrégateur sans suivi automatique (CamerPay). "
                         "Vérifiez-les dans son tableau de bord, puis marquez le retrait « payé »."),
                niveau='avertissement', details={'versements_a_confirmer': a_confirmer},
                cle_anti_rafale='versements-a-confirmer',
            )
        if versements_bloques:
            alertes.alerter(
                titre=f'{versements_bloques} versement(s) sans résultat depuis plus de 45 min',
                message="Restaurants / livreurs : l'agrégateur n'a pas confirmé ces versements. Vérifiez son tableau de bord avant toute relance.",
                niveau='critique', details={'versements_bloques': versements_bloques},
                cle_anti_rafale='versements-bloques',
            )

        bloques = TentativePaiement.objects.filter(
            sens='encaissement', statut='en_attente', created_at__lte=maintenant - SEUIL_ALERTE,
            created_at__gte=maintenant - AGE_MAXIMUM,
        ).exclude(provider_reference='').count()
        if bloques:
            alertes.alerter(
                titre=f'{bloques} paiement(s) en attente depuis plus de 45 min',
                message="Ni webhook ni vérification n'ont donné de résultat définitif. Vérifiez le tableau de bord de l'agrégateur concerné.",
                niveau='avertissement', details={'paiements_bloques': bloques},
                cle_anti_rafale='paiements-bloques',
            )
        self.stdout.write(self.style.SUCCESS(
            f"Encaissements : {bilan['verifies']} vérifié(s) · {bilan['confirmes']} confirmé(s) · "
            f"{bilan['echoues']} échoué(s) · {bloques} bloqué(s) — Versements : {versements['verifies']} vérifié(s) · "
            f"{versements['verses']} versé(s) · {versements['echoues']} échoué(s) · {versements_bloques} bloqué(s)"
        ))
