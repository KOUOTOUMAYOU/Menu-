// ═══════════════════════════════════════════════════════════
//  Horaires de livraison d'un plat / d'un restaurant :
//  pastille d'état (« Livre jusqu'à 15h ») recalculée chaque minute,
//  et, en option, le détail de la semaine (« Lun – Ven  12h – 15h »).
// ═══════════════════════════════════════════════════════════

import React, { useEffect, useState } from 'react';
import { View, Text, StyleSheet } from 'react-native';
import { CalendarClock } from 'lucide-react-native';
import { Brand, type Palette } from '../constants/theme';
import { bodyFont, displayFont } from './ui';
import { etatLivraison, libelleProgramme, resumeLivraison, semaine, type Horaires } from '../lib/creneaux';

/** Heure courante, rafraîchie chaque minute (l'état « livre maintenant » bouge avec elle). */
export function useMaintenant(periodeMs = 60000): Date {
  const [maintenant, setMaintenant] = useState(() => new Date());
  useEffect(() => {
    const t = setInterval(() => setMaintenant(new Date()), periodeMs);
    return () => clearInterval(t);
  }, [periodeMs]);
  return maintenant;
}

const VERT = '#8fd6a8';

/** Pastille seule : verte si livrable maintenant, ambre sinon. */
export function PastilleLivraison({ horaires, colors, compact = false }: {
  horaires: Horaires | null; colors: Palette; compact?: boolean;
}) {
  const maintenant = useMaintenant();
  const ok = etatLivraison(horaires, maintenant).livrableMaintenant;
  const couleur = ok ? VERT : Brand.yellow;
  return (
    <View style={[styles.pastille, { borderColor: couleur + '55', backgroundColor: couleur + '1a' }]}>
      <View style={[styles.point, { backgroundColor: couleur }]} />
      <Text style={[bodyFont(compact ? 10.5 : 12, '700'), { color: ok ? VERT : colors.text }]} numberOfLines={1}>
        {resumeLivraison(horaires, maintenant)}
      </Text>
    </View>
  );
}

/** Bloc complet : titre, pastille et semaine. Rien pour un restaurant qui livre à toute heure. */
export function HorairesLivraison({ horaires, colors, titre = 'Horaires de livraison', note }: {
  horaires: Horaires | null; colors: Palette; titre?: string; note?: string;
}) {
  if (!horaires || horaires.touteHeure) return null;
  return (
    <View style={[styles.bloc, { backgroundColor: colors.surface, borderColor: colors.border }]}>
      <View style={styles.entete}>
        <CalendarClock size={16} color={Brand.accentLight} strokeWidth={2.3} />
        <Text style={[displayFont(15, '700'), { color: colors.text, flex: 1 }]}>{titre}</Text>
      </View>
      <PastilleLivraison horaires={horaires} colors={colors} />
      <View style={{ marginTop: 10, gap: 6 }}>
        {semaine(horaires).map(l => (
          <View key={l.jours} style={styles.ligne}>
            <Text style={[bodyFont(12.5, '700'), { color: colors.text, width: 92 }]}>{l.jours}</Text>
            <Text style={[bodyFont(12.5, '600'), { color: l.plages === 'Pas de livraison' ? colors.faint : colors.muted, flex: 1 }]}>
              {l.plages}
            </Text>
          </View>
        ))}
      </View>
      {note ? <Text style={[bodyFont(11.5, '500'), { color: colors.faint, marginTop: 10 }]}>{note}</Text> : null}
    </View>
  );
}

/** « Livraison prévue demain à 12h30 » : commande programmée (client, restaurant, livreur). */
export function BadgeProgramme({ iso, emporter = false }: { iso: string; emporter?: boolean }) {
  return (
    <View style={[styles.pastille, { borderColor: Brand.yellow + '66', backgroundColor: Brand.yellow + '1f' }]}>
      <CalendarClock size={12} color={Brand.yellow} strokeWidth={2.4} />
      <Text style={[bodyFont(11.5, '800'), { color: Brand.yellow }]} numberOfLines={1}>
        {libelleProgramme(iso, emporter)}
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  bloc: { borderWidth: 1, borderRadius: 16, padding: 14, marginTop: 18 },
  entete: { flexDirection: 'row', alignItems: 'center', gap: 8, marginBottom: 10 },
  pastille: {
    flexDirection: 'row', alignItems: 'center', gap: 6, alignSelf: 'flex-start',
    borderWidth: 1, borderRadius: 999, paddingHorizontal: 10, paddingVertical: 4,
  },
  point: { width: 7, height: 7, borderRadius: 4 },
  ligne: { flexDirection: 'row', alignItems: 'center' },
});
