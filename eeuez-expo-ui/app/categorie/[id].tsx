// ═══════════════════════════════════════════════════════════
//  Page d'une catégorie — ouverte depuis les boutons de l'accueil.
//  Image de présentation (choisie par l'admin) en grand, titre en
//  pastille, puis les plats de la catégorie (cf. VitrinePlats).
// ═══════════════════════════════════════════════════════════

import React, { useMemo } from 'react';
import { useLocalSearchParams } from 'expo-router';
import { useApp } from '../../context/AppContext';
import { HeroCategorie, VitrinePlats } from '../../components/VitrinePlats';

export default function CategoryScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { categories, platsZone: plats, dataLoading } = useApp();  // pays du client : 15 km, puis sa ville, puis le pays
  const cat = categories.find(c => c.id === Number(id));
  const items = useMemo(() => (cat ? plats.filter(d => d.categoryId === cat.id) : []), [cat, plats]);

  return (
    <VitrinePlats
      titre={cat?.name ?? null}
      description={cat?.description}
      plats={items}
      hero={cat ? <HeroCategorie cat={cat} /> : null}
      chargement={dataLoading}
      introuvable={{ titre: 'Catégorie introuvable', sousTitre: 'Elle a peut-être été retirée du menu.' }}
      vide={{ titre: 'Bientôt au menu', sousTitre: 'Aucun plat dans cette catégorie pour le moment.' }}
    />
  );
}
