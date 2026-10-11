# ═══════════════════════════════════════════════════════════
#  Affichage « une seule fois » d'un secret fraîchement généré (secret API,
#  secret webhook, mot de passe portail) — admin-panel ET portail partenaire.
#
#  Stocké en SESSION (côté serveur) le temps de la redirection POST → GET,
#  puis retiré dès la lecture : ni dans un message flash (stockage cookie
#  par défaut, et toast qui disparaît avant qu'on ait copié), ni en base.
# ═══════════════════════════════════════════════════════════

SESSION_KEY = 'partenaire_secret_unique'


def memoriser_secret(request, titre, valeurs, avertissement=''):
    """`valeurs` : liste de (libellé, valeur) à afficher avec un bouton copier."""
    request.session[SESSION_KEY] = {
        'titre': titre,
        'valeurs': [[libelle, valeur] for libelle, valeur in valeurs],
        'avertissement': avertissement,
    }


def recuperer_secret(request):
    return request.session.pop(SESSION_KEY, None)
