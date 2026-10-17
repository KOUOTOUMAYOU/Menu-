// ═══════════════════════════════════════════════════════════
//  Page d'un moment de repas — ouverte depuis une bannière horaire.
//  Même vitrine que les catégories, avec en tête le fond et
//  l'animation de la bannière (soleil levant, nuit étoilée…).
// ═══════════════════════════════════════════════════════════

import React, { useEffect, useMemo, useState } from 'react';
import { useLocalSearchParams } from 'expo-router';
import { Clock } from 'lucide-react-native';
import { Brand } from '../../constants/theme';
import { useApp } from '../../context/AppContext';
import { VitrinePlats } from '../../components/VitrinePlats';
import { AnimationMoment } from '../../components/moments/AnimationsMoment';
import { FondBanniere, cacheBannieresMoments, reglagesDe } from '../../components/moments/BannieresMoments';
import { formatHeure } from '../../lib/moments';
import { fetchBannieresMoments } from '../../services/moments';
import type { BanniereMomentDTO } from '../../services/dto';

export default function MomentScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { platsZone: plats, dataLoading } = useApp();  // pays du client : 15 km, puis sa ville, puis le pays
  const [banniere, setBanniere] = useState<BanniereMomentDTO | null>(() => cacheBannieresMoments.get(Number(id)) ?? null);
  const [recherche, setRecherche] = useState(!banniere);

  // Ouverture directe (lien) : la bannière n'est pas encore en cache
  useEffect(() => {
    if (banniere) return;
    fetchBannieresMoments()
      .then(liste => {
        liste.forEach(b => cacheBannieresMoments.set(b.id, b));
        setBanniere(liste.find(b => b.id === Number(id)) ?? null);
      })
      .catch(() => {})
      .finally(() => setRecherche(false));
  }, [banniere, id]);

  const items = useMemo(() => {
    if (!banniere) return [];
    const moments = new Set(banniere.moments.map(m => m.id));
    return plats.filter(d => d.momentIds.some(m => moments.has(m)));
  }, [banniere, plats]);

  const pastille: readonly [string, string] = !banniere || banniere.fond_type === 'image'
    ? [Brand.accentTop, Brand.accentBot]
    : banniere.fond_type === 'couleur'
      ? [banniere.fond_couleur, banniere.fond_couleur]
      : [banniere.fond_degrade_debut, banniere.fond_degrade_fin];

  const description = banniere && [
    banniere.sous_titre,
    `${banniere.moments.map(m => m.nom).join(' · ')} — servi de ${formatHeure(banniere.heure_debut)} à ${formatHeure(banniere.heure_fin)}`,
  ].filter(Boolean).join('\n');

  return (
    <VitrinePlats
      titre={banniere?.titre ?? null}
      description={description || undefined}
      plats={items}
      pastille={pastille}
      hero={banniere ? (
        <>
          <FondBanniere banniere={banniere} voileHorizontal={false} />
          <AnimationMoment reglages={reglagesDe(banniere)} />
        </>
      ) : null}
      chargement={recherche || dataLoading}
      introuvable={{ titre: 'Offre terminée', sousTitre: "Cette sélection n'est plus proposée pour le moment." }}
      vide={{ titre: 'Bientôt au menu', sousTitre: 'Les restaurants n\'ont pas encore proposé de plats pour ce moment.', Icon: Clock }}
    />
  );
}
