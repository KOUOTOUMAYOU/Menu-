"""Adaptateur CinetPay — API v1 (panel.cinetpay.net).

Référence : SDK officiel github.com/cinetpay/cinetpay-go (mars 2026), l'ancienne
API checkout v2 (api-checkout.cinetpay.com, apikey + site_id) n'existant plus.

  POST /v1/oauth/login        {api_key, api_password} → access_token (JWT ~24 h)
  POST /v1/payment            (Bearer) → payment_url, transaction_id, notify_token
  GET  /v1/payment/{id}       (Bearer) → status SUCCESS / FAILED / PENDING…
  Webhook (JSON)              {notify_token, transaction_id, merchant_transaction_id}

Le webhook ne contient PAS le statut : on vérifie son notify_token (comparé en
temps constant à celui reçu au lancement), puis on relit le statut réel via
l'API. Une notification falsifiée ne peut donc rien valider.

Un compte CinetPay = un pays et une devise (le jeton fixe le pays). Le couple
CINETPAY_API_KEY / CINETPAY_API_PASSWORD sert pour le pays CINETPAY_PAYS ;
les autres pays ont leur couple CINETPAY_API_KEY_<PAYS> / CINETPAY_API_PASSWORD_<PAYS>.
"""
import hashlib
import hmac
import json
import logging
import re
import secrets
from email.utils import parseaddr
from urllib.parse import quote

import requests as http
from django.conf import settings
from django.core.cache import cache

from ..base import (
    COMPLETE, ECHOUEE, FLUX_PUSH, FLUX_REDIRECTION,
    ECHEC, EN_COURS, INCERTAIN, VERSE,
    Adaptateur, DemandePaiement, DemandeVersement, EvenementPaiement, NotificationVersement,
    ResultatLancement, ResultatVersement, WebhookInvalide, demande_peut_etre_partie,
)

logger = logging.getLogger(__name__)

URL_BAC_A_SABLE = 'https://api.cinetpay.net'
URL_PRODUCTION = 'https://api.cinetpay.co'
DELAIS = (5, 25)  # connexion, lecture (secondes)

MONTANT_MIN, MONTANT_MAX = 100, 2_500_000
DEVISES = {'XOF', 'XAF', 'GNF', 'CDF'}

# Méthodes CinetPay par pays (constants.go du SDK officiel)
METHODES = {
    'CI': ('OM_CI', 'MOOV_CI', 'MTN_CI', 'WAVE_CI'),
    'BF': ('OM_BF', 'MOOV_BF', 'WAVE_BF'),
    'ML': ('OM_ML', 'MOOV_ML'),
    'SN': ('OM_SN', 'FREE_SN', 'EXPRESSO_SN', 'WAVE_SN'),
    'TG': ('MOOV_TG', 'TMONEY_TG'),
    'GN': ('OM_GN', 'MTN_GN'),
    'CM': ('OM_CM', 'MTN_CM'),
    'BJ': ('MOOV_BJ', 'MTN_BJ'),
    'CD': ('OM_CD', 'AIRTEL_CD', 'MPESA_CD', 'AFRICELL_CD'),
    'NE': ('AIRTEL_NE', 'MOOV_NE', 'ZAMANI_NE'),
}
# Opérateur interne → préfixe CinetPay (OM_CI = Orange Money Côte d'Ivoire)
PREFIXES = {
    'orange_money': 'OM', 'mtn_momo': 'MTN', 'moov_money': 'MOOV', 'wave': 'WAVE',
    'free_money': 'FREE', 'airtel_money': 'AIRTEL', 'expresso': 'EXPRESSO',
    'tmoney': 'TMONEY', 'mpesa': 'MPESA', 'africell': 'AFRICELL', 'zamani': 'ZAMANI',
}
INDICATIFS = {'CI': '225', 'BF': '226', 'ML': '223', 'SN': '221', 'TG': '228',
              'GN': '224', 'CM': '237', 'BJ': '229', 'CD': '243', 'NE': '227'}

