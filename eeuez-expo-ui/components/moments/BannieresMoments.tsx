// ═══════════════════════════════════════════════════════════
//  Section « bannières horaires » de l'accueil (sous « Pour vous »).
//
//  · liste candidate chargée depuis l'API (ciblage géo + période) ;
//  · l'app retient celles de l'instant à l'heure du téléphone et
//    re-vérifie toutes les 30 s : la bannière change toute seule à 12h ;
//  · plusieurs bannières → carrousel qui défile ; aucune → rien.
//  Un clic ouvre /moment/[id] : les plats des moments de la bannière.
// ═══════════════════════════════════════════════════════════

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  NativeScrollEvent, NativeSyntheticEvent, ScrollView, StyleSheet, Text, View, useWindowDimensions,
} from 'react-native';
import { useRouter } from 'expo-router';
import { useFocusEffect } from '@react-navigation/native';
import { Image } from 'expo-image';
import { LinearGradient } from 'expo-linear-gradient';
import Reanimated, { FadeIn, FadeOut, useAnimatedStyle, useSharedValue, withTiming } from 'react-native-reanimated';
import { ArrowRight, Clock } from 'lucide-react-native';
import { Brand, hexToRgba } from '../../constants/theme';
import { useApp } from '../../context/AppContext';
import { categoryIcon } from '../../lib/categoryIcons';
import { deviceCountry } from '../../lib/geo';
import { estActiveA, formatHeure } from '../../lib/moments';
import { fetchBannieresMoments, statBanniereMoment } from '../../services/moments';
import type { BanniereMomentDTO } from '../../services/dto';
import { PressableScale, bodyFont, displayFont } from '../ui';
import { AnimationMoment } from './AnimationsMoment';

const HAUTEUR = 158;
const RECHARGE_MIN_MS = 5 * 60 * 1000;

// Cache partagé avec la page /moment/[id] (évite un rechargement au clic)
export const cacheBannieresMoments = new Map<number, BanniereMomentDTO>();
// Affichage compté une fois par bannière et par ouverture de l'app
const affichagesComptes = new Set<number>();
// L'en-tête de l'accueil peut se remonter : on garde la dernière liste et
// l'heure du chargement au niveau du module pour éviter tout clignotement.
let derniereListe: BanniereMomentDTO[] = [];
let dernierChargement = 0;
let derniereCible = '';

export function SectionBannieresMoments() {
  const { user, userLoc } = useApp();
  const [liste, setListe] = useState<BanniereMomentDTO[]>(derniereListe);
  const [maintenant, setMaintenant] = useState(() => new Date());

  const charger = useCallback(async () => {
    const params = {
      pays: user?.pays_code || deviceCountry() || undefined,
      ville: user?.ville || undefined,
      lat: userLoc?.lat, lon: userLoc?.lon,
    };
    // Rechargé au plus toutes les 5 min, ou dès que le ciblage change
    // (ville du compte, position connue plus tard…)
    const cle = JSON.stringify(params);
    if (cle === derniereCible && Date.now() - dernierChargement < RECHARGE_MIN_MS) return;
    try {
      const data = await fetchBannieresMoments(params);
      derniereCible = cle;
      dernierChargement = Date.now();
      derniereListe = data;
      data.forEach(b => cacheBannieresMoments.set(b.id, b));
      setListe(data);
    } catch { /* hors ligne : on garde la liste précédente */ }
  }, [user?.pays_code, user?.ville, userLoc?.lat, userLoc?.lon]);

  useFocusEffect(useCallback(() => {
    setMaintenant(new Date());
    charger();
  }, [charger]));
  // Bascule d'une plage horaire à l'autre sans action du client
  useEffect(() => {
    const t = setInterval(() => setMaintenant(new Date()), 30000);
    return () => clearInterval(t);
  }, []);

  const actives = useMemo(() => liste.filter(b => estActiveA(b, maintenant)), [liste, maintenant]);
  if (!actives.length) return null;
  return <Carrousel bannieres={actives} />;
}

