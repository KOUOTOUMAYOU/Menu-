// ═══════════════════════════════════════════════════════════
//  Splash animé — joué une fois à chaque ouverture (à froid) de l'app
//
//  Composition finale (centrée verticalement, sur fond crème) :
//      · pastille jaune          ┐
//      ( photo du plat )  ← cercle vert devenu cadre photo
//        ◖ disque orange décalé derrière (bas-droite)
//      [ logo Menu ]
//      ─── liseré kente en bas d'écran ───
//
//  Chorégraphie (~3,4 s) :
//    1. les deux cercles entrent par deux coins opposés et décrivent chacun
//       un arc : ils se croisent au centre de l'écran puis se posent ;
//    2. la photo apparaît dans le cercle supérieur (zoom + légère rotation) ;
//    3. la pastille jaune surgit, puis le logo se pose sous la photo ;
//    4. le liseré kente se déploie, puis tout s'efface en fondu.
//  Le fond est celui du splash natif (app.json) : la transition est invisible.
// ═══════════════════════════════════════════════════════════

import React, { useEffect } from 'react';
import { StyleSheet, View, useWindowDimensions } from 'react-native';
import { StatusBar } from 'expo-status-bar';
import { Image } from 'expo-image';
import { LinearGradient } from 'expo-linear-gradient';
import Reanimated, {
  Easing, runOnJS, useAnimatedStyle, useReducedMotion, useSharedValue,
  withDelay, withSpring, withTiming,
} from 'react-native-reanimated';
import { Brand } from '../constants/theme';
import { KenteStripe } from './ui';

export const SPLASH_FOND = '#FBF6EE'; // crème chaud — identique au splash natif (app.json)
const PHOTO = require('../assets/splash-plat.jpg');
const LOGO = require('../assets/logo-splash.png');
const LOGO_RATIO = 887 / 900; // largeur / hauteur de logo-splash.png

// Départ et arrivée tout en douceur, vitesse maximale au croisement
const ARC = Easing.bezier(0.45, 0, 0.15, 1);
const DOUX = Easing.bezier(0.33, 0, 0.2, 1);

const D_CERCLES = 1450;   // vol des cercles
const T_PHOTO = 1050;     // apparition de la photo
const T_PASTILLE = 1500;
const T_LOGO = 1650;
const T_KENTE = 2100;
const T_SORTIE = 2950;    // début du fondu de sortie
const D_SORTIE = 480;

// Signal « splash terminé » : ce qui doit apparaître par-dessus l'app à
// l'ouverture (ex. popup de collecte) attend la fin de l'animation.
let signalerFin: () => void = () => {};
export const finDuSplash = new Promise<void>(resolve => { signalerFin = resolve; });

type Point = { x: number; y: number };

/** Point de contrôle d'une courbe de Bézier quadratique P0 → P2 qui passe
 *  par `croisement` à mi-parcours : B(½) = ¼·P0 + ½·P1 + ¼·P2. */
const controle = (p0: Point, p2: Point, croisement: Point): Point => ({
  x: 2 * croisement.x - (p0.x + p2.x) / 2,
  y: 2 * croisement.y - (p0.y + p2.y) / 2,
});

