// ═══════════════════════════════════════════════════════════
//  Animations des bannières horaires (choisies et réglées par l'admin).
//  Pendant web pour l'aperçu admin : backend/static/js/moment_anim.js.
//
//  Toutes tournent en boucle sur le thread UI (Reanimated) et ne captent
//  aucun toucher : la bannière reste cliquable partout.
// ═══════════════════════════════════════════════════════════

import React, { useEffect, useRef, useState } from 'react';
import { StyleSheet, View, type LayoutChangeEvent } from 'react-native';
import Reanimated, {
  Easing, cancelAnimation, useAnimatedStyle, useReducedMotion, useSharedValue,
  withDelay, withRepeat, withSequence, withTiming,
} from 'react-native-reanimated';
import Svg, { Circle, Defs, Ellipse, Line, RadialGradient, Stop } from 'react-native-svg';
import { LinearGradient } from 'expo-linear-gradient';
import { hexToRgba } from '../../constants/theme';
import type { AnimationMoment } from '../../services/dto';

export interface ReglagesAnimation {
  animation: AnimationMoment;
  c1: string;   // astre / particules
  c2: string;   // rayons / étoiles / nuages
  vitesse: 'lente' | 'normale' | 'rapide';
  intensite: number;  // 1 à 3
  position: 'droite' | 'gauche';
}

const VITESSE = { lente: 1.6, normale: 1, rapide: 0.6 };
const LIN = Easing.linear;
const DOUX = Easing.inOut(Easing.sin);

/** Pseudo-aléatoire déterministe (mêmes positions à chaque rendu). */
const alea = (seed: number) => { const x = Math.sin(seed * 9301 + 49297) * 233280; return x - Math.floor(x); };

interface Ctx { w: number; h: number; k: number; r: ReglagesAnimation; n: number }

export function AnimationMoment({ reglages }: { reglages: ReglagesAnimation }) {
  const [taille, setTaille] = useState<{ w: number; h: number } | null>(null);
  const reduceMotion = useReducedMotion();
  const onLayout = (e: LayoutChangeEvent) => {
    const { width, height } = e.nativeEvent.layout;
    if (!taille || Math.abs(taille.w - width) > 1 || Math.abs(taille.h - height) > 1) setTaille({ w: width, h: height });
  };
  const intensite = Math.max(1, Math.min(3, reglages.intensite || 2));
  const ctx: Ctx | null = taille && {
    w: taille.w, h: taille.h,
    k: (VITESSE[reglages.vitesse] ?? 1) * (reduceMotion ? 3 : 1), // accessibilité : mouvement très ralenti
    r: { ...reglages, intensite }, n: intensite + 1,
  };
  return (
    <View style={StyleSheet.absoluteFill} pointerEvents="none" onLayout={onLayout}>
      {ctx && <Scene ctx={ctx} />}
    </View>
  );
}

function Scene({ ctx }: { ctx: Ctx }) {
  switch (ctx.r.animation) {
    case 'lever_soleil': return <><Halo ctx={ctx} hauteur={0.45} /><Soleil ctx={ctx} mode="lever" /></>;
    case 'soleil_zenith': return <><Soleil ctx={ctx} mode="haut" /><Nuages ctx={ctx} nombre={ctx.n} haut={0.5} /></>;
    case 'apres_midi': return <><Soleil ctx={ctx} mode="voile" /><Nuages ctx={ctx} nombre={ctx.n + 2} haut={0.1} /></>;
    case 'coucher_soleil': return <><Halo ctx={ctx} hauteur={0.55} /><Soleil ctx={ctx} mode="coucher" /><Reflets ctx={ctx} /></>;
    case 'nuit_etoilee': return <NuitEtoilee ctx={ctx} />;
    case 'vapeur': return <Vapeur ctx={ctx} />;
    case 'braises': return <><Halo ctx={ctx} hauteur={0.35} /><Particules ctx={ctx} type="braise" /></>;
    case 'confettis': return <Particules ctx={ctx} type="confetti" />;
    default: return null;
  }
}

// ─── Utilitaires d'animation ─────────────────────────────────
let compteurIds = 0;
/** Préfixe unique pour les dégradés SVG (ids globaux sur le web). */
function useUid() {
  const ref = useRef<string | null>(null);
  if (ref.current === null) { compteurIds += 1; ref.current = `ma${compteurIds}`; }
  return ref.current;
}

