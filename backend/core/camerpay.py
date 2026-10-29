# ═══════════════════════════════════════════════════════════
#  CamerPay — Encaissement Mobile Money / carte / PayPal
#  Flux « redirection » : le serveur crée une transaction et reçoit une
#  pay_url à afficher dans le WebView du client. CamerPay notifie ensuite
#  le résultat par webhook signé HMAC (voir _camerpay_notify dans
#  api_views.py) — c'est la source de vérité, pas la page de retour.
#
#  Doc officielle : https://camerpay.biz/docs/endpoints
#                    https://camerpay.biz/docs/webhooks
# ═══════════════════════════════════════════════════════════

import hashlib
import hmac
from decimal import Decimal, InvalidOperation

from django.conf import settings
import requests as http_requests

# CamerPay attend mtn_momo / orange_money ; nos modes internes utilisent
# mtn_money / orange_money (cf. Transaction.MODE_PAIEMENT_CHOICES).
PAYMENT_METHOD_PAR_MODE = {
    'mtn_money': 'mtn_momo',
    'orange_money': 'orange_money',
}

# Statuts CamerPay (pending/processing/completed/failed/cancelled/refunded) →
# statuts internes (Transaction.STATUT_CHOICES). pending/processing ne sont
# pas mappés : la transaction reste 'en_attente' sans action.
STATUT_PAR_CAMERPAY = {
    'completed': 'complete',
    'failed': 'echouee',
    'cancelled': 'echouee',
    'refunded': 'remboursee',
}


def _base_url():
    return settings.CAMERPAY_BASE_URL.rstrip('/')


def _headers():
    return {
        'Authorization': f'Bearer {settings.CAMERPAY_TOKEN}',
        'Content-Type': 'application/json',
        'Accept': 'application/json',
    }


def _format_phone(phone):
    """Normalise un numéro camerounais au format attendu par CamerPay : +237XXXXXXXXX."""
    digits = ''.join(c for c in str(phone) if c.isdigit())
    if digits.startswith('237'):
        return '+' + digits
    if len(digits) == 9:
        return '+237' + digits
    return '+' + digits if digits else ''


def _extract_error_message(resp):
    """Lit un message d'erreur exploitable dans une réponse CamerPay non-2xx.

    La doc distingue 3 familles de corps d'erreur (aucun champ n'est garanti
    présent sur toutes) : on lit donc chaque champ de façon défensive plutôt
    que de supposer une forme unique. Voir https://camerpay.biz/docs/errors
    """
    try:
        data = resp.json()
    except Exception:
        return f'Erreur CamerPay (HTTP {resp.status_code}).'
    # Famille C (règle métier : quota, KYC…) puis famille A/B (cadre, validation)
    message = data.get('message')
    if message:
        return message
    errors = data.get('errors')
    if isinstance(errors, dict) and errors:
        premier_champ = next(iter(errors.values()))
        if isinstance(premier_champ, list) and premier_champ:
            return str(premier_champ[0])
    return f'Erreur CamerPay (HTTP {resp.status_code}).'


def initier_paiement(*, amount, merchant_invoice_id, callback_url, return_url,
                      payment_method='', customer_phone='', customer_email='', customer_name=''):
    """Crée une transaction CamerPay et retourne l'URL de paiement à afficher.

    Retour : (transaction_uuid, pay_url, error) — les deux premiers sont None
    si `error` est renseigné.
    """
    if not settings.CAMERPAY_TOKEN:
        return None, None, "CamerPay non configuré (CAMERPAY_TOKEN manquant)."

    payload = {
        'amount': int(amount),
        'currency': 'XAF',
        'merchant_invoice_id': str(merchant_invoice_id),
        'merchant_callback_url': callback_url,
        'merchant_return_url': return_url,
        'source': 'api',
    }
    if payment_method:
        payload['payment_method'] = payment_method
    if customer_phone:
        payload['customer_phone'] = _format_phone(customer_phone)
    if customer_email:
        payload['customer_email'] = customer_email
    if customer_name:
        payload['customer_name'] = customer_name

    try:
        resp = http_requests.post(
            f'{_base_url()}/payment/initiate', json=payload, headers=_headers(), timeout=20,
        )
    except Exception as exc:
        return None, None, f'Impossible de contacter CamerPay : {exc}'

    if not resp.ok:
        return None, None, _extract_error_message(resp)

    try:
        data = resp.json()
    except ValueError:
        return None, None, 'Réponse CamerPay illisible.'
    if not data.get('success'):
        return None, None, _extract_error_message(resp)
    return data.get('transaction_uuid'), data.get('pay_url'), None


