# ═══════════════════════════════════════════════════════════
#  Décaissement (payout / cashout) — versement vers un bénéficiaire
#  Utilisé pour les RETRAITS de fonds des restaurants.
#
#  Via CamerPay POST /payouts/batch (un seul bénéficiaire par appel ici).
#  ⚠️ La doc CamerPay mentionne un « workflow d'approbation admin » côté
#  plateforme pour les batches de versement : un HTTP 2xx signifie que la
#  demande a été ACCEPTÉE, pas que l'argent est déjà versé. On ne marque donc
#  jamais un retrait « payé » sur cette seule base — voir _map_response.
#
#  Tant que settings.CAMERPAY_PAYOUT_ENABLED est False → ManualPayoutProvider
#  (la demande est approuvée mais le versement se fait à la main).
# ═══════════════════════════════════════════════════════════

from dataclasses import dataclass, field

from django.conf import settings
from django.utils import timezone

from .camerpay import initier_payout_batch

# Correspondance mode de paiement interne → opérateur attendu par CamerPay
# (mêmes valeurs que payment_method sur /payment/initiate).
OPERATEUR_CAMERPAY = {
    'mtn_money':    'mtn_momo',
    'orange_money': 'orange_money',
}


@dataclass
class PayoutResult:
    """Résultat normalisé d'une tentative de décaissement."""
    success: bool                 # l'opération a-t-elle été acceptée sans erreur
    status: str                   # 'paye' | 'en_attente' | 'echec'
    reference: str = ''           # identifiant du versement (côté fournisseur ou interne)
    message: str = ''
    raw: dict = field(default_factory=dict)


class PayoutProvider:
    """Interface d'un fournisseur de décaissement."""
    def send(self, *, phone, amount, operator='', reference='', reason=''):
        raise NotImplementedError


class ManualPayoutProvider(PayoutProvider):
    """Aucun versement automatique : à traiter manuellement (mode par défaut)."""
    def send(self, *, phone, amount, operator='', reference='', reason=''):
        return PayoutResult(
            success=True,
            status='en_attente',
            reference=reference,
            message="Décaissement automatique désactivé — à verser manuellement.",
        )


class CamerPayPayoutProvider(PayoutProvider):
    """Décaissement via l'API CamerPay (POST /payouts/batch, 1 bénéficiaire)."""

    def send(self, *, phone, amount, operator='', reference='', reason=''):
        data, error = initier_payout_batch(
            reference=reference,
            beneficiaries=[{'phone': phone, 'amount': amount, 'name': reason, 'operator': operator}],
        )
        if error:
            return PayoutResult(success=False, status='echec', reference=reference, message=error)
        return self._map_response(data, reference)

    @staticmethod
    def _map_response(data, reference):
        # Le batch a été accepté par l'API : il attend l'approbation admin côté
        # CamerPay avant versement effectif (workflow non documenté publiquement
        # au-delà de cette mention). On reste donc prudent : 'en_attente' plutôt
        # que 'paye', même en cas de succès HTTP. À affiner dès confirmation du
        # format exact des statuts de batch (dashboard CamerPay / webhook payout).
        ref = data.get('batch_id') or data.get('reference') or reference
        return PayoutResult(True, 'en_attente', str(ref), 'Versement soumis à CamerPay — en attente de traitement.', data)


def get_payout_provider():
    """Retourne le provider actif selon la configuration."""
    if getattr(settings, 'CAMERPAY_PAYOUT_ENABLED', False):
        return CamerPayPayoutProvider()
    return ManualPayoutProvider()


MESSAGES_VERSEMENT = {
    'en_cours': 'Versement envoyé via {nom} — confirmation automatique à venir.',
    'incertain': ("Réponse de {nom} non reçue : vérification automatique en cours. "
                  "Ne relancez pas avant le résultat (risque de double versement)."),
}