# Statuts définitifs. Tout le reste (INITIATED, PENDING, OTP_ERROR…) = en cours :
# on n'annule jamais sur un statut ambigu (le client peut encore valider).
STATUTS = {
    'SUCCESS': COMPLETE,
    'FAILED': ECHOUEE, 'EXPIRED': ECHOUEE, 'INSUFFICIENT_BALANCE': ECHOUEE,
}
CODES_STATUT = {100: 'SUCCESS', 2010: 'FAILED', 2003: 'EXPIRED', 2005: 'INSUFFICIENT_BALANCE'}

JETON_EXPIRE = {1002, 1003}  # INVALID_TOKEN / EXPIRED_TOKEN → nouvelle connexion
# Erreurs de la DEMANDE : un autre agrégateur ne ferait pas mieux, pas de bascule
ERREURS_DEMANDE = {1004, 1200}
# merchant_transaction_id = <notre référence>-<4 hex> : CinetPay n'accepte que
# lettres, chiffres et tirets (« . » et « _ » refusés, testé en bac à sable).
SUFFIXE = re.compile(r'-[0-9A-F]{4}$')


class ErreurCinetPay(Exception):
    def __init__(self, message, code=None, panne=True, envoye=True):
        super().__init__(message)
        # envoye : la requête a-t-elle pu atteindre CinetPay ? (décisif pour un versement)
        self.code, self.panne, self.envoye = code, panne, envoye


def pays_du_compte_par_defaut():
    return (getattr(settings, 'CINETPAY_PAYS', '') or 'CM').upper()


def identifiants(pays_code):
    """(api_key, api_password) du compte de CE pays, ou ('', '')."""
    cle = getattr(settings, f'CINETPAY_API_KEY_{pays_code}', '')
    mdp = getattr(settings, f'CINETPAY_API_PASSWORD_{pays_code}', '')
    if not (cle and mdp) and pays_code == pays_du_compte_par_defaut():
        cle = getattr(settings, 'CINETPAY_API_KEY', '')
        mdp = getattr(settings, 'CINETPAY_API_PASSWORD', '')
    return (cle, mdp) if cle and mdp else ('', '')


def url_api(api_key):
    forcee = getattr(settings, 'CINETPAY_BASE_URL', '')
    if forcee:
        return forcee.rstrip('/')
    return URL_PRODUCTION if api_key.startswith('sk_live_') else URL_BAC_A_SABLE


def methode(operateur, pays_code):
    prefixe = PREFIXES.get(operateur)
    code = f'{prefixe}_{pays_code}' if prefixe else ''
    return code if code in METHODES.get(pays_code, ()) else ''


def telephone_international(numero, pays_code):
    """« 6 90 00 00 00 » → « +237690000000 » ; '' si inexploitable."""
    chiffres = re.sub(r'\D', '', numero or '')
    if chiffres.startswith('00'):
        chiffres = chiffres[2:]
    indicatif = INDICATIFS.get(pays_code, '')
    if indicatif and not chiffres.startswith(indicatif):
        chiffres = indicatif + chiffres
    return f'+{chiffres}' if 8 <= len(chiffres) <= 15 else ''


def _noms(nom_client):
    parties = (nom_client or '').split()
    prenom = parties[0] if parties else ''
    nom = ' '.join(parties[1:])
    return (prenom if len(prenom) >= 2 else 'Client')[:255], (nom if len(nom) >= 2 else 'MENU')[:255]


def _email(email):
    if email and re.match(r'^[^\s@]+@[^\s@]+\.[^\s@]+$', email):
        return email
    return parseaddr(getattr(settings, 'DEFAULT_FROM_EMAIL', ''))[1] or 'paiements@eeuez.com'


