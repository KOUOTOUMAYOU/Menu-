import csv
from django.contrib import messages
from django.shortcuts import render, redirect, get_object_or_404
from django.http import HttpResponse
from django.db.models import Sum, Count
from django.core.paginator import Paginator
from django.utils import timezone
from datetime import timedelta
import json

from core.utils.json_script import json_pour_script
from core.models import Commande, Transaction, RestaurantProfile, RetraitFonds, RoutePaiement
from core.payout import executer_retrait
from core.paiements.versements import tresorerie
from .dashboard import admin_required


@admin_required
def finances_view(request):
    FINALISES = Commande.STATUTS_FINALISES
    ca_total = Commande.objects.filter(statut__in=FINALISES).aggregate(s=Sum('montant_total'))['s'] or 0
    commissions_total = Commande.objects.filter(statut__in=FINALISES).aggregate(s=Sum('commission_eeuez'))['s'] or 0
    reversements_total = Commande.objects.filter(statut__in=FINALISES).aggregate(s=Sum('montant_restaurant'))['s'] or 0

    restaurants = RestaurantProfile.objects.filter(
        commandes__statut__in=FINALISES
    ).annotate(
        ca=Sum('commandes__montant_total'),
        commissions=Sum('commandes__commission_eeuez'),
        reversements=Sum('commandes__montant_restaurant'),
        nb_commandes=Count('commandes'),
    ).order_by('-ca')

    # Line chart commissions cumulées 12 mois
    now = timezone.now()
    months_labels = []
    comm_data = []
    for i in range(11, -1, -1):
        d = now - timedelta(days=30 * i)
        ms = d.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        me = (ms + timedelta(days=32)).replace(day=1)
        months_labels.append(d.strftime('%b %Y'))
        val = Commande.objects.filter(statut__in=FINALISES, created_at__gte=ms, created_at__lt=me).aggregate(s=Sum('commission_eeuez'))['s'] or 0
        comm_data.append(float(val))

    return render(request, 'admin_panel/finances/index.html', {
        'ca_total': ca_total,
        'commissions_total': commissions_total,
        'reversements_total': reversements_total,
        'restaurants': restaurants,
        'months_labels': json.dumps(months_labels),
        'comm_data': json.dumps(comm_data),
        'restaurant_labels': json_pour_script([r.nom[:20] for r in restaurants]),
        'restaurant_ca': json.dumps([float(r.ca or 0) for r in restaurants]),
        'active_page': 'finances',
    })


@admin_required
def retraits_view(request):
    """Gestion des demandes de retrait des restaurants + déclenchement du versement."""
    from django.conf import settings

    if request.method == 'POST':
        retrait = get_object_or_404(RetraitFonds, pk=request.POST.get('retrait_id'))
        action = request.POST.get('action')
        # Transitions autorisées : sans ce garde-fou, un double clic sur
        # « approuver » relançait un décaissement CamerPay déjà soumis, et un
        # retrait payé pouvait repasser « refusé » (le montant redevenant
        # disponible au retrait).
        etats_permis = {
            'refuser': ('en_attente',),
            'approuver': ('en_attente',),
            'payer': ('en_attente', 'approuve'),
        }
        permis = etats_permis.get(action, ())
        if retrait.statut not in permis:
            messages.error(request, f'Action impossible : le retrait #{retrait.pk} est « {retrait.get_statut_display()} ».')
            return redirect('core:admin_retraits')
        if action == 'payer' and not retrait.restaurant.is_verified:
            # Confirmation manuelle du versement par l'admin — même garde
            # KYC que le décaissement auto (executer_retrait) : un restaurant
            # non vérifié ne doit jamais être payé, décaissement manuel ou pas.
            messages.error(request, f"Restaurant « {retrait.restaurant.nom} » non vérifié — validez-le avant tout versement.")
            return redirect('core:admin_retraits')
        # Transition PRISE en base (UPDATE conditionnel, atomique) : de deux
        # requêtes simultanées (double clic, deux admins), une seule passe — la
        # lecture ci-dessus ne suffit pas, les deux y voient « en attente » et
        # chaque versement part avec un identifiant neuf chez l'agrégateur.
        nouveau = {'refuser': 'refuse', 'payer': 'paye', 'approuver': 'approuve'}[action]
        champs = {'statut': nouveau}
        if action != 'approuver':
            champs['processed_at'] = timezone.now()
        if not RetraitFonds.objects.filter(pk=retrait.pk, statut__in=permis).update(**champs):
            messages.error(request, f'Retrait #{retrait.pk} déjà en cours de traitement.')
            return redirect('core:admin_retraits')
        if action == 'refuser':
            messages.info(request, f'Retrait #{retrait.pk} refusé.')
        elif action == 'payer':
            from core.paiements.versements import cloturer_versements_manuels
            cloturer_versements_manuels(f'PAYOUT-{retrait.pk}')
            messages.success(request, f'Retrait #{retrait.pk} marqué comme payé ({retrait.montant} F).')
        elif action == 'approuver':
            retrait.statut = 'approuve'
            # Décaissement auto (CamerPay) si activé, sinon simple approbation manuelle
            result = executer_retrait(retrait)
            if result.status == 'echec':
                # Aucun argent parti : le retrait redevient « en attente » (nouvelle tentative possible)
                RetraitFonds.objects.filter(pk=retrait.pk, statut='approuve').update(statut='en_attente')
            if result.status == 'paye':
                messages.success(request, f'Retrait #{retrait.pk} versé ({retrait.montant} F).')
            elif result.status == 'en_attente':
                messages.success(request, f'Retrait #{retrait.pk} approuvé. {result.message}')
            else:
                messages.error(request, f'Échec du versement : {result.message}')
        return redirect('core:admin_retraits')

    retraits = RetraitFonds.objects.select_related('restaurant').all()
    return render(request, 'admin_panel/finances/retraits.html', {
        'retraits': retraits,
        'en_attente': retraits.filter(statut='en_attente'),
        'payout_auto': getattr(settings, 'CAMERPAY_PAYOUT_ENABLED', False),
        'routes_retrait': sorted({str(r.agregateur) for r in RoutePaiement.objects.filter(
            sens='retrait', actif=True).select_related('agregateur')}),
        'tresorerie': tresorerie(),
        'active_page': 'finances',
    })


@admin_required
def transaction_list(request):
    qs = Transaction.objects.select_related('commande__restaurant', 'commande__client')
    type_filter = request.GET.get('type', '')
    statut_filter = request.GET.get('statut', '')
    if type_filter:
        qs = qs.filter(type=type_filter)
    if statut_filter:
        qs = qs.filter(statut=statut_filter)

    paginator = Paginator(qs.order_by('-created_at'), 25)
    page = paginator.get_page(request.GET.get('page', 1))

    return render(request, 'admin_panel/finances/transactions.html', {
        'page_obj': page,
        'type_filter': type_filter,
        'statut_filter': statut_filter,
        'active_page': 'finances',
    })


@admin_required
def export_csv(request):
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="finances_eeuez.csv"'
    response.write('﻿')
    writer = csv.writer(response)
    writer.writerow(['Restaurant', 'CA (FCFA)', 'Commission (%)', 'Commission (FCFA)', 'Reversement (FCFA)', 'Nb Commandes'])
    for r in RestaurantProfile.objects.all():
        ca = float(r.chiffre_affaires)
        comm = ca * float(r.commission_rate) / 100
        rev = ca - comm
        writer.writerow([r.nom, int(ca), float(r.commission_rate), int(comm), int(rev), r.total_commandes])
    return response