function Carrousel({ bannieres }: { bannieres: BanniereMomentDTO[] }) {
  const { width } = useWindowDimensions();
  // Largeur réelle du conteneur (sur le web l'app tient dans une colonne
  // plus étroite que la fenêtre) ; repli : écran moins les marges de l'accueil.
  const [mesure, setMesure] = useState<number | null>(null);
  const largeur = mesure ?? width - 40;
  const [index, setIndex] = useState(0);
  const scroll = useRef<ScrollView>(null);
  const cle = bannieres.map(b => b.id).join(',');

  useEffect(() => { setIndex(0); scroll.current?.scrollTo({ x: 0, animated: false }); }, [cle]);
  useEffect(() => {
    const b = bannieres[index];
    if (b && !affichagesComptes.has(b.id)) { affichagesComptes.add(b.id); statBanniereMoment(b.id, 'affichage'); }
  }, [index, bannieres]);
  // Défilement automatique
  useEffect(() => {
    if (bannieres.length < 2) return;
    const t = setInterval(() => {
      setIndex(i => {
        const suivant = (i + 1) % bannieres.length;
        scroll.current?.scrollTo({ x: suivant * (largeur + 12), animated: true });
        return suivant;
      });
    }, 6500);
    return () => clearInterval(t);
  }, [bannieres.length, largeur, cle]);

  const onFin = (e: NativeSyntheticEvent<NativeScrollEvent>) =>
    setIndex(Math.round(e.nativeEvent.contentOffset.x / (largeur + 12)));

  return (
    <Reanimated.View
      key={cle} entering={FadeIn.duration(450)} exiting={FadeOut.duration(250)} style={{ marginTop: 22 }}
      onLayout={e => { const w = Math.round(e.nativeEvent.layout.width); if (w && w !== mesure) setMesure(w); }}
    >
      {bannieres.length === 1 ? (
        <CarteBanniere banniere={bannieres[0]} largeur={largeur} />
      ) : (
        <>
          <ScrollView
            ref={scroll} horizontal pagingEnabled={false} snapToInterval={largeur + 12} decelerationRate="fast"
            showsHorizontalScrollIndicator={false} onMomentumScrollEnd={onFin}
            contentContainerStyle={{ gap: 12 }}
          >
            {bannieres.map(b => <CarteBanniere key={b.id} banniere={b} largeur={largeur} />)}
          </ScrollView>
          <View style={styles.points}>
            {bannieres.map((b, i) => <Point key={b.id} actif={i === index} />)}
          </View>
        </>
      )}
    </Reanimated.View>
  );
}

function Point({ actif }: { actif: boolean }) {
  const v = useSharedValue(actif ? 1 : 0);
  useEffect(() => { v.value = withTiming(actif ? 1 : 0, { duration: 250 }); }, [actif, v]);
  const style = useAnimatedStyle(() => ({
    width: 6 + v.value * 12,
    backgroundColor: v.value > 0.5 ? Brand.accent : 'rgba(120,120,120,0.35)',
  }));
  return <Reanimated.View style={[styles.point, style]} />;
}

/** Fond (image / couleur / dégradé) commun à la bannière et à la page. */
export function FondBanniere({ banniere: b, voileHorizontal = true }: { banniere: BanniereMomentDTO; voileHorizontal?: boolean }) {
  const voile = (b.fond_type === 'image' ? b.voile_opacite : Math.min(25, b.voile_opacite / 2)) / 100;
  return (
    <>
      {b.fond_type === 'image' && b.fond_image ? (
        <Image source={{ uri: b.fond_image }} style={StyleSheet.absoluteFill} contentFit="cover" transition={300} cachePolicy="memory-disk" />
      ) : b.fond_type === 'couleur' ? (
        <View style={[StyleSheet.absoluteFill, { backgroundColor: b.fond_couleur }]} />
      ) : (
        <LinearGradient colors={[b.fond_degrade_debut, b.fond_degrade_fin]} start={{ x: 0, y: 0 }} end={{ x: 1, y: 1 }} style={StyleSheet.absoluteFill} />
      )}
      {voile > 0 && (
        <LinearGradient
          colors={[hexToRgba('#000000', voile), hexToRgba('#000000', voile * 0.35), 'transparent']}
          locations={[0, 0.7, 1]}
          start={voileHorizontal ? { x: 0, y: 0.5 } : { x: 0.5, y: 1 }}
          end={voileHorizontal ? { x: 1, y: 0.5 } : { x: 0.5, y: 0 }}
          style={StyleSheet.absoluteFill}
        />
      )}
    </>
  );
}