# ─── HTTP ─────────────────────────────────────────────────────
def _appel(methode_http, url, jeton='', corps=None):
    """Renvoie (code_http, json). Lève ErreurCinetPay(panne=True) si CinetPay
    est injoignable ou répond de façon illisible."""
    entetes = {'Accept': 'application/json', 'Content-Type': 'application/json'}
    if jeton:
        entetes['Authorization'] = f'Bearer {jeton}'
    try:
        resp = http.request(methode_http, url, json=corps, headers=entetes, timeout=DELAIS)
    except http.Timeout as exc:
        raise ErreurCinetPay('CinetPay ne répond pas (délai dépassé).', envoye=demande_peut_etre_partie(exc))
    except http.RequestException as exc:
        raise ErreurCinetPay(f'CinetPay injoignable ({type(exc).__name__}).', envoye=demande_peut_etre_partie(exc))
    try:
        donnees = resp.json()
    except ValueError:
        raise ErreurCinetPay(f'Réponse CinetPay illisible (HTTP {resp.status_code}).')
    if not isinstance(donnees, dict):
        raise ErreurCinetPay(f'Réponse CinetPay inattendue (HTTP {resp.status_code}).')
    return resp.status_code, donnees


def _code(donnees):
    try:
        return int(donnees.get('code'))
    except (TypeError, ValueError):
        return None


def _cle_cache(api_key, pays_code):
    empreinte = hashlib.sha256(api_key.encode()).hexdigest()[:16]  # rotation de clé = nouveau jeton
    return f'cinetpay:jwt:{pays_code}:{empreinte}'


def _jeton(pays_code, forcer=False):
    api_key, api_password = identifiants(pays_code)
    if not api_key:
        raise ErreurCinetPay(f'Identifiants CinetPay absents pour {pays_code} (.env).')
    cle = _cle_cache(api_key, pays_code)
    if not forcer:
        jeton = cache.get(cle)
        if jeton:
            return jeton
    statut_http, donnees = _appel('POST', f'{url_api(api_key)}/v1/oauth/login',
                                  corps={'api_key': api_key, 'api_password': api_password})
    jeton = donnees.get('access_token') or ''
    if not jeton:
        # Jamais les identifiants dans le message : il part dans le journal et les e-mails.
        description = str(donnees.get('description') or donnees.get('message') or '')[:120]
        if 'whitelist' in description.lower() or 'withlist' in description.lower():
            raise ErreurCinetPay(f'CinetPay refuse l’adresse IP de ce serveur pour {pays_code} : '
                                 f'ajoutez-la à la liste blanche du panel CinetPay.', _code(donnees))
        raise ErreurCinetPay(f'Connexion CinetPay refusée pour {pays_code} '
                             f'(HTTP {statut_http}, {donnees.get("status") or "sans jeton"} {description}).'.replace(' )', ')'),
                             _code(donnees))
    try:
        duree = int(donnees.get('expires_in') or 86400)
    except (TypeError, ValueError):
        duree = 86400
    cache.set(cle, jeton, max(60, min(duree - 600, 23 * 3600)))
    return jeton


def _appel_authentifie(methode_http, chemin, pays_code, corps=None):
    """Appel avec jeton ; une seule reconnexion si le jeton a expiré."""
    api_key, _ = identifiants(pays_code)
    url = f'{url_api(api_key)}{chemin}'
    statut_http, donnees = _appel(methode_http, url, _jeton(pays_code), corps)
    if statut_http == 401 or _code(donnees) in JETON_EXPIRE:
        statut_http, donnees = _appel(methode_http, url, _jeton(pays_code, forcer=True), corps)
    return statut_http, donnees


def ip_sortante():
    """IP publique vue par CinetPay (à déclarer dans sa liste blanche)."""
    try:
        return http.get('https://api.ipify.org', timeout=3).text.strip()[:45]
    except http.RequestException:
        return ''


