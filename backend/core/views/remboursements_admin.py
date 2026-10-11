"""Espace admin : remboursement des clients après un litige ou un différend."""
from datetime import timedelta

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.models import AuditLog, Operateur, RemboursementClient, TentativePaiement
from core.paiements import remboursements as service
from core.paiements.registre import adaptateur
from .dashboard import admin_required


def _journal(request, action, remb, details=None):
    AuditLog.objects.create(
        user=request.user, action=action, model_name='RemboursementClient', object_id=str(remb.pk),
        description={'reference': remb.reference, 'paiement': remb.reference_paiement, 'montant': int(remb.montant),
                     'statut': remb.statut, **(details or {})},
        ip_address=request.META.get('REMOTE_ADDR'),
    )


@admin_required
def remboursements_index(request):
    q = (request.GET.get('q') or '').strip()
    statut = request.GET.get('statut', '')
    qs = RemboursementClient.objects.select_related('client', 'restaurant', 'cree_par')
    if statut in dict(RemboursementClient.STATUT_CHOICES):
        qs = qs.filter(statut=statut)
    depuis = timezone.now() - timedelta(days=30)
    stats = RemboursementClient.objects.aggregate(
        rembourse_30j=Sum('montant', filter=Q(statut='rembourse', processed_at__gte=depuis)),
        nb_30j=Count('id', filter=Q(statut='rembourse', processed_at__gte=depuis)),
        en_cours=Count('id', filter=Q(statut='en_cours')),
        a_traiter=Count('id', filter=Q(statut__in=['a_traiter', 'echoue'])),
        part_restaurants=Sum('part_restaurant', filter=Q(statut='rembourse', processed_at__gte=depuis)),
    )
    return render(request, 'admin_panel/remboursements/index.html', {
        'q': q, 'statut': statut, 'resultats': service.rechercher(q) if q else None,
        'page_obj': Paginator(qs, 30).get_page(request.GET.get('page')),
        'statuts': RemboursementClient.STATUT_CHOICES, 'stats': stats,
        'active_page': 'remboursements',
    })


@admin_required
def remboursement_nouveau(request):
    reference = (request.POST.get('reference') or request.GET.get('ref') or '').strip()
    src = service.source(reference)
    if src is None:
        messages.error(request, 'Paiement introuvable ou non payé.')
        return redirect('core:remboursements')
    valeurs = {
        'montant': src.restant, 'telephone': src.telephone_defaut, 'operateur': src.operateur,
        'imputation': 'plateforme', 'restaurant': src.restaurants[0][0].pk if len(src.restaurants) == 1 and src.restaurants[0][0] else '',
        'part_restaurant': '', 'motif': '',
    }
    if request.method == 'POST':
        valeurs.update({k: request.POST.get(k, '') for k in valeurs})
        try:
            remb = service.creer(
                reference=reference, montant=valeurs['montant'], motif=valeurs['motif'],
                imputation=valeurs['imputation'], admin=request.user, telephone=valeurs['telephone'],
                operateur=valeurs['operateur'], restaurant_id=valeurs['restaurant'],
                part_restaurant=valeurs['part_restaurant'],
            )
        except service.RemboursementImpossible as exc:
            messages.error(request, str(exc))
        else:
            remb = service.executer(remb)
            _journal(request, 'REMBOURSEMENT_CLIENT', remb, {
                'motif': remb.motif, 'imputation': remb.imputation, 'part_restaurant': int(remb.part_restaurant),
                'agregateur': remb.agregateur, 'mode': remb.mode})
            niveau = {'rembourse': messages.success, 'en_cours': messages.success,
                      'a_traiter': messages.warning}.get(remb.statut, messages.error)
            niveau(request, f'{remb.reference} : {remb.get_statut_display()} — {remb.message}')
            return redirect('core:remboursement_detail', pk=remb.pk)
    return render(request, 'admin_panel/remboursements/form.html', {
        'src': src, 'v': valeurs, 'operateurs': Operateur.objects.filter(actif=True),
        'imputations': RemboursementClient.IMPUTATION_CHOICES,
        'nom_agregateur': adaptateur(src.agregateur).nom if adaptateur(src.agregateur) else src.agregateur,
        'historique': RemboursementClient.objects.filter(reference_paiement=reference),
        'active_page': 'remboursements',
    })


@admin_required
def remboursement_detail(request, pk):
    remb = get_object_or_404(RemboursementClient.objects.select_related('client', 'restaurant', 'cree_par'), pk=pk)
    return render(request, 'admin_panel/remboursements/detail.html', {
        'r': remb,
        'tentatives': TentativePaiement.objects.filter(sens='retrait', objet='remboursement', reference=remb.reference),
        'audit': AuditLog.objects.filter(model_name='RemboursementClient', object_id=str(remb.pk)).select_related('user')[:20],
        'active_page': 'remboursements',
    })


@admin_required
@require_POST
def remboursement_action(request, pk):
    remb = get_object_or_404(RemboursementClient, pk=pk)
    action = request.POST.get('action')
    try:
        if action == 'verifier':
            remb = service.verifier(remb)
            messages.info(request, f'Statut : {remb.get_statut_display()}. {remb.message}')
        elif action == 'manuel':
            remb = service.marquer_rembourse_manuellement(remb, request.POST.get('reference_operation'))
            messages.success(request, f'{remb.reference} confirmé comme remboursé à la main.')
        elif action == 'relancer':
            nouveau = service.relancer(remb, request.user)
            _journal(request, 'REMBOURSEMENT_RELANCE', nouveau, {'origine': remb.reference})
            messages.info(request, f'Nouvelle tentative {nouveau.reference} : {nouveau.get_statut_display()} — {nouveau.message}')
            return redirect('core:remboursement_detail', pk=nouveau.pk)
        else:
            messages.error(request, 'Action inconnue.')
            return redirect('core:remboursement_detail', pk=pk)
    except service.RemboursementImpossible as exc:
        messages.error(request, str(exc))
        return redirect('core:remboursement_detail', pk=pk)
    _journal(request, f'REMBOURSEMENT_{action.upper()}', remb)
    return redirect('core:remboursement_detail', pk=pk)