/** Valeur 0 → 1 en boucle (option : aller-retour). */
function useBoucle(duree: number, { delai = 0, allerRetour = false, easing = LIN } = {}) {
  const v = useSharedValue(0);
  useEffect(() => {
    v.value = withDelay(delai, withRepeat(withTiming(1, { duration: duree, easing }), -1, allerRetour));
    return () => cancelAnimation(v);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [duree, delai, allerRetour]);
  return v;
}

function Halo({ ctx, hauteur }: { ctx: Ctx; hauteur: number }) {
  return (
    <LinearGradient
      colors={[hexToRgba(ctx.r.c1, 0), hexToRgba(ctx.r.c1, 0.4)]}
      style={{ position: 'absolute', left: 0, right: 0, bottom: 0, height: ctx.h * hauteur }}
    />
  );
}

// ─── Soleil : cœur lumineux, halo qui respire, rayons qui tournent ───
function Soleil({ ctx, mode }: { ctx: Ctx; mode: 'lever' | 'haut' | 'voile' | 'coucher' }) {
  const { w, h, k, r } = ctx;
  const d = Math.min(w * (mode === 'voile' ? 0.34 : 0.42), h * (mode === 'voile' ? 0.85 : 1.05));
  const gauche = r.position === 'gauche' ? w * 0.08 : w - w * 0.08 - d;
  const hautY = { lever: h - d * 0.62, haut: -d * 0.22, voile: h * 0.04, coucher: h - d * 0.55 }[mode];

  const rotation = useBoucle(30000 * k);
  const souffle = useBoucle(2000 * k, { allerRetour: true, easing: DOUX });
  const course = useSharedValue(mode === 'lever' ? 1 : 0);
  useEffect(() => {
    if (mode === 'lever') course.value = withTiming(0, { duration: 3200 * k, easing: Easing.bezier(0.2, 0.8, 0.2, 1) });
    if (mode === 'coucher') course.value = withRepeat(withTiming(1, { duration: 9000 * k, easing: DOUX }), -1, true);
    return () => cancelAnimation(course);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode, k]);

  const styleBloc = useAnimatedStyle(() => ({
    transform: [
      { translateY: mode === 'lever' ? course.value * d * 0.75 : mode === 'coucher' ? course.value * d * 0.45 - d * 0.1 : 0 },
      { scale: mode === 'lever' ? 1 - course.value * 0.15 : 1 },
    ],
  }));
  const styleRayons = useAnimatedStyle(() => ({ transform: [{ rotate: `${rotation.value * 360}deg` }] }));
  const styleHalo = useAnimatedStyle(() => ({ opacity: 0.55 + souffle.value * 0.35, transform: [{ scale: 1 + souffle.value * 0.18 }] }));

  const uid = useUid();
  const rayons = 14;
  const D = d * 1.7; // zone des rayons
  return (
    <Reanimated.View style={[{ position: 'absolute', left: gauche, top: hautY, width: d, height: d }, styleBloc]}>
      <Reanimated.View style={[{ position: 'absolute', left: (d - D) / 2, top: (d - D) / 2, width: D, height: D }, styleRayons]}>
        <Svg width={D} height={D}>
          {Array.from({ length: rayons }, (_, i) => {
            const a = (i / rayons) * Math.PI * 2;
            const r1 = d * 0.42, r2 = D / 2 * (i % 2 ? 0.82 : 0.98);
            return (
              <Line key={i} x1={D / 2 + Math.cos(a) * r1} y1={D / 2 + Math.sin(a) * r1}
                x2={D / 2 + Math.cos(a) * r2} y2={D / 2 + Math.sin(a) * r2}
                stroke={r.c2} strokeOpacity={0.4} strokeWidth={d * 0.035} strokeLinecap="round" />
            );
          })}
        </Svg>
      </Reanimated.View>
      <Reanimated.View style={[StyleSheet.absoluteFill, { transform: [{ scale: 1.5 }] }, styleHalo]}>
        <Svg width={d} height={d}>
          <Defs>
            <RadialGradient id={`${uid}h`} cx="50%" cy="50%" r="50%">
              <Stop offset="0" stopColor={r.c1} stopOpacity={0.6} />
              <Stop offset="1" stopColor={r.c1} stopOpacity={0} />
            </RadialGradient>
          </Defs>
          <Circle cx={d / 2} cy={d / 2} r={d / 2} fill={`url(#${uid}h)`} />
        </Svg>
      </Reanimated.View>
      <Svg width={d} height={d} style={StyleSheet.absoluteFill}>
        <Defs>
          <RadialGradient id={`${uid}c`} cx="40%" cy="38%" r="60%">
            <Stop offset="0" stopColor="#ffffff" stopOpacity={0.85} />
            <Stop offset="0.55" stopColor={r.c1} stopOpacity={1} />
            <Stop offset="1" stopColor={r.c1} stopOpacity={1} />
          </RadialGradient>
        </Defs>
        <Circle cx={d / 2} cy={d / 2} r={d * 0.3} fill={`url(#${uid}c)`} />
      </Svg>
    </Reanimated.View>
  );
}

function Reflets({ ctx }: { ctx: Ctx }) {
  const { w, h, r } = ctx;
  return (
    <>
      {[0, 1, 2].map(i => (
        <View key={i} style={{
          position: 'absolute', height: 2, borderRadius: 1, bottom: h * (0.06 + i * 0.06), width: w * (0.4 - i * 0.1),
          backgroundColor: hexToRgba(r.c2, 0.5 - i * 0.12),
          [r.position === 'gauche' ? 'left' : 'right']: w * 0.06,
        }} />
      ))}
    </>
  );
}

// ─── Nuages qui traversent ───────────────────────────────────
function Nuages({ ctx, nombre, haut }: { ctx: Ctx; nombre: number; haut: number }) {
  // Zone du côté opposé au texte : un nuage blanc derrière le titre le rendrait illisible
  const zone = { ...ctx, w: ctx.w * 0.6 };
  return (
    <View style={{ position: 'absolute', top: 0, bottom: 0, width: zone.w, overflow: 'hidden', [ctx.r.position === 'gauche' ? 'left' : 'right']: 0 }}>
      {Array.from({ length: nombre }, (_, i) => <Nuage key={i} ctx={zone} i={i} haut={haut} />)}
    </View>
  );
}
function Nuage({ ctx, i, haut }: { ctx: Ctx; i: number; haut: number }) {
  const { w, h, k, r } = ctx;
  const l = 50 + alea(i + 3) * 40;
  const duree = (26 + i * 7) * 1000 * k;
  const t = useBoucle(duree);
  const depart = alea(i + 9); // position de départ différente pour chaque nuage
  const style = useAnimatedStyle(() => {
    const p = (t.value + depart) % 1;
    return { transform: [{ translateX: -l * 1.2 + p * (w + l * 2.4) }] };
  });
  return (
    <Reanimated.View style={[{ position: 'absolute', top: h * (haut + alea(i) * 0.35), width: l, height: l * 0.38, opacity: 0.55 + alea(i + 1) * 0.35 }, style]}>
      <View style={{ ...StyleSheet.absoluteFillObject, borderRadius: 999, backgroundColor: r.c2 }} />
      <View style={{ position: 'absolute', left: l * 0.18, bottom: l * 0.11, width: l * 0.45, height: l * 0.45, borderRadius: l, backgroundColor: r.c2 }} />
      <View style={{ position: 'absolute', left: l * 0.45, bottom: l * 0.08, width: l * 0.36, height: l * 0.36, borderRadius: l, backgroundColor: r.c2 }} />
    </Reanimated.View>
  );
}

// ─── Nuit : lune qui flotte, étoiles qui scintillent, étoiles filantes ───
function NuitEtoilee({ ctx }: { ctx: Ctx }) {
  const { w, h, k, r } = ctx;
  const uid = useUid();
  const nb = [14, 26, 40][r.intensite - 1];
  const d = Math.min(w * 0.26, h * 0.62);
  const flotte = useBoucle(3000 * k, { allerRetour: true, easing: DOUX });
  const styleLune = useAnimatedStyle(() => ({ transform: [{ translateY: -flotte.value * 6 }] }));
  return (
    <>
      {Array.from({ length: nb }, (_, i) => <Etoile key={i} ctx={ctx} i={i} />)}
      {Array.from({ length: r.intensite }, (_, i) => <EtoileFilante key={i} ctx={ctx} i={i} />)}
      <Reanimated.View style={[{
        position: 'absolute', top: h * 0.14, width: d, height: d,
        [r.position === 'gauche' ? 'left' : 'right']: w * 0.1,
      }, styleLune]}>
        <Svg width={d * 1.6} height={d * 1.6} style={{ position: 'absolute', left: -d * 0.3, top: -d * 0.3 }}>
          <Defs>
            <RadialGradient id={`${uid}l`} cx="50%" cy="50%" r="50%">
              <Stop offset="0.35" stopColor={r.c1} stopOpacity={0.4} />
              <Stop offset="1" stopColor={r.c1} stopOpacity={0} />
            </RadialGradient>
            <RadialGradient id={`${uid}m`} cx="35%" cy="35%" r="70%">
              <Stop offset="0" stopColor="#ffffff" />
              <Stop offset="0.6" stopColor={r.c1} />
              <Stop offset="1" stopColor={r.c1} />
            </RadialGradient>
          </Defs>
          <Circle cx={d * 0.8} cy={d * 0.8} r={d * 0.8} fill={`url(#${uid}l)`} />
          <Circle cx={d * 0.8} cy={d * 0.8} r={d * 0.5} fill={`url(#${uid}m)`} />
          <Circle cx={d * 0.92} cy={d * 0.68} r={d * 0.08} fill="#000" fillOpacity={0.08} />
          <Circle cx={d * 0.68} cy={d * 0.98} r={d * 0.055} fill="#000" fillOpacity={0.07} />
          <Circle cx={d * 0.6} cy={d * 0.7} r={d * 0.035} fill="#000" fillOpacity={0.06} />
        </Svg>
      </Reanimated.View>
    </>
  );
}
function Etoile({ ctx, i }: { ctx: Ctx; i: number }) {
  const { w, h, k, r } = ctx;
  const s = 1.5 + alea(i) * 2.5;
  const t = useBoucle((1600 + alea(i + 3) * 2400) * k, { delai: alea(i + 4) * 2500, allerRetour: true, easing: DOUX });
  const style = useAnimatedStyle(() => ({ opacity: 0.15 + t.value * 0.85, transform: [{ scale: 0.6 + t.value * 0.4 }] }));
  return (
    <Reanimated.View style={[{
      position: 'absolute', left: alea(i + 1) * w, top: alea(i + 2) * h, width: s, height: s, borderRadius: s,
      backgroundColor: r.c2, shadowColor: r.c2, shadowOpacity: 0.9, shadowRadius: 3, shadowOffset: { width: 0, height: 0 },
    }, style]} />
  );
}
function EtoileFilante({ ctx, i }: { ctx: Ctx; i: number }) {
  const { w, h, k, r } = ctx;
  const cycle = (5000 + i * 2300) * k;
  const p = useSharedValue(0);
  useEffect(() => {
    // Traînée rapide (30 % du cycle) puis pause, en boucle
    p.value = withDelay(i * 1700, withRepeat(withSequence(
      withTiming(1, { duration: cycle * 0.3, easing: Easing.in(Easing.quad) }),
      withTiming(1, { duration: cycle * 0.7 }),
      withTiming(0, { duration: 0 }),
    ), -1));
    return () => cancelAnimation(p);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cycle]);
  const style = useAnimatedStyle(() => ({
    opacity: p.value <= 0 || p.value >= 1 ? 0 : p.value < 0.25 ? p.value * 4 : 1 - (p.value - 0.25) / 0.75,
    transform: [{ translateX: -p.value * w * 0.6 }, { translateY: p.value * h * 0.55 }, { rotate: '-25deg' }],
  }));
  return (
    <Reanimated.View style={[{ position: 'absolute', left: w * (0.6 + alea(i + 20) * 0.35), top: h * alea(i + 21) * 0.3, width: 90, height: 2 }, style]}>
      <LinearGradient colors={[r.c2, hexToRgba(r.c2, 0)]} start={{ x: 0, y: 0.5 }} end={{ x: 1, y: 0.5 }} style={{ flex: 1, borderRadius: 2 }} />
    </Reanimated.View>
  );
}

// ─── Vapeur : volutes douces qui montent et s'élargissent ───
function Vapeur({ ctx }: { ctx: Ctx }) {
  const { w, h, r } = ctx;
  const uid = useUid();
  const base = r.position === 'gauche' ? 0.18 : 0.7;
  return (
    <>
      <Svg width={w * 0.34} height={h * 0.34} style={{ position: 'absolute', left: w * (base - 0.12), bottom: -h * 0.1 }}>
        <Defs>
          <RadialGradient id={`${uid}k`} cx="50%" cy="50%" r="50%">
            <Stop offset="0" stopColor={r.c1} stopOpacity={0.5} />
            <Stop offset="1" stopColor={r.c1} stopOpacity={0} />
          </RadialGradient>
        </Defs>
        <Ellipse cx={w * 0.17} cy={h * 0.17} rx={w * 0.17} ry={h * 0.17} fill={`url(#${uid}k)`} />
      </Svg>
      {Array.from({ length: ctx.n + 3 }, (_, i) => <Volute key={i} ctx={ctx} i={i} base={base} />)}
    </>
  );
}
function Volute({ ctx, i, base }: { ctx: Ctx; i: number; base: number }) {
  const { w, h, k, r } = ctx;
  const uid = useUid();
  const taille = 18 + alea(i) * 16;
  const t = useBoucle((3000 + alea(i + 2) * 2000) * k, { delai: alea(i + 3) * 3000, easing: Easing.out(Easing.quad) });
  const style = useAnimatedStyle(() => ({
    opacity: t.value < 0.2 ? t.value * 3.5 : 0.7 * (1 - (t.value - 0.2) / 0.8),
    transform: [
      { translateX: Math.sin(t.value * Math.PI * 2) * 8 + t.value * 14 },
      { translateY: -t.value * h * 0.8 },
      { scale: 0.6 + t.value },
    ],
  }));
  return (
    <Reanimated.View style={[{ position: 'absolute', left: w * (base + (alea(i + 1) - 0.5) * 0.14), bottom: h * 0.04 }, style]}>
      <Svg width={taille} height={taille * 1.6}>
        <Defs>
          <RadialGradient id={`${uid}v`} cx="50%" cy="50%" r="50%">
            <Stop offset="0" stopColor={r.c2} stopOpacity={0.8} />
            <Stop offset="1" stopColor={r.c2} stopOpacity={0} />
          </RadialGradient>
        </Defs>
        <Ellipse cx={taille / 2} cy={taille * 0.8} rx={taille / 2} ry={taille * 0.8} fill={`url(#${uid}v)`} />
      </Svg>
    </Reanimated.View>
  );
}

// ─── Particules : braises qui montent, confettis qui tombent ───
function Particules({ ctx, type }: { ctx: Ctx; type: 'braise' | 'confetti' }) {
  const nb = (type === 'braise' ? [10, 18, 28] : [12, 22, 34])[ctx.r.intensite - 1];
  return <>{Array.from({ length: nb }, (_, i) => <Particule key={i} ctx={ctx} i={i} type={type} />)}</>;
}
function Particule({ ctx, i, type }: { ctx: Ctx; i: number; type: 'braise' | 'confetti' }) {
  const { w, h, k, r } = ctx;
  const braise = type === 'braise';
  const duree = (braise ? 2400 + alea(i + 2) * 2500 : 3000 + alea(i + 3) * 2500) * k;
  const t = useBoucle(duree, { delai: alea(i + 5) * duree, easing: braise ? Easing.out(Easing.quad) : LIN });
  const dx = (alea(i + 4) - 0.5) * (braise ? 60 : 80);
  const style = useAnimatedStyle(() => braise
    ? {
      opacity: t.value < 0.15 ? t.value * 6.6 : 1 - (t.value - 0.15) / 0.85,
      transform: [{ translateX: t.value * dx }, { translateY: -t.value * h * 0.95 }],
    }
    : {
      transform: [{ translateX: t.value * dx }, { translateY: t.value * (h + 30) }, { rotate: `${t.value * 540}deg` }],
    });
  const couleurs = [r.c1, r.c2, '#f26a1b', '#1f8a4c', '#f7b500'];
  const s = braise ? 2 + alea(i) * 3 : 0;
  return braise ? (
    <Reanimated.View style={[{
      position: 'absolute', left: alea(i + 1) * w, bottom: 0, width: s, height: s, borderRadius: s,
      backgroundColor: i % 3 ? r.c1 : r.c2, shadowColor: r.c1, shadowOpacity: 1, shadowRadius: 4, shadowOffset: { width: 0, height: 0 },
    }, style]} />
  ) : (
    <Reanimated.View style={[{
      position: 'absolute', left: alea(i + 1) * w, top: -16, width: 5 + alea(i) * 4, height: 8 + alea(i + 2) * 5,
      borderRadius: 2, backgroundColor: couleurs[i % couleurs.length],
    }, style]} />
  );
}