class CinetPay(Adaptateur):
    code = 'cinetpay'
    nom = 'CinetPay'
    flux = FLUX_REDIRECTION
    couverture = {
        pays: {op for op in PREFIXES if methode(op, pays)} for pays in METHODES
    }
    variables_env = ('CINETPAY_API_KEY', 'CINETPAY_API_PASSWORD')

    # ─── Configuration ───
    def pays_configures(self):
        return [p for p in METHODES if identifiants(p)[0]]

    def est_configure(self):
        return bool(self.pays_configures())

    def est_configure_pour(self, pays_code):
        return bool(identifiants(pays_code)[0])

    def etat_cles(self):
        etat = [(v, bool(getattr(settings, v, ''))) for v in self.variables_env]
        propres = [p for p in METHODES if getattr(settings, f'CINETPAY_API_KEY_{p}', '')]
        return etat + [(f'CINETPAY_API_KEY_{p}', True) for p in propres] + [
            (f'Pays : {", ".join(self.pays_configures()) or "aucun"}', bool(self.pays_configures()))]

    def tester_connexion(self):
        from core.paiements.routeur import devise_du_pays
        pays_liste = self.pays_configures()
        if not pays_liste:
            return [('', False, 'Aucun compte configuré dans le .env.')]
        resultats = []
        for pays in pays_liste:
            try:
                _jeton(pays, forcer=True)
                _statut, solde = _appel_authentifie('GET', '/v1/balances', pays)
            except ErreurCinetPay as exc:
                message = str(exc)
                if 'liste blanche' in message:
                    ip = ip_sortante()
                    message += f' IP sortante de ce serveur : {ip}.' if ip else ''
                resultats.append((pays, False, message))
                continue
            devise = str(solde.get('currency') or '')
            attendue = devise_du_pays(pays)
            if devise and attendue and devise != attendue:
                resultats.append((pays, False, f'Connexion OK, mais le compte est en {devise} alors que {pays} paie en '
                                               f'{attendue} : ce compte n’est pas celui de ce pays.'))
                continue
            montant = solde.get('available_balance')
            resultats.append((pays, True, 'Connexion OK' + (f' · solde disponible {montant} {devise}' if montant not in (None, '') else '') + '.'))
        return resultats

    def soldes(self):
        resultat = []
        for pays in self.pays_configures():
            _statut, solde = _appel_authentifie('GET', '/v1/balances', pays)
            if solde.get('available_balance') not in (None, ''):
                resultat.append({'pays': pays, 'montant': int(float(solde['available_balance'])),
                                 'devise': str(solde.get('currency') or '')})
        return resultat

    def environnement(self):
        cles = [identifiants(p)[0] for p in self.pays_configures()]
        if not cles:
            return ''
        if getattr(settings, 'CINETPAY_BASE_URL', ''):
            return 'URL personnalisée'
        live = [c.startswith('sk_live_') for c in cles]
        return 'Production' if all(live) else 'Bac à sable' if not any(live) else 'Mixte'

    # ─── Lancement ───
    def lancer(self, demande: DemandePaiement) -> ResultatLancement:
        pays = demande.pays_code
        if not self.est_configure_pour(pays):
            return ResultatLancement(ok=False, erreur=f'Identifiants CinetPay absents pour {pays}.', panne_agregateur=True)
        if demande.devise not in DEVISES:
            return ResultatLancement(ok=False, erreur=f'Devise {demande.devise} non acceptée par CinetPay.', panne_agregateur=True)
        if not MONTANT_MIN <= demande.montant <= MONTANT_MAX:
            return ResultatLancement(
                ok=False, erreur=f'Montant accepté par CinetPay : de {MONTANT_MIN} à {MONTANT_MAX:,} {demande.devise}.'.replace(',', ' '),
            )
        moyen = methode(demande.operateur, pays)
        if demande.operateur and not moyen:
            return ResultatLancement(ok=False, erreur=f'CinetPay ne propose pas cet opérateur en {pays}.', panne_agregateur=True)

        prenom, nom = _noms(demande.nom_client)
        # Suffixe unique : CinetPay refuse un identifiant déjà utilisé (1200),
        # or une commande garde sa référence d'une tentative à l'autre.
        identifiant = f'{demande.reference}-{secrets.token_hex(2).upper()}'[-30:]
        corps = {
            'currency': demande.devise,
            'merchant_transaction_id': identifiant,
            'amount': int(demande.montant),
            'lang': 'fr',
            'designation': (demande.description or demande.reference)[:255],
            'client_email': _email(demande.email),
            'client_first_name': prenom,
            'client_last_name': nom,
            'success_url': demande.url_retour[:120],
            'failed_url': demande.url_retour.replace('/payment/success/', '/payment/failed/')[:120],
            'notify_url': demande.url_notification[:120],
            'channel': 'PUSH',
        }
        if moyen:
            corps['payment_method'] = moyen
        telephone = telephone_international(demande.telephone, pays)
        if telephone:
            corps['client_phone_number'] = telephone

        try:
            statut_http, donnees = _appel_authentifie('POST', '/v1/payment', pays, corps)
        except ErreurCinetPay as exc:
            return ResultatLancement(ok=False, erreur=str(exc), panne_agregateur=exc.panne)

        code = _code(donnees)
        if statut_http >= 400 or code not in (200, 100, 2001, 2002) or not donnees.get('transaction_id'):
            description = donnees.get('description') or donnees.get('message') or ''
            erreur = f'CinetPay [{code}] {donnees.get("status") or ""} {description}'.strip()
            # 422 = validation de la demande : un autre agrégateur ne ferait pas mieux
            panne = statut_http >= 500 or (statut_http != 422 and code not in ERREURS_DEMANDE)
            logger.warning('CinetPay : lancement refusé pour %s — %s', demande.reference, erreur)
            return ResultatLancement(ok=False, erreur=erreur[:300], panne_agregateur=panne)

        # CinetPay répond HTTP 200 / code 200 même quand il refuse la demande :
        # le vrai verdict est dans details (ex. 1004 INVALID_PARAMS + errors).
        details = donnees.get('details') if isinstance(donnees.get('details'), dict) else {}
        statut_details = str(details.get('status') or '').upper()
        if details and statut_details not in ('INITIATED', 'PENDING', 'SUCCESS'):
            champs = details.get('errors') if isinstance(details.get('errors'), dict) else {}
            precisions = ' ; '.join(f'{k} : {" ".join(map(str, v)) if isinstance(v, list) else v}' for k, v in champs.items())
            erreur = f'CinetPay [{details.get("code")}] {statut_details} {details.get("message") or ""} {precisions}'.strip()
            logger.warning('CinetPay : lancement refusé pour %s — %s', demande.reference, erreur)
            # FAILED = refus de l'opérateur ; INVALID_PARAMS = notre demande : pas de bascule
            return ResultatLancement(ok=False, erreur=erreur[:300], panne_agregateur=False)
        url = donnees.get('payment_url') or ''
        redirection = bool(url) and details.get('must_be_redirected', True) is not False
        return ResultatLancement(
            ok=True,
            provider_reference=str(donnees['transaction_id']),
            payment_url=url if redirection else '',
            flux=FLUX_REDIRECTION if redirection else FLUX_PUSH,
            message='' if redirection else (details.get('message') or 'Validez le paiement sur votre téléphone.'),
            jeton_notification=donnees.get('notify_token') or '',
            reference_externe=identifiant,
        )

    # ─── Webhook ───
    def lire_webhook(self, request) -> EvenementPaiement:
        from core.models import TentativePaiement

        if request.method == 'GET' and not request.GET:
            raise WebhookInvalide('OK', 200)  # test d'accessibilité de l'URL
        if 'application/json' in (request.content_type or ''):
            try:
                params = json.loads(request.body.decode('utf-8') or '{}')
            except (ValueError, UnicodeDecodeError):
                raise WebhookInvalide('JSON invalide', 400)
        else:
            params = request.POST if request.method == 'POST' else request.GET
        if not hasattr(params, 'get'):
            raise WebhookInvalide('Corps invalide', 400)

        jeton = str(params.get('notify_token') or '')
        transaction_id = str(params.get('transaction_id') or '')
        if not jeton or not transaction_id:
            raise WebhookInvalide('notify_token ou transaction_id manquant', 400)

        tentative = (TentativePaiement.objects
                     .filter(agregateur=self.code, provider_reference=transaction_id)
                     .exclude(jeton_notification='').first())
        # Comparaison en temps constant ; transaction inconnue = même réponse
        # qu'un jeton faux (on ne révèle pas quelles transactions existent).
        if not tentative or not hmac.compare_digest(tentative.jeton_notification, jeton):
            raise WebhookInvalide('Notification non authentifiée', 403)
        if tentative.sens == 'retrait':
            raise NotificationVersement(tentative)  # transfert : statut relu chez CinetPay

        # Le webhook ne porte pas le statut : on le relit chez CinetPay.
        evenement = self.verifier(transaction_id, tentative.reference, tentative.pays_code)
        if evenement is None:
            # 503 → CinetPay renverra ; la réconciliation reprendra sinon.
            raise WebhookInvalide('Statut CinetPay momentanément indisponible', 503)
        return evenement

    # ─── Vérification ───
    def verifier(self, provider_reference, reference='', pays_code=''):
        if not provider_reference:
            return None
        if not pays_code:
            from core.models import TentativePaiement
            tentative = (TentativePaiement.objects.filter(agregateur=self.code, provider_reference=provider_reference)
                         .only('pays_code', 'reference').first())
            if tentative:
                pays_code, reference = tentative.pays_code, reference or tentative.reference
        if not pays_code or not self.est_configure_pour(pays_code):
            return None
        try:
            statut_http, donnees = _appel_authentifie('GET', f'/v1/payment/{quote(provider_reference, safe="")}', pays_code)
        except ErreurCinetPay as exc:
            logger.warning('CinetPay : statut indisponible pour %s — %s', provider_reference, exc)
            return None
        if statut_http >= 500 or statut_http == 401:
            return None

        statut_cinetpay = str(donnees.get('status') or '').upper()
        if statut_cinetpay not in STATUTS and statut_cinetpay not in ('INITIATED', 'PENDING'):
            statut_cinetpay = CODES_STATUT.get(_code(donnees), statut_cinetpay)
        if statut_cinetpay in ('', 'NOT_FOUND') or statut_http == 404:
            return None

        # La réponse doit bien concerner NOTRE transaction.
        identifiant = str(donnees.get('merchant_transaction_id') or '')
        reference_cinetpay = SUFFIXE.sub('', identifiant)
        if reference and reference_cinetpay and not reference.endswith(reference_cinetpay):
            logger.error('CinetPay : la transaction %s appartient à %s, pas à %s.',
                         provider_reference, reference_cinetpay, reference)
            return None
        tid = str(donnees.get('transaction_id') or provider_reference)
        if tid != provider_reference:
            logger.error('CinetPay : transaction %s demandée, %s reçue.', provider_reference, tid)
            return None

        try:
            montant = str(int(float(donnees['amount']))) if donnees.get('amount') not in (None, '') else None
        except (TypeError, ValueError):
            montant = str(donnees.get('amount'))  # illisible : refusé par le contrôle commun
        return EvenementPaiement(
            reference=reference or reference_cinetpay, provider_reference=provider_reference,
            statut=STATUTS.get(statut_cinetpay), montant=montant,
            devise=str(donnees.get('currency') or '') or None,
            brut={'status': statut_cinetpay, 'code': _code(donnees)},
        )

    # ─── Versements (/v1/transfer) ───
    retraits = True
    TRANSFERT_MIN, TRANSFERT_MAX = 100, 1_500_000

    def verser(self, demande: DemandeVersement) -> ResultatVersement:
        pays = demande.pays_code
        if not self.est_configure_pour(pays):
            return ResultatVersement(ECHEC, erreur=f'Identifiants CinetPay absents pour {pays}.')
        moyen = methode(demande.operateur, pays)
        telephone = telephone_international(demande.telephone, pays)
        if not moyen:
            return ResultatVersement(ECHEC, erreur=f'CinetPay ne verse pas vers cet opérateur en {pays}.')
        if not telephone:
            return ResultatVersement(ECHEC, erreur='Numéro Mobile Money du bénéficiaire invalide.', basculer=False)
        if not self.TRANSFERT_MIN <= demande.montant <= self.TRANSFERT_MAX:
            return ResultatVersement(ECHEC, erreur=f'Montant de transfert CinetPay : {self.TRANSFERT_MIN} à 1 500 000.')
        try:
            jeton = _jeton(pays)
        except ErreurCinetPay as exc:  # la demande de transfert n'est pas partie
            return ResultatVersement(ECHEC, erreur=str(exc))
        api_key, _ = identifiants(pays)
        corps = {
            'currency': demande.devise, 'payment_method': moyen,
            'merchant_transaction_id': demande.reference_externe[:30],  # unique : CinetPay refuse un doublon
            'amount': int(demande.montant), 'phone_number': telephone,
            'reason': (demande.motif or demande.reference)[:255],
            'notify_url': demande.url_notification[:120],
        }
        try:
            statut_http, donnees = _appel('POST', f'{url_api(api_key)}/v1/transfer', jeton, corps)
            if statut_http == 401 or _code(donnees) in JETON_EXPIRE:  # jeton refusé : rien n'est parti
                statut_http, donnees = _appel('POST', f'{url_api(api_key)}/v1/transfer', _jeton(pays, forcer=True), corps)
        except ErreurCinetPay as exc:
            return ResultatVersement(INCERTAIN if exc.envoye else ECHEC, erreur=str(exc))
        return self._lire_transfert(statut_http, donnees)

    @staticmethod
    def _lire_transfert(statut_http, donnees):
        code = _code(donnees)
        etat = str(donnees.get('status') or '').upper()
        tid = str(donnees.get('transaction_id') or '')
        jeton = donnees.get('notify_token') or ''
        description = donnees.get('description') or donnees.get('message') or ''
        if statut_http >= 500:
            return ResultatVersement(INCERTAIN, erreur=f'CinetPay indisponible (HTTP {statut_http}).')
        if etat == 'SUCCESS' or code == 100:
            return ResultatVersement(VERSE, provider_reference=tid, jeton_notification=jeton)
        if etat in ('PENDING', 'INITIATED') or code in (2001, 2002):
            return ResultatVersement(EN_COURS, provider_reference=tid, jeton_notification=jeton)
        if etat == 'TRANSACTION_EXIST' or code == 1200:
            # Identifiant déjà connu : un transfert est peut-être déjà parti.
            return ResultatVersement(INCERTAIN, provider_reference=tid, erreur='CinetPay : transfert déjà enregistré.')
        if etat == 'INSUFFICIENT_BALANCE' or code == 2005:
            return ResultatVersement(ECHEC, provider_reference=tid, erreur='CinetPay : solde insuffisant pour ce transfert.')
        erreur = f'CinetPay [{code}] {etat} {description}'.strip()
        # 1004 / 422 : paramètres refusés (numéro…) — inutile d'essayer ailleurs
        return ResultatVersement(ECHEC, provider_reference=tid, erreur=erreur[:300],
                                 basculer=not (code == 1004 or statut_http == 422))

    def verifier_versement(self, tentative, demande=None):
        identifiant = tentative.provider_reference or tentative.reference_externe
        pays = tentative.pays_code
        if not identifiant or not self.est_configure_pour(pays):
            return None
        try:
            statut_http, donnees = _appel_authentifie('GET', f'/v1/transfer/{quote(identifiant, safe="")}', pays)
        except ErreurCinetPay:
            return None
        if statut_http == 404 or _code(donnees) == 404:
            # Réponse perdue ET transfert toujours inconnu 10 min plus tard : rien n'est parti.
            from datetime import timedelta
            from django.utils import timezone
            ancien = tentative.created_at and tentative.created_at < timezone.now() - timedelta(minutes=10)
            if not tentative.provider_reference and ancien:
                return ResultatVersement(ECHEC, erreur='Transfert introuvable chez CinetPay.')
            return None
        mtid = str(donnees.get('merchant_transaction_id') or '')
        if tentative.reference_externe and mtid and mtid != tentative.reference_externe[:30]:
            logger.error('CinetPay : le transfert %s ne correspond pas à %s.', identifiant, tentative.reference)
            return None
        resultat = self._lire_transfert(statut_http, donnees)
        return None if resultat.statut == INCERTAIN else resultat