def verser_par_agregateur(*, objet, reference, montant, pays_code, ville, mode, telephone, beneficiaire, motif,
                          operateur=''):
    """Versement via les routes « retrait » de l'admin. Renvoie (PayoutResult,
    code agrégateur) ou (None, None) si aucune route : ancien fonctionnement."""
    from .paiements import routeur, versements
    from .paiements.base import ECHEC, VERSE
    from .paiements.registre import adaptateur
    operateur = operateur or routeur.OPERATEUR_PAR_MODE.get(mode, mode)
    resultat, code = versements.verser(
        objet=objet, reference=reference, montant=montant, pays_code=pays_code, ville=ville,
        operateur=operateur, telephone=telephone, beneficiaire=beneficiaire, motif=motif,
    )
    if resultat is None:
        return None, None
    nom = adaptateur(code).nom if code else 'l’agrégateur'
    ref = resultat.provider_reference or reference
    if resultat.statut == VERSE:
        return PayoutResult(True, 'paye', ref, f'Versé via {nom}.'), code
    if resultat.statut == ECHEC:
        return PayoutResult(False, 'echec', ref, resultat.erreur or 'Versement refusé.'), code
    return PayoutResult(True, 'en_attente', ref, MESSAGES_VERSEMENT[resultat.statut].format(nom=nom)), code


def executer_retrait(retrait):
    """Déclenche le versement d'une demande de retrait et met à jour son statut.

    - Décaissement activé  → tente l'envoi via CamerPay (soumis / échec).
    - Décaissement désactivé → marque « approuvé » (à verser manuellement).
    Retourne le PayoutResult.
    """
    if not retrait.restaurant.is_verified:
        # Aucun versement avant vérification KYC du restaurant, quel que soit
        # le provider — un compte non vérifié peut avoir été créé avec un
        # numéro mobile money arbitraire (voir permissions.py::EstRestaurant,
        # aucun contrôle d'identité à l'inscription).
        return PayoutResult(
            success=False, status='echec',
            message="Restaurant non vérifié — validez son identité avant tout versement.",
        )

    from .paiements.routeur import lieu_du_restaurant
    pays_code, ville = lieu_du_restaurant(retrait.restaurant)
    reference = f'PAYOUT-{retrait.pk}'
    statut_avant = retrait.statut
    if retrait.mode_paiement == 'carte':
        # Virement bancaire : aucun agrégateur ne le gère, jamais d'envoi automatique
        # (un numéro de compte bancaire n'est pas un numéro Mobile Money).
        result, code = PayoutResult(True, 'en_attente', reference,
                                    'Virement bancaire — à effectuer à la main, puis marquer « payé ».'), None
    else:
        result, code = verser_par_agregateur(
            objet='retrait_restaurant', reference=reference, montant=int(retrait.montant),
            pays_code=pays_code, ville=ville, mode=retrait.mode_paiement, operateur=retrait.operateur,
            telephone=retrait.numero_compte, beneficiaire=retrait.restaurant.nom, motif=f'Retrait MENU #{retrait.pk}',
        )
    if result is None:
        # Aucune route de retrait utilisable : décaissement historique. CamerPay
        # ne couvre que le Cameroun (MTN / Orange) ; ailleurs, versement manuel.
        provider = get_payout_provider()
        operateur = OPERATEUR_CAMERPAY.get(retrait.mode_paiement, '')
        if pays_code != 'CM' or not operateur:
            provider = ManualPayoutProvider()
        result = provider.send(
            phone=retrait.numero_compte,
            amount=int(retrait.montant),
            operator=operateur,
            reference=retrait.payout_reference or reference,
            reason=f'Retrait restaurant #{retrait.restaurant_id}',
        )
    _enregistrer_resultat(retrait, result, code or '', reference, statut_avant)
    return result


def _enregistrer_resultat(retrait, result, code, reference, statut_avant):
    """Reporte le résultat sur le retrait. Le webhook de l'agrégateur peut avoir
    tranché PENDANT l'appel (versement instantané) : son statut fait alors foi,
    on ne l'écrase pas avec celui, plus ancien, de la réponse."""
    from django.db import transaction
    from .models import RetraitFonds
    with transaction.atomic():
        actuel = RetraitFonds.objects.select_for_update().get(pk=retrait.pk)
        retrait.agregateur = code
        retrait.payout_reference = result.reference or reference
        champs = ['payout_reference', 'agregateur']
        if actuel.statut != statut_avant:
            retrait.statut, retrait.processed_at = actuel.statut, actuel.processed_at
            retrait.payout_message = actuel.payout_message
        else:
            retrait.payout_message = (result.message or '')[:250]
            champs += ['statut', 'processed_at', 'payout_message']
            if result.status == 'paye':
                retrait.statut = 'paye'
                retrait.processed_at = timezone.now()
            elif result.status == 'en_attente':
                # Versement en cours (auto) OU à faire à la main (manuel) → « approuvé »
                retrait.statut = 'approuve'
            # 'echec' → on laisse le statut inchangé pour permettre une nouvelle tentative
        retrait.save(update_fields=champs)