export function AnimatedSplash({ onFinish: onFinishProp }: { onFinish: () => void }) {
  const onFinish = () => { signalerFin(); onFinishProp(); };
  const { width: W, height: H } = useWindowDimensions();
  const reduceMotion = useReducedMotion();

  // ─── Mise en page ─────────────────────────────────────────
  // Unité de base : s'adapte aux petits écrans comme aux tablettes.
  const U = Math.min(W, H * 0.48, 520);
  const D = U * 0.66;                      // diamètre des cercles
  const R = D / 2;
  const logoL = U * 0.7;                   // largeur du logo
  const logoH = logoL / LOGO_RATIO;
  const ecart = U * 0.11;                  // entre photo (et son disque) et logo
  const hauteurBloc = D + ecart + logoH;
  const haut = (H - hauteurBloc) / 2 - H * 0.02; // centrage optique (un peu au-dessus)

  const photo: Point = { x: W / 2, y: haut + R };
  const disque: Point = { x: photo.x + D * 0.11, y: photo.y + D * 0.09 };
  const pastille = { x: photo.x - R * 0.82, y: photo.y - R * 0.78, d: U * 0.1 };
  const logoY = haut + D + ecart;
  const centre: Point = { x: W / 2, y: H / 2 };

  // Trajectoires : orange depuis le coin haut-gauche, vert depuis le bas-droite
  const o0: Point = { x: -R * 1.2, y: -R * 1.2 };
  const v0: Point = { x: W + R * 1.2, y: H + R * 1.2 };
  const o1 = controle(o0, disque, { x: centre.x - R * 0.25, y: centre.y + R * 0.15 });
  const v1 = controle(v0, photo, { x: centre.x + R * 0.25, y: centre.y - R * 0.15 });

  const vol = useSharedValue(0);
  const revele = useSharedValue(0);
  const pop = useSharedValue(0);
  const logo = useSharedValue(0);
  const kente = useSharedValue(0);
  const sortie = useSharedValue(1);

  useEffect(() => {
    const fin = (ok?: boolean) => { 'worklet'; if (ok) runOnJS(onFinish)(); };
    if (reduceMotion) {
      // Accessibilité : composition finale directement, simple fondu
      vol.value = 1; revele.value = 1; pop.value = 1; kente.value = 1;
      logo.value = withTiming(1, { duration: 300 });
      sortie.value = withDelay(1100, withTiming(0, { duration: 300 }, fin));
      return;
    }
    vol.value = withTiming(1, { duration: D_CERCLES, easing: ARC });
    revele.value = withDelay(T_PHOTO, withTiming(1, { duration: 1100, easing: DOUX }));
    pop.value = withDelay(T_PASTILLE, withSpring(1, { damping: 11, stiffness: 160 }));
    logo.value = withDelay(T_LOGO, withSpring(1, { damping: 16, stiffness: 110, mass: 0.9 }));
    kente.value = withDelay(T_KENTE, withTiming(1, { duration: 650, easing: DOUX }));
    sortie.value = withDelay(T_SORTIE, withTiming(0, { duration: D_SORTIE, easing: DOUX }, fin));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Position sur l'arc (Bézier quadratique) + échelle : les cercles volent
  // plus grands puis se posent à leur taille finale.
  const styleArc = (p0: Point, p1: Point, p2: Point) => () => {
    'worklet';
    const t = vol.value;
    const a = (1 - t) * (1 - t), b = 2 * (1 - t) * t, c = t * t;
    return {
      opacity: Math.min(1, t * 4),
      transform: [
        { translateX: a * p0.x + b * p1.x + c * p2.x - R },
        { translateY: a * p0.y + b * p1.y + c * p2.y - R },
        { scale: 1.45 - 0.45 * t },
      ],
    };
  };
  const styleOrange = useAnimatedStyle(styleArc(o0, o1, disque));
  const styleVert = useAnimatedStyle(styleArc(v0, v1, photo));
  const stylePhoto = useAnimatedStyle(() => ({
    opacity: revele.value,
    transform: [{ scale: 1.3 - 0.3 * revele.value }, { rotate: `${(1 - revele.value) * -14}deg` }],
  }));
  const styleBordure = useAnimatedStyle(() => ({ borderColor: `rgba(255,255,255,${revele.value})` }));
  const stylePastille = useAnimatedStyle(() => ({
    opacity: Math.min(1, pop.value * 2),
    transform: [{ scale: pop.value }],
  }));
  const styleLogo = useAnimatedStyle(() => ({
    opacity: Math.min(1, logo.value * 1.6),
    transform: [{ translateY: (1 - logo.value) * U * 0.06 }, { scale: 0.94 + 0.06 * logo.value }],
  }));
  const styleKente = useAnimatedStyle(() => ({
    opacity: kente.value,
    transform: [{ scaleX: kente.value }],
  }));
  const styleSortie = useAnimatedStyle(() => ({
    opacity: sortie.value,
    transform: [{ scale: 1 + (1 - sortie.value) * 0.04 }],
  }));

  const cercle = { width: D, height: D, borderRadius: R };

  return (
    <Reanimated.View style={[StyleSheet.absoluteFill, styles.racine, styleSortie]} pointerEvents="none">
      <StatusBar style="dark" />
      {/* Halo chaud en haut : donne de la profondeur au fond uni */}
      <LinearGradient
        colors={['#FFE9D2', SPLASH_FOND]}
        start={{ x: 0.5, y: 0 }} end={{ x: 0.5, y: 0.6 }}
        style={StyleSheet.absoluteFill}
      />

      {/* Disque orange — finit décalé derrière la photo */}
      <Reanimated.View style={[styles.cercle, cercle, styleOrange]}>
        <LinearGradient
          colors={[Brand.accentTop, Brand.accentBot]}
          start={{ x: 0.15, y: 0 }} end={{ x: 0.85, y: 1 }}
          style={StyleSheet.absoluteFill}
        />
      </Reanimated.View>

      {/* Cercle vert — devient le cadre de la photo */}
      <Reanimated.View style={[styles.cercle, styles.ombre, cercle, styleVert]}>
        <Reanimated.View style={[StyleSheet.absoluteFill, styles.cadre, { borderRadius: R }, styleBordure]}>
          <LinearGradient colors={[Brand.green, Brand.greenDark]} start={{ x: 0, y: 0 }} end={{ x: 1, y: 1 }} style={StyleSheet.absoluteFill} />
          <Reanimated.View style={[StyleSheet.absoluteFill, stylePhoto]}>
            <Image source={PHOTO} style={StyleSheet.absoluteFill} contentFit="cover" />
          </Reanimated.View>
        </Reanimated.View>
      </Reanimated.View>

      {/* Pastille jaune */}
      <Reanimated.View style={[
        styles.pastille,
        { width: pastille.d, height: pastille.d, borderRadius: pastille.d / 2, left: pastille.x - pastille.d / 2, top: pastille.y - pastille.d / 2 },
        stylePastille,
      ]} />

      {/* Logo */}
      <Reanimated.View style={[{ position: 'absolute', left: (W - logoL) / 2, top: logoY }, styleLogo]}>
        <Image source={LOGO} style={{ width: logoL, height: logoH }} contentFit="contain" />
      </Reanimated.View>

      {/* Liseré kente */}
      <Reanimated.View style={[styles.kente, styleKente]}>
        <KenteStripe height={5} />
      </Reanimated.View>
    </Reanimated.View>
  );
}

const styles = StyleSheet.create({
  racine: { backgroundColor: SPLASH_FOND, overflow: 'hidden', zIndex: 1000, elevation: 1000 },
  cercle: { position: 'absolute', left: 0, top: 0, overflow: 'hidden' },
  ombre: {
    overflow: 'visible', backgroundColor: Brand.greenDark, // fond requis pour l'ombre Android
    shadowColor: '#5a2a0a', shadowOpacity: 0.28, shadowRadius: 26, shadowOffset: { width: 0, height: 16 },
    elevation: 12,
  },
  cadre: { overflow: 'hidden', borderWidth: 5 },
  pastille: { position: 'absolute', backgroundColor: Brand.yellow },
  kente: { position: 'absolute', left: 0, right: 0, bottom: 0 },
});
