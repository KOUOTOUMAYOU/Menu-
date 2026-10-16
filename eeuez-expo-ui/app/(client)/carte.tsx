// ═══════════════════════════════════════════════════════════
//  Carte — vraie carte interactive (OpenStreetMap / Leaflet en WebView)
//  Restaurants géolocalisés, classés par le moteur de suggestion.
// ═══════════════════════════════════════════════════════════

import React, { useMemo, useRef, useState } from 'react';
import { View, Text, StyleSheet } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { LinearGradient } from 'expo-linear-gradient';
import { useRouter } from 'expo-router';
import { MapPin, Sun, Moon, Star, Bike, Timer, Store, LocateFixed, UtensilsCrossed } from 'lucide-react-native';
import { Brand, Radius, glow } from '../../constants/theme';
import { useApp } from '../../context/AppContext';
import { formatPrice, formatKm, type Resto } from '../../data/menuData';
import { DishTile, PressableScale, IconButton, displayFont, bodyFont } from '../../components/ui';
import { LeafletRestaurantsMap, type LeafletRestosHandle, type RestoMarker } from '../../components/LeafletRestaurantsMap';

// Centre par défaut : Douala (Akwa)
const DEFAULT_CENTER = { latitude: 4.05, longitude: 9.70 };

export default function CarteScreen() {
  const { colors, mode, toggleTheme, restaurants, recoRestos, dishesOfResto, dishById, userLoc } = useApp();
  const router = useRouter();
  const mapRef = useRef<LeafletRestosHandle>(null);
  const [selId, setSelId] = useState<number | null>(null);

  // Distances/ETA calculées par le moteur de recommandation
  const recoById = useMemo(
    () => new Map(recoRestos.map(r => [r.id, r])),
    [recoRestos],
  );
  // Restos affichables (coordonnées présentes)
  const located = useMemo(
    () => restaurants.filter(r => r.latitude != null && r.longitude != null),
    [restaurants],
  );

  // Marqueurs pour la carte Leaflet (photo + note + couleurs du dégradé).
  const markers = useMemo<RestoMarker[]>(
    () => located.map(r => ({
      id: r.id,
      lat: r.latitude as number,
      lon: r.longitude as number,
      image: r.image ?? null,
      rating: r.rating,
      c1: r.grad?.[0] ?? Brand.accent,
      c2: r.grad?.[1] ?? Brand.accentBot,
    })),
    [located],
  );

  const initialLat = userLoc?.lat ?? DEFAULT_CENTER.latitude;
  const initialLng = userLoc?.lon ?? DEFAULT_CENTER.longitude;

  const sel = selId != null ? located.find(r => r.id === selId) ?? null : null;
  const selReco = sel ? recoById.get(sel.id) : undefined;
  // Plat du jour réel du restaurant (défini dans le workspace), sinon 1er plat
  const selDish = sel
    ? ((sel.platDuJourId ? dishById(sel.platDuJourId) : undefined) ?? dishesOfResto(sel.id)[0] ?? null)
    : null;
  const selDistance = selReco?.distanceKm ?? sel?.distanceKm ?? null;
  const selEta = selReco?.etaMin ?? (sel ? sel.tempsLivraison : null);

  const selectResto = (r: Resto) => {
    setSelId(r.id);
    if (r.latitude != null && r.longitude != null) {
      mapRef.current?.animateTo(r.latitude, r.longitude, 15);
    }
  };

  // Sélection via un tap sur un pin de la carte (remontée par la WebView).
  const onMapSelect = (id: number | null) => {
    if (id == null) { setSelId(null); return; }
    const r = located.find(x => x.id === id);
    if (r) selectResto(r);
  };

  const recenter = () => {
    mapRef.current?.recenter(initialLat, initialLng);
  };

  return (
    <View style={{ flex: 1, backgroundColor: colors.page }}>
      <LeafletRestaurantsMap
        ref={mapRef}
        markers={markers}
        initialLat={initialLat}
        initialLng={initialLng}
        dark={mode === 'dark'}
        selectedId={selId}
        onSelect={onMapSelect}
      />

      {/* Header overlay */}
      <SafeAreaView edges={['top']} pointerEvents="box-none">
        <View style={styles.header}>
          <View style={[styles.locPill, { backgroundColor: colors.nav, borderColor: colors.border }]}>
            <MapPin size={16} color={Brand.accentLight} strokeWidth={2.3} />
            <Text style={[bodyFont(13.5, '700'), { color: colors.text }]}>
              {userLoc ? 'Autour de vous' : 'Douala (position inconnue)'}
            </Text>
          </View>
          <IconButton Icon={LocateFixed} onPress={recenter} colors={colors} size={48} color={Brand.accentLight} />
          <IconButton Icon={mode === 'dark' ? Sun : Moon} onPress={toggleTheme} colors={colors} size={48} />
        </View>
      </SafeAreaView>

      {/* Fiche restaurant sélectionné */}
      {sel && (
        <View style={[styles.card, { backgroundColor: colors.nav, borderColor: colors.border }, glow(colors.shadow, 40)]}>
          <View style={styles.cardHead}>
            <DishTile Icon={sel.icon} grad={sel.grad} image={sel.image} size={88} iconSize={40} radius={18} />
            <View style={{ flex: 1 }}>
              <View style={styles.row}>
                <Text style={[displayFont(17, '800'), { color: colors.text, flex: 1 }]}>{sel.name}</Text>
                <View style={styles.row}>
                  <Star size={12} color={Brand.yellow} fill={Brand.yellow} strokeWidth={0} />
                  <Text style={[bodyFont(11.5, '800'), { color: Brand.yellow, marginLeft: 3 }]}>{sel.rating}</Text>
                </View>
              </View>
              <Text numberOfLines={2} style={[bodyFont(11.5, '500'), { color: colors.muted, marginTop: 3 }]}>{sel.cuisine} · {sel.bio}</Text>
              <View style={[styles.row, { gap: 14, marginTop: 9 }]}>
                <View style={styles.row}>
                  <Bike size={13} color="#8fd6a8" strokeWidth={2.3} />
                  <Text style={[bodyFont(11.5, '700'), { color: '#8fd6a8', marginLeft: 4 }]}>{formatKm(selDistance)}</Text>
                </View>
                {selEta != null && (
                  <View style={styles.row}>
                    <Timer size={13} color={Brand.accentLight} strokeWidth={2.3} />
                    <Text style={[bodyFont(11.5, '700'), { color: Brand.accentLight, marginLeft: 4 }]}>{selEta} min</Text>
                  </View>
                )}
              </View>
            </View>
          </View>

          {/* Plat du jour */}
          {selDish && (
            <View style={[styles.dishJour, { backgroundColor: colors.surface, borderColor: colors.border }]}>
              <DishTile Icon={selDish.icon} grad={selDish.grad} image={selDish.image} size={52} iconSize={24} radius={14} />
              <View style={{ flex: 1 }}>
                <Text style={[bodyFont(10, '800'), { color: Brand.yellow, letterSpacing: 0.8 }]}>PLAT DU JOUR</Text>
                <Text numberOfLines={1} style={[displayFont(14.5, '700'), { color: colors.text, marginTop: 2 }]}>{selDish.name}</Text>
              </View>
              <Text style={[displayFont(15, '800'), { color: Brand.accentLight }]}>{formatPrice(selDish.price, selDish.devise)}</Text>
            </View>
          )}

          <View style={styles.cardActions}>
            {/* Bouton principal : ouvrir la fiche resto (pleine largeur, lisible) */}
            <PressableScale onPress={() => router.push(`/resto/${sel.id}`)} style={{ flex: 1 }}>
              <LinearGradient colors={[Brand.accentTop, Brand.accentBot]} start={{ x: 0, y: 0 }} end={{ x: 1, y: 1 }} style={[styles.seeDish, glow(Brand.accent, 14)]}>
                <Store size={18} color="#fff" strokeWidth={2.4} />
                <Text style={[bodyFont(14, '800'), { color: '#fff' }]}>Voir le restaurant</Text>
              </LinearGradient>
            </PressableScale>
            {/* Accès rapide au plat du jour → icône */}
            {selDish && (
              <PressableScale onPress={() => router.push(`/dish/${selDish.id}`)}>
                <View style={[styles.iconAction, { backgroundColor: colors.surface, borderColor: colors.border }]}>
                  <UtensilsCrossed size={20} color={Brand.accentLight} strokeWidth={2.3} />
                </View>
              </PressableScale>
            )}
          </View>
        </View>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center' },
  pinWrap: { alignItems: 'center', paddingTop: 12 },
  pin: {
    width: 46, height: 46, borderRadius: 23, borderBottomLeftRadius: 4, borderWidth: 2.5,
    transform: [{ rotate: '45deg' }], alignItems: 'center', justifyContent: 'center', overflow: 'hidden',
  },
  pinImg: { width: 40, height: 40, borderRadius: 20 },
  pinTip: { width: 6, height: 6, borderRadius: 3, backgroundColor: 'rgba(0,0,0,0.35)', marginTop: 3 },
  pinBadge: {
    position: 'absolute', top: 0, right: -12, zIndex: 5,
    flexDirection: 'row', alignItems: 'center', gap: 2,
    paddingHorizontal: 5, paddingVertical: 2, borderRadius: Radius.pill,
    backgroundColor: '#0b100d', borderWidth: 1.5,
  },
  pinBadgeTxt: { color: Brand.yellow, fontSize: 9, fontWeight: '800' },
  header: {
    flexDirection: 'row', alignItems: 'center', gap: 10,
    paddingHorizontal: 16, paddingTop: 8,
  },
  locPill: {
    flex: 1, flexDirection: 'row', alignItems: 'center', gap: 10,
    paddingHorizontal: 16, paddingVertical: 13, borderRadius: Radius.pill, borderWidth: 1,
  },
  card: {
    position: 'absolute', left: 14, right: 14, bottom: 100, zIndex: 25,
    borderRadius: 26, borderWidth: 1, overflow: 'hidden',
  },
  cardHead: { flexDirection: 'row', gap: 14, padding: 14 },
  dishJour: {
    flexDirection: 'row', alignItems: 'center', gap: 12,
    marginHorizontal: 14, padding: 12, borderRadius: 18, borderWidth: 1,
  },
  cardActions: { flexDirection: 'row', gap: 10, padding: 14, alignItems: 'center' },
  seeDish: { flexDirection: 'row', gap: 8, paddingVertical: 14, borderRadius: Radius.pill, alignItems: 'center', justifyContent: 'center' },
  iconAction: { width: 52, height: 52, borderRadius: Radius.pill, borderWidth: 1, alignItems: 'center', justifyContent: 'center' },
});
