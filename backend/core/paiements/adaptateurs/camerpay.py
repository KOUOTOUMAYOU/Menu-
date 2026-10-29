"""Adaptateur CamerPay — enveloppe le client historique core/camerpay.py
(inchangé) dans le contrat commun. Flux « redirection » : pay_url affichée
dans le WebView ; résultat par webhook signé HMAC."""
import json
import logging
from datetime import timedelta

from django.conf import settings

from core import camerpay as api  # appels via le module : les tests peuvent le simuler
from ..base import (
    ECHEC, EN_COURS, INCERTAIN, VERSE,
    Adaptateur, DemandePaiement, DemandeVersement, EvenementPaiement, FLUX_REDIRECTION, NotificationVersement,
    ResultatLancement, ResultatVersement, WebhookInvalide,
)

logger = logging.getLogger(__name__)

# Opérateur interne → payment_method CamerPay
METHODE = {'mtn_momo': 'mtn_momo', 'orange_money': 'orange_money'}

# Messages d'erreur qui trahissent une panne de CamerPay (bascule utile)
SIGNES_DE_PANNE = ('contacter', 'illisible', 'non configuré', 'HTTP 5')


class CamerPay(Adaptateur):
    code = 'camerpay'
    nom = 'CamerPay'
    flux = FLUX_REDIRECTION
    couverture = {'CM': {'mtn_momo', 'orange_money'}}
    variables_env = ('CAMERPAY_TOKEN', 'CAMERPAY_CALLBACK_SECRET')

    def lancer(self, demande: DemandePaiement) -> ResultatLancement:
        uuid, url, erreur = api.initier_paiement(
            amount=demande.montant, merchant_invoice_id=demande.reference,
            payment_method=METHODE.get(demande.operateur, ''),
            customer_phone=demande.telephone, customer_email=demande.email,
            customer_name=demande.nom_client,
            callback_url=demande.url_notification, return_url=demande.url_retour,
        )
        if erreur:
            return ResultatLancement(
                ok=False, erreur=erreur,
                panne_agregateur=any(signe in erreur for signe in SIGNES_DE_PANNE),
            )
        return ResultatLancement(ok=True, provider_reference=uuid or '', payment_url=url or '', flux=FLUX_REDIRECTION)

    def lire_webhook(self, request) -> EvenementPaiement:
        # La doc CamerPay hésite entre form-urlencoded (`uuid`) et JSON
        # (`transaction_uuid`) : on accepte délibérément les deux.
        if 'application/json' in (request.content_type or ''):
            try:
                params = json.loads(request.body.decode('utf-8') or '{}')
            except (ValueError, UnicodeDecodeError):
                raise WebhookInvalide('JSON invalide', 400)
        else:
            params = request.POST

        def champ(*noms):
            for nom in noms:
                valeur = params.get(nom)
                if valeur not in (None, ''):
                    return str(valeur)
            return ''

        lot = champ('batch_uuid')
        if lot and not champ('invoice_id'):
            self._notification_versement(lot)

        uuid = champ('uuid', 'transaction_uuid')
        reference = champ('invoice_id')
        statut = champ('status')
        montant = champ('amount')
        signature = champ('signature') or request.headers.get('X-CamerPay-Signature', '')
        if not reference:
            raise WebhookInvalide('invoice_id manquant', 400)
        # Signature TOUJOURS vérifiée : sans elle, une référence devinable
        # suffirait à faire passer une commande pour payée.
        if not api.verifier_signature_webhook(uuid=uuid, invoice_id=reference, status=statut,
                                              amount=montant, signature=signature):
            raise WebhookInvalide('Signature invalide ou absente', 403)
        return EvenementPaiement(
            reference=reference, provider_reference=uuid,
            statut=api.STATUT_PAR_CAMERPAY.get(statut), montant=montant, brut=dict(params.items()),
        )

    def verifier(self, provider_reference, reference=''):
        if not provider_reference:
            return None
        statut, erreur = api.verifier_statut(provider_reference)
        if erreur or statut is None:
            return None
        return EvenementPaiement(reference=reference, provider_reference=provider_reference,
                                 statut=api.STATUT_PAR_CAMERPAY.get(statut), brut={'status': statut})

    # ─── Versements (POST /api/payouts/batch) ───
    # Chaque versement = un lot d'UNE ligne. CamerPay fait approuver le lot par
    # un administrateur avant de l'exécuter (SLA « < 4 h ouvrées ») : un lot
    # accepté reste EN_COURS jusqu'à ce que son statut relu tranche.
    versements_verifiables = True
    delai_versement_normal = timedelta(hours=6)  # approbation manuelle chez CamerPay

    @property
    def retraits(self):
        # Décaissement CamerPay seulement s'il a été explicitement activé
        return bool(getattr(settings, 'CAMERPAY_PAYOUT_ENABLED', False))

    def verser(self, demande: DemandeVersement) -> ResultatVersement:
        if demande.pays_code != 'CM' or demande.devise != 'XAF':
            return ResultatVersement(ECHEC, erreur='CamerPay ne verse qu’au Cameroun (XAF).')
        methode = METHODE.get(demande.operateur, '')
        if not methode:
            return ResultatVersement(ECHEC, erreur='CamerPay ne verse que vers MTN MoMo et Orange Money.')
        chiffres = api._format_phone(demande.telephone)[1:]
        if not (len(chiffres) == 12 and chiffres.startswith('237')):  # +237 suivi de 9 chiffres
            return ResultatVersement(ECHEC, erreur='Numéro Mobile Money du bénéficiaire invalide.', basculer=False)
        try:
            donnees = api.creer_lot_versement(
                reference=demande.reference_externe,
                label=demande.motif or demande.reference,
                callback_url=demande.url_notification,
                idempotency_key=demande.reference_externe,
                beneficiaries=[{'phone': demande.telephone, 'amount': int(demande.montant),
                                'name': demande.beneficiaire or demande.motif, 'operator': methode,
                                'reference': demande.reference_externe}],
            )
        except api.ErreurPayout as exc:
            if exc.envoye:
                return ResultatVersement(INCERTAIN, erreur=str(exc))
            return ResultatVersement(ECHEC, erreur=self._erreur_lisible(exc), basculer=self._basculer(exc))
        lot = api.uuid_du_lot(donnees)
        if not lot:
            # Accepté mais sans identifiant : impossible à suivre, jamais renvoyé ailleurs
            return ResultatVersement(INCERTAIN, erreur='CamerPay : lot accepté sans identifiant.', brut=donnees)
        return ResultatVersement(EN_COURS, provider_reference=lot, brut=donnees)

    @staticmethod
    def _erreur_lisible(exc):
        texte = str(exc)
        if any(signe in texte.lower() for signe in api.SIGNES_SOLDE_INSUFFISANT):
            return f'CamerPay : solde insuffisant pour ce versement ({texte}).'[:300]
        return f'CamerPay : {texte}'[:300]

    @staticmethod
    def _basculer(exc):
        """Un autre agrégateur pourrait-il réussir ? Non seulement si le numéro est faux."""
        texte = str(exc).lower()
        if any(signe in texte for signe in api.SIGNES_SOLDE_INSUFFISANT):
            return True
        return not (exc.http == 422 and any(signe in texte for signe in api.SIGNES_NUMERO_FAUX))

    def verifier_versement(self, tentative, demande=None):
        if not tentative.provider_reference:
            return None  # réponse perdue : aucun moyen de retrouver le lot, l'admin vérifie
        donnees, erreur = api.statut_payout_batch(tentative.provider_reference)
        if erreur or donnees is None:
            return None
        etat, motif = api.etat_ligne_versement(donnees, tentative.reference_externe)
        if etat == 'verse':
            return ResultatVersement(VERSE, provider_reference=tentative.provider_reference)
        if etat == 'echoue':
            return ResultatVersement(ECHEC, provider_reference=tentative.provider_reference,
                                     erreur=f'CamerPay : versement refusé ({motif}).'[:300])
        return ResultatVersement(EN_COURS, provider_reference=tentative.provider_reference)

    def _notification_versement(self, lot):
        """Webhook d'un lot de versement : son contenu ne fait pas foi (signature
        non documentée pour les lots), le statut est relu chez CamerPay."""
        from core.models import TentativePaiement
        tentative = TentativePaiement.objects.filter(agregateur=self.code, sens='retrait',
                                                     provider_reference=lot).first()
        if not tentative:
            logger.warning('CamerPay : webhook pour un lot de versement inconnu %s.', lot)
            raise WebhookInvalide('OK', 200)  # 200 : inutile que CamerPay le renvoie
        raise NotificationVersement(tentative)
