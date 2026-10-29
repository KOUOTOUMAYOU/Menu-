"""Routes « retrait » initiales du Cameroun : sans elles, un retrait approuvé
n'était jamais versé (bascule silencieuse en versement manuel).

Ordre de départ : CamerPay (agrégateur retenu pour démarrer), puis PawaPay,
Campay et CinetPay en secours. L'admin le modifie ensuite librement
(Paiements → Routes → Retraits) : rien n'est créé si le Cameroun a déjà
des routes de retrait."""
from django.db import migrations

ORDRE = ('camerpay', 'pawapay', 'campay', 'cinetpay')
OPERATEURS = ('mtn_momo', 'orange_money')


def creer_routes(apps, schema_editor):
    Agregateur = apps.get_model('core', 'Agregateur')
    Operateur = apps.get_model('core', 'Operateur')
    OperateurPays = apps.get_model('core', 'OperateurPays')
    RoutePaiement = apps.get_model('core', 'RoutePaiement')
    if RoutePaiement.objects.filter(sens='retrait', pays_code='CM').exists():
        return
    for op_code in OPERATEURS:
        op = Operateur.objects.filter(code=op_code).first()
        if op is None:
            continue
        OperateurPays.objects.get_or_create(pays_code='CM', operateur=op)
        for priorite, code in enumerate(ORDRE, start=1):
            agregateur, _ = Agregateur.objects.get_or_create(code=code)
            RoutePaiement.objects.get_or_create(
                sens='retrait', pays_code='CM', ville_normalisee='', operateur=op, agregateur=agregateur,
                defaults={'ville': '', 'priorite': priorite, 'actif': True},
            )


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0053_devise_restaurant_commande'),
    ]

    operations = [
        migrations.RunPython(creer_routes, migrations.RunPython.noop),
    ]
