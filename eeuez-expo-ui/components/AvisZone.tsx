// ═══════════════════════════════════════════════════════════
//  Message affiché quand le client ne peut pas être servi dans son pays :
//  aucun restaurant dans son pays, ou ni position, ni ville, ni pays connus.
//  Les listes montrent alors les plus proches / populaires de partout.
// ═══════════════════════════════════════════════════════════

import React from 'react';
import { View, Text, StyleSheet } from 'react-native';
import { MapPinOff } from 'lucide-react-native';
import { Brand, Radius } from '../constants/theme';
import { useApp } from '../context/AppContext';
import { bodyFont } from './ui';

export function AvisZone({ style }: { style?: object }) {
  const { colors, zoneEtat } = useApp();
  if (zoneEtat === 'ok') return null;
  const texte = zoneEtat === 'vide'
    ? 'MENU n’est pas encore disponible dans votre pays. Voici les restaurants les plus proches.'
    : 'Activez votre position ou indiquez votre ville dans votre profil pour voir les restaurants près de chez vous.';
  return (
    <View style={[styles.carte, { backgroundColor: colors.surface, borderColor: colors.border }, style]}>
      <MapPinOff size={18} color={Brand.accentLight} strokeWidth={2.2} />
      <Text style={[bodyFont(12.5, '600'), { color: colors.muted, flex: 1 }]}>{texte}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  carte: {
    flexDirection: 'row', alignItems: 'center', gap: 10,
    padding: 12, borderRadius: Radius.lg, borderWidth: 1, marginTop: 18,
  },
});
