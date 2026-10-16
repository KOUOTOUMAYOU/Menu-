# Réglages de test : base SQLite en mémoire (indépendant de MySQL/XAMPP).
# Usage : python manage.py test core.tests --settings=backend.test_settings
from .settings import *  # noqa

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': ':memory:',
    }
}

# Fichiers envoyés pendant les tests (logos installés par les migrations,
# images de test…) : dossier temporaire, jamais le vrai backend/media/.
import tempfile as _tempfile  # noqa: E402
from pathlib import Path as _Path  # noqa: E402
MEDIA_ROOT = _Path(_tempfile.gettempdir()) / 'menu-tests-media'

# Le stockage statique « manifeste » (WhiteNoise) exige un collectstatic
# préalable : sans lui, tout test qui rend un template du workspace échoue sur
# « Missing staticfiles manifest entry ». En test, stockage simple.
STORAGES = {
    'default': {'BACKEND': 'core.storage.ASCIIFileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}

# Cache neutralisé par défaut en test : sans cela, cache_page (page d'accueil)
# renverrait un response.context vide sur les hits, et le cache local fuirait
# entre les tests — brisant leur isolation. Les tests qui veulent VÉRIFIER la
# mise en cache réactivent un vrai cache localement (@override_settings).
CACHES = {
    'default': {'BACKEND': 'django.core.cache.backends.dummy.DummyCache'},
}

# Throttling désactivé en test.
#
# La limite de production sur /api/auth/login est de 10 requêtes/minute. Or une
# suite de tests s'authentifie des dizaines de fois par minute : passé le
# dixième appel, la connexion renvoie 429 et le test échoue sur une réponse
# sans jeton. Le résultat dépendait donc de la VITESSE de la machine — une
# suite rapide échouait, une suite lente passait.
#
# Les quotas restent actifs en production ; ils ne sont simplement pas
# l'objet de ces tests.
REST_FRAMEWORK = {
    **REST_FRAMEWORK,  # noqa: F405
    'DEFAULT_THROTTLE_CLASSES': (),
    # None = scope explicitement désactivé (idiome DRF), pas juste absent :
    # les vues Partenaires déclarent leur throttle_classes EN DUR sur la vue
    # (pas via le défaut global ci-dessus, seul neutralisé par un tuple vide),
    # donc `get_rate()` serait appelée quand même et lèverait
    # ImproperlyConfigured si le scope manquait purement et simplement.
    'DEFAULT_THROTTLE_RATES': {
        'partner_catalog': None, 'partner_orders': None, 'partner_apply': None,
    },
}

# Hachage des mots de passe volontairement rapide en test : PBKDF2 (≈1M
# itérations) rendait la suite ~10× plus lente sans rien tester de plus.
PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']

# Les tests historiques créent des commandes sans mode (→ espèces) pour tester
# le checkout lui-même ; le refus en prod est couvert par tests_audit_paiement.
PAIEMENT_ESPECES_APP = True