def verifier_statut(transaction_uuid):
    """Interroge CamerPay pour le statut RÉEL d'une transaction. Sert de
    vérification complémentaire (ex. page de retour) ; le webhook reste la
    source de vérité pour confirmer un paiement.

    Retour : (status, error) — status brut CamerPay (pending/processing/
    completed/failed/cancelled/refunded) ou None si `error`.
    """
    if not settings.CAMERPAY_TOKEN:
        return None, "CamerPay non configuré (CAMERPAY_TOKEN manquant)."
    try:
        resp = http_requests.get(
            f'{_base_url()}/payment/{transaction_uuid}/status', headers=_headers(), timeout=15,
        )
    except Exception as exc:
        return None, f'Impossible de vérifier le statut CamerPay : {exc}'

    if not resp.ok:
        return None, _extract_error_message(resp)
    try:
        data = resp.json()
    except ValueError:
        return None, 'Réponse CamerPay illisible.'
    transaction = data.get('transaction') if isinstance(data, dict) else None
    return (transaction.get('status') if isinstance(transaction, dict) else None), None


# Statuts CamerPay pour lesquels on est CERTAIN qu'aucun débit n'aura lieu.
STATUTS_SANS_DEBIT = {'failed', 'cancelled'}


def paiement_annulable(transaction_uuid):
    """(annulable, message) — peut-on supprimer une commande dont le paiement
    CamerPay a été lancé ?

    Mobile Money est asynchrone : le client valide son PIN sur son téléphone
    parfois bien après la fermeture du WebView. Supprimer la commande à ce
    moment-là fait disparaître la référence attendue par le webhook — le client
    est débité sans commande. On n'autorise donc l'annulation que si CamerPay
    confirme EXPLICITEMENT l'échec ; tout autre cas (en cours, payé, statut
    inconnu, CamerPay injoignable) la refuse.
    """
    if not transaction_uuid:
        return True, ''  # paiement jamais initié chez CamerPay
    statut, error = verifier_statut(transaction_uuid)
    if statut in STATUTS_SANS_DEBIT:
        return True, ''
    if statut in ('completed', 'refunded'):
        return False, 'Paiement déjà reçu — votre commande va être confirmée.'
    return False, (
        "Paiement en cours de validation par l'opérateur. Si vous l'avez validé "
        "sur votre téléphone, la commande sera confirmée automatiquement ; sinon "
        "réessayez d'annuler dans quelques minutes."
    )


def verifier_signature_webhook(*, uuid, invoice_id, status, amount, signature):
    """Vérifie la signature HMAC-SHA256 d'un webhook CamerPay.

    La signature ne porte PAS sur le corps brut : elle porte sur la chaîne
    concaténée "uuid|invoice_id|status|amount" (amount à 2 décimales), signée
    avec le secret webhook (callback_secret du dashboard CamerPay).
    Voir https://camerpay.biz/docs/webhooks — piège documenté explicitement.
    """
    secret = settings.CAMERPAY_CALLBACK_SECRET
    if not secret or not signature:
        return False
    # CamerPay signe le montant à 2 décimales (« 10000.00 »), mais un body
    # JSON le transporte souvent en nombre (10000 ou 10000.0) : str() ne
    # redonne alors PAS la chaîne signée et TOUS les paiements seraient
    # rejetés. On essaie donc la forme reçue ET sa forme canonique — sans
    # affaiblir la sécurité : les deux décrivent le même montant, et la
    # signature exige toujours le secret.
    for montant in _formes_montant(amount):
        data = f'{uuid}|{invoice_id}|{status}|{montant}'
        expected = hmac.new(secret.encode('utf-8'), data.encode('utf-8'), hashlib.sha256).hexdigest()
        if hmac.compare_digest(expected, str(signature)):
            return True
    return False


