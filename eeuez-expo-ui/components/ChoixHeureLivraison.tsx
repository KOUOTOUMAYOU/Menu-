// ═══════════════════════════════════════════════════════════
//  Panier : « Dès que possible » ou heure programmée, par restaurant.
//  Les heures proposées viennent du serveur (GET /client/creneaux/) ;
//  hors créneau, le client DOIT en choisir une pour payer ce restaurant.
// ═══════════════════════════════════════════════════════════

import React, { useEffect, useState } from 'react';
import { View, Text, StyleSheet, Modal, ScrollView, Pressable } from 'react-native';
import { CalendarClock, Zap, X } from 'lucide-react-native';
import { Brand } from '../constants/theme';
import { useApp, type CartGroup } from '../context/AppContext';
import { PressableScale, bodyFont, displayFont } from './ui';
import { heureIso, quandIso } from '../lib/creneaux';

const capitaliser = (t: string) => t.charAt(0).toUpperCase() + t.slice(1);

export function ChoixHeureLivraison({ group }: { group: CartGroup }) {
  const { colors, programmerGroupe } = useApp();
  const [ouvert, setOuvert] = useState(false);
  const { creneaux, livrableMaintenant, heureProgrammee, heureRequise, emporter } = group;
  // Créneaux pas encore chargés (ou ancien serveur) : rien à choisir, dès que possible.
  if (!creneaux) return null;
  if (!creneaux.jours.length && livrableMaintenant) return null;

  const nom = group.resto?.name ?? creneaux.restaurant_nom;
  const verbe = emporter ? 'Retrait' : 'Livraison';
  const prochain = creneaux.prochain_creneau ? quandIso(creneaux.prochain_creneau) : '';

  return (
    <View style={[styles.bloc, {
      backgroundColor: heureRequise ? Brand.yellow + '14' : colors.surface,
      borderColor: heureRequise ? Brand.yellow + '66' : colors.border,
    }]}>
      {!livrableMaintenant && (
        <Text style={[bodyFont(12, '600'), { color: colors.text, marginBottom: 8 }]}>
          {creneaux.jours.length
            ? `${nom} ne ${emporter ? 'sert' : 'livre'} pas ces plats en ce moment${prochain ? ` (prochain créneau : ${prochain})` : ''}. Choisissez une heure pour commander maintenant.`
            : `${nom} ne peut pas ${emporter ? 'préparer' : 'livrer'} ces plats dans les 7 prochains jours.`}
        </Text>
      )}
      {creneaux.jours.length > 0 && (
        <View style={styles.options}>
          {livrableMaintenant && (
            <Option
              actif={!heureProgrammee} Icone={Zap}
              texte={`Dès que possible · ~${creneaux.delai_minutes} min`}
              onPress={() => programmerGroupe(group.cle, null)}
            />
          )}
          <Option
            actif={!!heureProgrammee} Icone={CalendarClock}
            texte={heureProgrammee ? capitaliser(quandIso(heureProgrammee)) : 'Programmer'}
            onPress={() => setOuvert(true)}
          />
        </View>
      )}
      {ouvert && (
        <SelecteurHeure
          group={group}
          titre={`${verbe} — ${nom}`}
          onFermer={() => setOuvert(false)}
          onChoisir={iso => { programmerGroupe(group.cle, iso); setOuvert(false); }}
        />
      )}
    </View>
  );
}

function Option({ actif, Icone, texte, onPress }: { actif: boolean; Icone: any; texte: string; onPress: () => void }) {
  const { colors } = useApp();
  return (
    <PressableScale onPress={onPress} style={{ flexGrow: 1 }}>
      <View style={[styles.option, actif
        ? { backgroundColor: Brand.accent + '22', borderColor: Brand.accent }
        : { backgroundColor: colors.surface2, borderColor: colors.border }]}>
        <Icone size={14} color={actif ? Brand.accentLight : colors.muted} strokeWidth={2.4} />
        <Text numberOfLines={1} style={[bodyFont(12.5, '700'), { color: actif ? colors.text : colors.muted, flexShrink: 1 }]}>{texte}</Text>
      </View>
    </PressableScale>
  );
}

function SelecteurHeure({ group, titre, onFermer, onChoisir }: {
  group: CartGroup; titre: string; onFermer: () => void; onChoisir: (iso: string) => void;
}) {
  const { colors } = useApp();
  const jours = group.creneaux?.jours ?? [];
  const initial = Math.max(0, jours.findIndex(j => !!group.heureProgrammee && j.heures.includes(group.heureProgrammee)));
  const [jour, setJour] = useState(initial);
  useEffect(() => { if (jour >= jours.length) setJour(0); }, [jour, jours.length]);
  const heures = jours[jour]?.heures ?? [];

  return (
    <Modal transparent animationType="slide" visible onRequestClose={onFermer}>
      <Pressable style={styles.voile} onPress={onFermer} />
      <View style={[styles.feuille, { backgroundColor: colors.page, borderColor: colors.border }]}>
        <View style={styles.feuilleTete}>
          <Text style={[displayFont(17, '800'), { color: colors.text, flex: 1 }]} numberOfLines={1}>{titre}</Text>
          <PressableScale onPress={onFermer}><X size={22} color={colors.muted} /></PressableScale>
        </View>
        <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 8, paddingBottom: 12 }}>
          {jours.map((j, i) => (
            <PressableScale key={j.date} onPress={() => setJour(i)}>
              <View style={[styles.jour, i === jour
                ? { backgroundColor: Brand.accent, borderColor: Brand.accent }
                : { backgroundColor: colors.surface, borderColor: colors.border }]}>
                <Text style={[bodyFont(12.5, '800'), { color: i === jour ? '#fff' : colors.text }]}>{j.libelle}</Text>
              </View>
            </PressableScale>
          ))}
        </ScrollView>
        <ScrollView style={{ maxHeight: 320 }} contentContainerStyle={styles.grille}>
          {heures.map(h => {
            const choisie = h === group.heureProgrammee;
            return (
              <PressableScale key={h} onPress={() => onChoisir(h)}>
                <View style={[styles.heure, choisie
                  ? { backgroundColor: Brand.accent + '22', borderColor: Brand.accent }
                  : { backgroundColor: colors.surface, borderColor: colors.border }]}>
                  <Text style={[bodyFont(13, '700'), { color: colors.text }]}>{heureIso(h)}</Text>
                </View>
              </PressableScale>
            );
          })}
        </ScrollView>
        <Text style={[bodyFont(11.5, '500'), { color: colors.faint, marginTop: 10 }]}>
          Heures du restaurant. Vous payez maintenant ; le restaurant prépare votre commande pour l'heure choisie.
        </Text>
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  bloc: { borderWidth: 1, borderRadius: 14, padding: 12, marginBottom: 6 },
  options: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  option: {
    flexDirection: 'row', alignItems: 'center', gap: 6, borderWidth: 1, borderRadius: 12,
    paddingHorizontal: 12, paddingVertical: 9,
  },
  voile: { flex: 1, backgroundColor: 'rgba(0,0,0,0.45)' },
  feuille: { borderTopLeftRadius: 22, borderTopRightRadius: 22, borderWidth: 1, padding: 18, paddingBottom: 34 },
  feuilleTete: { flexDirection: 'row', alignItems: 'center', gap: 10, marginBottom: 14 },
  jour: { borderWidth: 1, borderRadius: 999, paddingHorizontal: 14, paddingVertical: 8 },
  grille: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  heure: { borderWidth: 1, borderRadius: 10, paddingVertical: 9, width: 74, alignItems: 'center' },
});