export const reglagesDe = (b: BanniereMomentDTO) => ({
  animation: b.animation, c1: b.anim_couleur_1, c2: b.anim_couleur_2,
  vitesse: b.anim_vitesse, intensite: b.anim_intensite, position: b.anim_position,
});

function CarteBanniere({ banniere: b, largeur }: { banniere: BanniereMomentDTO; largeur: number }) {
  const router = useRouter();
  const Icone = categoryIcon(b.icone);
  const ouvrir = () => {
    statBanniereMoment(b.id, 'clic');
    router.push(`/moment/${b.id}`);
  };
  return (
    <PressableScale onPress={ouvrir} scaleTo={0.97}>
      <View style={[styles.carte, { width: largeur }]}>
        <FondBanniere banniere={b} />
        <AnimationMoment reglages={reglagesDe(b)} />
        <View style={[styles.contenu, b.anim_position === 'gauche' && styles.contenuDroite]}>
          <View style={styles.ligneHaut}>
            {(!!b.badge || Icone) && (
              <View style={styles.badge}>
                {Icone && <Icone size={12} color={b.texte_couleur} strokeWidth={2.6} />}
                {!!b.badge && <Text style={[bodyFont(10.5, '800'), styles.badgeTexte, { color: b.texte_couleur }]}>{b.badge}</Text>}
              </View>
            )}
            <View style={styles.horaire}>
              <Clock size={10} color={hexToRgba(b.texte_couleur, 0.85)} strokeWidth={2.6} />
              <Text style={[bodyFont(10.5, '700'), { color: hexToRgba(b.texte_couleur, 0.85) }]}>
                {formatHeure(b.heure_debut)} – {formatHeure(b.heure_fin)}
              </Text>
            </View>
          </View>
          <Text numberOfLines={2} style={[displayFont(21, '800'), styles.titre, { color: b.texte_couleur }]}>{b.titre}</Text>
          {!!b.sous_titre && (
            <Text numberOfLines={2} style={[bodyFont(12, '600'), { color: hexToRgba(b.texte_couleur, 0.85), lineHeight: 16 }]}>{b.sous_titre}</Text>
          )}
          <View style={[styles.bouton, { backgroundColor: b.bouton_fond_couleur }]}>
            <Text style={[bodyFont(12, '800'), { color: b.bouton_texte_couleur }]}>{b.bouton_texte}</Text>
            <ArrowRight size={13} color={b.bouton_texte_couleur} strokeWidth={2.8} />
          </View>
        </View>
      </View>
    </PressableScale>
  );
}

const styles = StyleSheet.create({
  carte: {
    height: HAUTEUR, borderRadius: 24, overflow: 'hidden',
    shadowColor: '#000', shadowOpacity: 0.22, shadowRadius: 16, shadowOffset: { width: 0, height: 8 }, elevation: 6,
    backgroundColor: '#222',
  },
  contenu: { position: 'absolute', left: 18, top: 14, bottom: 14, right: '38%', justifyContent: 'center', gap: 5 },
  contenuDroite: { left: '38%', right: 18 },
  ligneHaut: { flexDirection: 'row', alignItems: 'center', gap: 6, flexWrap: 'wrap' },
  badge: {
    flexDirection: 'row', alignItems: 'center', gap: 4, paddingHorizontal: 9, paddingVertical: 4,
    borderRadius: 999, backgroundColor: 'rgba(255,255,255,0.2)',
  },
  badgeTexte: { textTransform: 'uppercase', letterSpacing: 0.3 },
  horaire: { flexDirection: 'row', alignItems: 'center', gap: 3 },
  titre: { lineHeight: 24, textShadowColor: 'rgba(0,0,0,0.25)', textShadowRadius: 8, textShadowOffset: { width: 0, height: 2 } },
  bouton: {
    alignSelf: 'flex-start', flexDirection: 'row', alignItems: 'center', gap: 5, marginTop: 4,
    paddingHorizontal: 13, paddingVertical: 7, borderRadius: 999,
    shadowColor: '#000', shadowOpacity: 0.18, shadowRadius: 8, shadowOffset: { width: 0, height: 4 }, elevation: 3,
  },
  points: { flexDirection: 'row', justifyContent: 'center', gap: 5, marginTop: 10 },
  point: { height: 6, borderRadius: 3 },
});