def _formes_montant(amount):
    formes = [str(amount)]
    try:
        canonique = f'{Decimal(str(amount)):.2f}'
    except (InvalidOperation, ValueError):
        return formes
    if canonique not in formes:
        formes.append(canonique)
    return formes


# ─── Décaissement (POST /api/payouts/batch) ─────────────────────────────────
# Deux documentations CamerPay coexistent et nomment différemment les mêmes
# champs (page « Mass Payout » : reference / callback_url / external_id ;
# référence OpenAPI : external_reference / label / reference). On envoie les
# deux formes : un champ inconnu est ignoré, un champ manquant serait refusé.
# Doc : https://camerpay.biz/docs/mass-payout et https://camerpay.biz/docs/openapi.json

# Statut d'une ligne de versement → résultat. Tout statut absent d'ici
# (pending, pending_approval, approved, processing…) = encore en cours.
LIGNE_VERSEE = {'executed', 'completed', 'success', 'successful', 'paid'}
LIGNE_ECHOUEE = {'failed', 'rejected', 'cancelled', 'canceled'}
# Statut du lot entier qui condamne toutes ses lignes
LOT_ECHOUE = {'cancelled', 'canceled', 'rejected', 'failed'}

# Mots qui, dans un refus CamerPay, signalent un solde insuffisant
SIGNES_SOLDE_INSUFFISANT = ('solde', 'insuffisant', 'insufficient', 'balance', 'fonds')
# … et un numéro de bénéficiaire faux (inutile de réessayer ailleurs)
SIGNES_NUMERO_FAUX = ('phone', 'téléphone', 'telephone', 'numéro', 'numero', 'msisdn')


class ErreurPayout(Exception):
    """Refus ou panne lors d'un appel de versement.
    `envoye` : la demande a-t-elle pu être traitée par CamerPay ?"""

    def __init__(self, message, *, envoye=False, http=None):
        super().__init__(message)
        self.envoye, self.http = envoye, http


def initier_payout_batch(*, reference, beneficiaries, label='', callback_url='', idempotency_key=''):
    """Crée un lot de versements Mobile Money (décaissement).

    `beneficiaries` : liste de dicts {phone, amount, name, operator, reference?}.
    Retour : (data, error) — data est le JSON brut de la réponse si succès.

    ⚠️ Un lot créé n'est PAS un versement effectué : CamerPay le fait
    approuver par un administrateur (statut pending_approval) avant de
    l'exécuter. Seul le statut relu (statut_payout_batch) fait foi.
    """
    try:
        return creer_lot_versement(reference=reference, beneficiaries=beneficiaries, label=label,
                                   callback_url=callback_url, idempotency_key=idempotency_key), None
    except ErreurPayout as exc:
        return None, str(exc)


