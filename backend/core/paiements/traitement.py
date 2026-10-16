"""Application d'un résultat de paiement, quel que soit l'agrégateur.

La logique métier (verrous de ligne, contrôle du montant, idempotence,
double paiement, confirmation des commandes) reste celle, éprouvée, de
core/api_views.py : ce module l'aiguille simplement selon la référence.
"""
import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from .base import COMPLETE, ECHOUEE, REMBOURSEE
from .registre import adaptateur

logger = logging.getLogger(__name__)


def appliquer(evenement, agregateur_code):
    """Applique un EvenementPaiement. Renvoie la réponse HTTP du traitement."""
    from core import api_views as av

    refus = _controle_montant_devise(evenement, agregateur_code)
    if refus is not None:
        return refus
    ref = evenement.reference
    if ref.startswith('RESA-'):
        reponse = av._camerpay_notify_reservation(ref, evenement.statut, evenement.montant,
                                                  evenement.provider_reference)
    elif ref.startswith('EEUEZG-'):
        reponse = av._camerpay_notify_groupe(ref, evenement.statut, evenement.montant, evenement.provider_reference)
    else:
        with transaction.atomic():
            reponse = av._camerpay_notify_commande(ref, evenement.statut, evenement.montant, evenement.provider_reference)
    if reponse.status_code < 300:
        _maj_journal(evenement, agregateur_code)
    return reponse


def _controle_montant_devise(evenement, agregateur_code):
    """Un paiement « réussi » doit porter le montant et la devise lancés (journal
    des tentatives) : un montant illisible ou différent, une autre devise, et
    rien n'est confirmé. None si tout concorde (ou rien à comparer)."""
    from django.http import HttpResponse
    from core.models import TentativePaiement
    from . import alertes
    if evenement.statut != COMPLETE or (evenement.montant in (None, '') and not evenement.devise):
        return None
    qs = TentativePaiement.objects.filter(reference=evenement.reference, agregateur=agregateur_code,
                                          sens='encaissement').exclude(statut='echec_lancement')
    if evenement.provider_reference:
        qs = qs.filter(provider_reference=evenement.provider_reference) or qs
    tentative = qs.order_by('-created_at').first()
    probleme = ''
    if evenement.montant not in (None, ''):
        try:
            montant = int(float(evenement.montant))
        except (TypeError, ValueError):
            probleme = f'montant illisible ({evenement.montant!r})'
        else:
            if tentative and montant != int(tentative.montant):
                probleme = f'montant reçu {montant}, attendu {int(tentative.montant)}'
    if not probleme and tentative and evenement.devise and evenement.devise.upper() != tentative.devise.upper():
        probleme = f'devise reçue {evenement.devise}, attendue {tentative.devise}'
    if not probleme:
        return None
    logger.error('Paiement %s via %s refusé : %s.', evenement.reference, agregateur_code, probleme)
    alertes.alerter(
        titre=f'Paiement incohérent refusé — {evenement.reference}',
        message="L'agrégateur annonce un paiement réussi qui ne correspond pas à la demande : rien n'a été confirmé. "
                "Vérifiez la transaction dans son tableau de bord.",
        niveau='critique',
        details={'reference': evenement.reference, 'agregateur': agregateur_code,
                 'provider_reference': evenement.provider_reference, 'probleme': probleme},
        cle_anti_rafale=f'paiement-incoherent:{evenement.reference}',
    )
    return HttpResponse('Montant ou devise incohérent', status=400)


def _maj_journal(evenement, agregateur_code):
    """Reporte le statut final sur la tentative correspondante (statistiques)."""
    if evenement.statut not in (COMPLETE, ECHOUEE, REMBOURSEE):
        return
    from core.models import TentativePaiement
    try:
        qs = TentativePaiement.objects.filter(reference=evenement.reference, agregateur=agregateur_code)
        if evenement.provider_reference:
            exacte = qs.filter(provider_reference=evenement.provider_reference)
            qs = exacte if exacte.exists() else qs
        qs.exclude(statut='echec_lancement').update(statut=evenement.statut, updated_at=timezone.now())
    except Exception:
        logger.exception('Paiement : mise à jour du journal impossible (%s)', evenement.reference)


def paiement_annulable(agregateur_code, provider_reference):
    """(annulable, message) — même règle que pour CamerPay : on n'annule une
    commande dont le paiement a été lancé que si l'agrégateur confirme
    EXPLICITEMENT l'échec (Mobile Money est asynchrone : le client peut
    valider son code bien après avoir fermé la page)."""
    if not provider_reference:
        return True, ''
    code = agregateur_code or 'camerpay'  # paiements antérieurs : CamerPay
    if code == 'camerpay':
        from core import camerpay
        return camerpay.paiement_annulable(provider_reference)
    ad = adaptateur(code)
    evenement = ad.verifier(provider_reference) if ad else None
    if evenement and evenement.statut == ECHOUEE:
        return True, ''
    if evenement and evenement.statut in (COMPLETE, REMBOURSEE):
        return False, 'Paiement déjà reçu — votre commande va être confirmée.'
    return False, (
        "Paiement en cours de validation par l'opérateur. Si vous l'avez validé "
        "sur votre téléphone, la commande sera confirmée automatiquement ; sinon "
        "réessayez d'annuler dans quelques minutes."
    )


INTERVALLE_VERIF_DIRECTE = 10  # secondes, par référence
FENETRE_VERIF_DIRECTE = timedelta(hours=2)


def verifier_en_direct(reference):
    """Appelée quand l'app interroge une commande dont le paiement est en
    attente : on redemande le statut à l'agrégateur sans attendre son webhook
    (retardé, perdu, ou envoyé à un autre serveur). Bornée à un appel toutes
    les 10 s par référence, quel que soit le nombre d'écrans qui interrogent."""
    from django.core.cache import cache
    from core.models import TentativePaiement
    if not reference or not cache.add(f'paiement:verif-directe:{reference}', 1, INTERVALLE_VERIF_DIRECTE):
        return None
    tentative = (TentativePaiement.objects
                 .filter(reference=reference, statut='en_attente', created_at__gte=timezone.now() - FENETRE_VERIF_DIRECTE)
                 .exclude(provider_reference='').first())
    if not tentative:
        return None
    try:
        return verifier_tentative(tentative)
    except Exception:
        logger.exception('Paiement : vérification directe impossible (%s)', reference)
        return None


def verifier_tentative(tentative):
    """Interroge l'agrégateur pour une tentative en attente et applique le
    résultat s'il est définitif (filet de sécurité si un webhook se perd).
    Renvoie le statut obtenu (ou None)."""
    ad = adaptateur(tentative.agregateur)
    if not ad or not ad.implemente:
        return None
    try:
        evenement = ad.verifier(tentative.provider_reference, tentative.reference)
    except Exception:
        logger.exception('Paiement : vérification impossible (%s)', tentative.reference)
        evenement = None
    tentative.derniere_verification = timezone.now()
    tentative.save(update_fields=['derniere_verification'])
    if not evenement or evenement.statut is None:
        return None
    evenement.reference = evenement.reference or tentative.reference
    if not evenement.montant:
        evenement.montant = str(int(tentative.montant))
    appliquer(evenement, tentative.agregateur)
    return evenement.statut
