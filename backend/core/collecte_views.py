# ═══════════════════════════════════════════════════════════
#  API mobile — formulaires de collecte (popup enquête client)
# ═══════════════════════════════════════════════════════════

from django.shortcuts import get_object_or_404
from rest_framework import serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from .collecte import ReponsesInvalides, enregistrer_reponses, formulaire_a_afficher, marquer_non_interesse
from .permissions import EstClient
from .models_collecte import FormulaireCollecte, OptionCollecte, QuestionCollecte


class OptionCollecteSerializer(serializers.ModelSerializer):
    class Meta:
        model = OptionCollecte
        fields = ['id', 'libelle', 'icone_type', 'icone', 'image']


class QuestionCollecteSerializer(serializers.ModelSerializer):
    options = OptionCollecteSerializer(many=True, read_only=True)
    choix_multiples = serializers.BooleanField(read_only=True)

    class Meta:
        model = QuestionCollecte
        fields = [
            'id', 'texte', 'aide', 'type', 'obligatoire', 'choix_multiples',
            'icone_type', 'icone', 'image', 'options',
        ]


class FormulaireCollecteSerializer(serializers.ModelSerializer):
    questions = QuestionCollecteSerializer(many=True, read_only=True)

    class Meta:
        model = FormulaireCollecte
        fields = ['id', 'titre', 'description', 'image_entete', 'questions']


def _localisation(request):
    """Pays / ville / position du client : paramètres envoyés par l'app,
    à défaut ceux du compte (même règle que le ciblage des bannières)."""
    source = request.query_params if request.method == 'GET' else request.data
    u = request.user
    pays = str(source.get('pays') or u.pays_code or '').strip().upper()
    ville = str(source.get('ville') or u.ville or '').strip()

    def coord(cle):
        try:
            return float(source.get(cle))
        except (TypeError, ValueError):
            return None
    return pays, ville, coord('lat'), coord('lon')


@api_view(['GET'])
@permission_classes([EstClient])
def formulaire_a_afficher_view(request):
    pays, ville, lat, lon = _localisation(request)
    f = formulaire_a_afficher(request.user, pays, ville, lat, lon)
    if f is None:
        return Response({'formulaire': None})
    f = FormulaireCollecte.objects.prefetch_related('questions__options').get(pk=f.pk)
    return Response({'formulaire': FormulaireCollecteSerializer(f, context={'request': request}).data})


@api_view(['POST'])
@permission_classes([EstClient])
def formulaire_repondre(request, pk):
    f = get_object_or_404(FormulaireCollecte, pk=pk, is_active=True)
    pays, ville, _, _ = _localisation(request)
    try:
        enregistrer_reponses(f, request.user, request.data.get('reponses'), pays, ville)
    except ReponsesInvalides as e:
        return Response(
            {'error': 'Certaines réponses sont invalides.', 'erreurs': {str(k): v for k, v in e.erreurs.items()}},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return Response({'ok': True})


@api_view(['POST'])
@permission_classes([EstClient])
def formulaire_fermer(request, pk):
    f = get_object_or_404(FormulaireCollecte, pk=pk)
    pays, ville, _, _ = _localisation(request)
    marquer_non_interesse(f, request.user, pays, ville)
    return Response({'ok': True})
