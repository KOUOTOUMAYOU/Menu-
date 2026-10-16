"""Devise d'un restaurant, déduite de son pays.

Les prix d'un restaurant sont saisis, affichés et payés dans la devise de son
pays, sans conversion : un client d'un autre pays voit cette devise. Un panier
ne mélange jamais deux devises (voir checkout_groupe.py).

Zone franc CFA : XAF (Afrique centrale) et XOF (Afrique de l'Ouest) ont la même
valeur et s'affichent tous deux « FCFA » ; le code exact compte pour les
agrégateurs de paiement. Hors zone CFA, les montants fixes de la plateforme
(retrait minimum, frais de livraison par défaut…) sont à adapter avant d'ouvrir
le pays.
"""

DEVISE_PAR_PAYS = {
    # Franc CFA d'Afrique centrale (BEAC)
    'CM': 'XAF', 'CF': 'XAF', 'TD': 'XAF', 'CG': 'XAF', 'GQ': 'XAF', 'GA': 'XAF',
    # Franc CFA d'Afrique de l'Ouest (BCEAO)
    'BJ': 'XOF', 'BF': 'XOF', 'CI': 'XOF', 'GW': 'XOF', 'ML': 'XOF', 'NE': 'XOF', 'SN': 'XOF', 'TG': 'XOF',
    # Hors zone CFA (couverts par les agrégateurs intégrés)
    'CD': 'CDF', 'GN': 'GNF', 'GH': 'GHS', 'NG': 'NGN', 'KE': 'KES', 'RW': 'RWF', 'UG': 'UGX',
    'TZ': 'TZS', 'ZM': 'ZMW', 'MW': 'MWK', 'SL': 'SLE',
}
DEVISE_DEFAUT = 'XAF'

SYMBOLES = {
    'XAF': 'FCFA', 'XOF': 'FCFA', 'CDF': 'FC', 'GNF': 'FG', 'GHS': 'GH₵', 'NGN': '₦', 'KES': 'KSh',
    'RWF': 'FRw', 'UGX': 'USh', 'TZS': 'TSh', 'ZMW': 'K', 'MWK': 'MK', 'SLE': 'Le',
}


def devise_du_pays(pays):
    """« Cameroun » / « CM » → « XAF ». La devise réglée dans l'admin
    (Paiements › Opérateurs & pays) prime sur la table ci-dessus."""
    from core.paiements import routeur
    code = routeur.pays_code_de(pays)
    reglee = routeur.config()['pays'].get(code)
    if reglee and reglee.get('devise'):
        return reglee['devise']
    return DEVISE_PAR_PAYS.get(code, DEVISE_DEFAUT)


def symbole(devise):
    return SYMBOLES.get((devise or DEVISE_DEFAUT).upper(), (devise or DEVISE_DEFAUT).upper())


def choix_pays():
    """Pays proposés dans les formulaires de restaurant, avec la devise qui en
    découle : [{'code', 'nom', 'devise', 'symbole'}], zone CFA en tête."""
    from core.pays import PAYS
    lignes = []
    for code, nom in PAYS:
        devise = devise_du_pays(code)
        lignes.append({'code': code, 'nom': nom, 'devise': devise, 'symbole': symbole(devise)})
    return sorted(lignes, key=lambda p: (p['devise'] not in ('XAF', 'XOF'), p['nom']))