def creer_lot_versement(*, reference, beneficiaries, label='', callback_url='', idempotency_key=''):
    """Comme initier_payout_batch mais lève ErreurPayout (avec `envoye`)."""
    if not settings.CAMERPAY_TOKEN:
        raise ErreurPayout("CamerPay non configuré (CAMERPAY_TOKEN manquant).")
    reference = str(reference)
    lignes = []
    for b in beneficiaries:
        ref_ligne = str(b.get('reference') or reference)[:80]
        ligne = {
            'phone': _format_phone(b['phone']),
            'amount': int(b['amount']),
            'name': b.get('name', ''),
            'method': b.get('operator', ''),
            'operator': b.get('operator', ''),  # ancien nom du champ, gardé par prudence
            'reference': ref_ligne,
            'external_id': ref_ligne,
        }
        lignes.append({k: v for k, v in ligne.items() if v not in ('', None)})
    payload = {
        'reference': reference,
        'external_reference': reference,
        'label': (label or reference)[:120],
        'description': (label or reference)[:120],
        'beneficiaries': lignes,
    }
    if callback_url:
        payload['callback_url'] = callback_url
    headers = _headers()
    if idempotency_key:
        headers['Idempotency-Key'] = str(idempotency_key)[:100]
    try:
        resp = http_requests.post(f'{_base_url()}/payouts/batch', json=payload, headers=headers, timeout=20)
    except Exception as exc:
        from core.paiements.base import demande_peut_etre_partie
        raise ErreurPayout(f'Impossible de contacter CamerPay (payout) : {exc}',
                           envoye=demande_peut_etre_partie(exc))
    if resp.status_code >= 500:
        # 5xx : le lot a pu être créé avant l'erreur — jamais renvoyé ailleurs
        raise ErreurPayout(_extract_error_message(resp), envoye=True, http=resp.status_code)
    if not resp.ok:
        raise ErreurPayout(_extract_error_message(resp), http=resp.status_code)
    try:
        data = resp.json()
    except ValueError:
        raise ErreurPayout('Réponse CamerPay illisible (payout).', envoye=True, http=resp.status_code)
    if isinstance(data, dict) and data.get('success') is False:
        raise ErreurPayout(_extract_error_message(resp), http=resp.status_code)
    return data if isinstance(data, dict) else {}


def uuid_du_lot(data):
    """UUID du lot quelle que soit la forme de réponse (batch_uuid / batch.uuid)."""
    if not isinstance(data, dict):
        return ''
    lot = data.get('batch') if isinstance(data.get('batch'), dict) else {}
    return str(data.get('batch_uuid') or lot.get('uuid') or data.get('uuid') or data.get('batch_id') or '')


def statut_payout_batch(batch_uuid):
    """(data, error) — état d'un lot (GET /api/payouts/batch/{uuid})."""
    if not settings.CAMERPAY_TOKEN:
        return None, "CamerPay non configuré (CAMERPAY_TOKEN manquant)."
    try:
        resp = http_requests.get(f'{_base_url()}/payouts/batch/{batch_uuid}', headers=_headers(), timeout=15)
    except Exception as exc:
        return None, f'Impossible de lire le lot CamerPay : {exc}'
    if not resp.ok:
        return None, _extract_error_message(resp)
    try:
        data = resp.json()
    except ValueError:
        return None, 'Réponse CamerPay illisible (payout).'
    return (data if isinstance(data, dict) else {}), None


def etat_ligne_versement(data, reference=''):
    """('verse' | 'echoue' | 'en_cours', motif) pour NOTRE ligne du lot.

    Un lot ne contient qu'une ligne chez nous ; on la retrouve tout de même
    par sa référence quand CamerPay la renvoie."""
    lot = data.get('batch') if isinstance(data.get('batch'), dict) else data
    statut_lot = str(lot.get('status') or '').lower()
    lignes = [l for l in (data.get('payouts') or lot.get('payouts') or []) if isinstance(l, dict)]
    if reference:
        propres = [l for l in lignes if str(l.get('reference') or l.get('external_id') or '') == reference]
        lignes = propres or lignes
    ligne = lignes[0] if len(lignes) == 1 else None
    if ligne is not None:
        statut = str(ligne.get('status') or '').lower()
        motif = str(ligne.get('failure_reason') or ligne.get('reason') or statut)
        if statut in LIGNE_VERSEE:
            return 'verse', ''
        if statut in LIGNE_ECHOUEE:
            return 'echoue', motif
    if statut_lot in LOT_ECHOUE:
        return 'echoue', f'lot {statut_lot}'
    if ligne is None and statut_lot == 'completed':
        # Lot terminé sans détail par ligne : les compteurs tranchent
        if int(lot.get('failed_count') or 0) == 0 and int(lot.get('completed_count') or 0) > 0:
            return 'verse', ''
        if int(lot.get('completed_count') or 0) == 0 and int(lot.get('failed_count') or 0) > 0:
            return 'echoue', 'lot terminé en échec'
    return 'en_cours', statut_lot
