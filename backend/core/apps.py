from django.apps import AppConfig


class CoreConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'core'

    def ready(self):
        # Enregistre les signaux (maintien du cache de note). L'import tardif
        # évite les dépendances circulaires au chargement des modèles.
        from . import signals  # noqa: F401
        # Temps réel : versions de synchro + WebSocket (cf. temps_reel.py)
        from . import temps_reel  # noqa: F401
        # Vérifications de déploiement (fichiers statiques oubliés par collectstatic)
        from . import checks  # noqa: F401
        # Enregistre le schéma d'auth partenaire auprès de drf-spectacular
        # (voir partner_openapi.py) — doit être importé avant toute
        # génération de schéma OpenAPI.
        from . import partner_openapi  # noqa: F401
