// ═══════════════════════════════════════════════════════════
//  Suivi de livraison en direct
// ═══════════════════════════════════════════════════════════

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Animated, Easing, View, Text, StyleSheet, ScrollView, Linking, RefreshControl } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { LinearGradient } from 'expo-linear-gradient';
import { useRouter, useFocusEffect, useLocalSearchParams } from 'expo-router';
import Svg, { Path } from 'react-native-svg';
import { ChevronLeft, ChevronDown, Bike, Phone, Check, MapPin, Star, PackageSearch, QrCode, ShoppingBag, Receipt } from 'lucide-react-native';
import { Brand, Radius, glow } from '../constants/theme';
import { useApp } from '../context/AppContext';
import { TRACK_ETA, formatPrice } from '../data/menuData';
import { ScreenBg } from '../components/ScreenBg';
import { PressableScale, CenterMessage, displayFont, bodyFont } from '../components/ui';
import { BadgeProgramme } from '../components/HorairesLivraison';
import { ConfirmReception } from '../components/ConfirmReception';
import { LiveDeliveryMap } from '../components/LiveDeliveryMap';
import { useToast } from '../context/ToastContext';
import { EtapesBar, PointDirect, etapesDe, estEnCours, statutAffiche, useResumeCommande } from '../components/orders';
import { animateListChange } from '../lib/layoutAnimation';
import type { CommandeDTO } from '../services/dto';
import { useTempsReel } from '../lib/tempsReel';

export default function TrackingScreen() {
  const { colors, mode, orders, activeOrder: commandeParDefaut, reloadOrders } = useApp();
  const toast = useToast();
  const router = useRouter();
  const [showConfirm, setShowConfirm] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [details, setDetails] = useState(false);

  // Commande suivie : celle demandée (?id=), sinon la plus récente en cours.
  // Plusieurs commandes en cours (panier multi-restaurants) → sélecteur.
  const { id } = useLocalSearchParams<{ id?: string }>();
  const [choisie, setChoisie] = useState<number | null>(id ? Number(id) : null);
  const enCours = useMemo(() => orders.filter(estEnCours), [orders]);
  const activeOrder = (choisie != null ? orders.find(o => o.id === choisie) : undefined) ?? commandeParDefaut;
  const trackStep = activeOrder ? etapesDe(activeOrder).index : 0;
  const enLivraison = activeOrder?.livraison_statut === 'en_livraison';
  const suivi = activeOrder?.suivi ?? null;
  const etaLabel = enLivraison && suivi?.eta_minutes
    ? `Arrive dans ~${suivi.eta_minutes} min`
    : (TRACK_ETA[trackStep] ?? TRACK_ETA[0]);
  // (etaLabel : pour une commande à emporter, l'ETA de livraison n'a pas de sens ;
  //  le libellé générique par étape suffit.)
  // Vraie carte dès que le livreur est en route ET qu'on a une position à afficher.
  const showLiveMap = enLivraison && !!(suivi?.livreur_position || suivi?.destination);

  // ─── Fondu enchaîné entre l'aperçu stylisé (SVG) et la vraie carte ──
  // Les deux calques restent montés le temps du fondu, puis celui qui vient
  // de disparaître se démonte (pas de WebView inutile une fois basculé).
  const mapFade = useRef(new Animated.Value(showLiveMap ? 1 : 0)).current;
  const [renderStyled, setRenderStyled] = useState(!showLiveMap);
  const [renderLive, setRenderLive] = useState(showLiveMap);
  useEffect(() => {
    if (showLiveMap) setRenderLive(true); else setRenderStyled(true);
    Animated.timing(mapFade, {
      toValue: showLiveMap ? 1 : 0, duration: 420, easing: Easing.inOut(Easing.cubic), useNativeDriver: true,
    }).start(() => {
      if (showLiveMap) setRenderStyled(false); else setRenderLive(false);
    });
  }, [showLiveMap, mapFade]);

  // Rafraîchit dès l'ouverture de l'écran, puis en continu tant qu'il est affiché.
  // useFocusEffect (au lieu de useEffect) garantit un refresh immédiat à chaque
  // fois qu'on revient sur la page, et relance proprement l'intervalle.
  useFocusEffect(useCallback(() => { reloadOrders(); }, [reloadOrders]));   // immédiat
  // Puis rechargé seulement quand la commande change (statut, position du
  // livreur) — au lieu d'un rechargement complet toutes les 5 s.
  useTempsReel('commandes', reloadOrders, { rapide: true });

  const onRefresh = useCallback(async () => {
    setRefreshing(true);
    try {
      const ok = await reloadOrders();
      if (!ok) toast.error('Impossible de rafraîchir le suivi. Vérifiez votre connexion.');
    } finally {
      setRefreshing(false);
    }
  }, [reloadOrders, toast]);

  // Ouvre le composeur téléphonique avec le numéro du livreur (nettoyé des espaces).
  const callDriver = useCallback((phone?: string) => {
    const num = (phone || '').replace(/[^\d+]/g, '');
    if (!num) return;
    Linking.openURL(`tel:${num}`).catch(() => {});
  }, []);

  if (!activeOrder) {
    return (
      <ScreenBg><SafeAreaView style={{ flex: 1 }}>
        <CenterMessage
          Icon={PackageSearch} colors={colors}
          title="Aucune commande en cours"
          subtitle="Passez une commande pour suivre votre livraison en direct."
        />
      </SafeAreaView></ScreenBg>
    );
  }

  const orderRef = `#MENU-${activeOrder.id}`;
  const restoName = activeOrder.restaurant_details?.nom ?? 'Restaurant';
  const emporter = !!activeOrder.emporter;
  const { steps, index: stepIndex } = etapesDe(activeOrder);

  return (
    <ScreenBg>
      <SafeAreaView style={{ flex: 1 }} edges={['top']}>
        <ScrollView
          showsVerticalScrollIndicator={false}
          contentContainerStyle={styles.content}
          refreshControl={
            <RefreshControl refreshing={refreshing} onRefresh={onRefresh} tintColor={Brand.accent} colors={[Brand.accent]} />
          }
        >
          {/* Header */}
          <View style={styles.header}>
            <PressableScale onPress={() => router.back()}>
              <View style={[styles.backBtn, { backgroundColor: colors.surface, borderColor: colors.border }]}>
                <ChevronLeft size={20} color={colors.text} />
              </View>
            </PressableScale>
            <View style={{ flex: 1 }}>
              <Text style={[displayFont(22, '800'), { color: colors.text }]}>
                {emporter ? 'Commande à emporter' : 'Suivi de commande'}
              </Text>
              <Text style={[bodyFont(12, '500'), { color: colors.muted, marginTop: 2 }]}>{orderRef} · {restoName}</Text>
            </View>
          </View>

          {/* Plusieurs commandes en cours : on choisit celle à suivre */}
          {enCours.length > 1 && (
            <ScrollView horizontal showsHorizontalScrollIndicator={false} style={{ marginTop: 14, marginHorizontal: -20 }} contentContainerStyle={{ gap: 8, paddingHorizontal: 20 }}>
              {enCours.map(o => (
                <ChoixCommande
                  key={o.id} order={o} actif={o.id === activeOrder.id}
                  onPress={() => { animateListChange(); setChoisie(o.id); setDetails(false); }}
                />
              ))}
            </ScrollView>
          )}

          {/* Commande programmée : rappel de l'heure choisie */}
          {activeOrder.livraison_prevue_le && (
            <View style={{ marginTop: 14 }}>
              <BadgeProgramme iso={activeOrder.livraison_prevue_le} emporter={emporter} />
            </View>
          )}

          {/* État actuel, en grand */}
          <EtatCommande order={activeOrder} etaLabel={etaLabel} total={steps.length} index={stepIndex} />

          {/* ─── Commande à emporter : code de retrait à présenter au restaurant ─── */}
          {emporter && (
            <View style={[styles.pickupCard, { backgroundColor: colors.surface, borderColor: Brand.green + '55' }]}>
              <View style={styles.row}>
                <ShoppingBag size={20} color={Brand.green} strokeWidth={2.3} />
                <Text style={[displayFont(15.5, '800'), { color: colors.text, marginLeft: 8 }]}>À récupérer sur place</Text>
              </View>
              {activeOrder.code_retrait ? (
                <>
                  <Text style={[bodyFont(12.5, '600'), { color: colors.muted, marginTop: 10 }]}>
                    Présentez ce code au restaurant pour récupérer votre commande :
                  </Text>
                  <Text style={[displayFont(30, '800'), { color: Brand.green, letterSpacing: 4, marginTop: 6 }]}>
                    {activeOrder.code_retrait}
                  </Text>
                </>
              ) : (
                <Text style={[bodyFont(12.5, '600'), { color: colors.muted, marginTop: 10 }]}>
                  Votre code de retrait apparaîtra ici dès que le paiement sera confirmé.
                </Text>
              )}
            </View>
          )}

          {/* Carte — vraie carte en direct pendant la livraison, sinon aperçu.
              Fondu enchaîné entre les deux plutôt qu'un basculement brutal. */}
          {!emporter && (
          <View style={[styles.map, { borderColor: colors.border }]}>
            {renderStyled && (
              <Animated.View style={[
                StyleSheet.absoluteFill,
                { opacity: mapFade.interpolate({ inputRange: [0, 1], outputRange: [1, 0] }) },
              ]}>
                <LinearGradient colors={['#0f1a13', '#0a120d']} start={{ x: 0.2, y: 0.1 }} end={{ x: 0.9, y: 1 }} style={StyleSheet.absoluteFill} />
                <Svg width="100%" height="100%" viewBox="0 0 340 200" style={StyleSheet.absoluteFill}>
                  <Path d="M40 165 C 110 150, 130 60, 210 60 S 300 45, 305 40" fill="none"
                    stroke={Brand.accent} strokeWidth={3.5} strokeLinecap="round" strokeDasharray="10 12" opacity={0.9} />
                </Svg>
                <View style={styles.startDot} />
                <View style={styles.destWrap}>
                  <PingDot />
                  <MapPin size={20} color={Brand.accent} fill={Brand.accent} strokeWidth={1.5} />
                </View>
                <View style={styles.scooter}>
                  <View style={styles.scooterBadge}><Bike size={24} color="#fff" strokeWidth={2.2} /></View>
                </View>
              </Animated.View>
            )}
            {renderLive && (
              <Animated.View style={[StyleSheet.absoluteFill, { opacity: mapFade }]}>
                <LiveDeliveryMap
                  driver={suivi?.livreur_position ?? null}
                  destination={suivi?.destination ?? null}
                  dark={mode === 'dark'}
                />
              </Animated.View>
            )}
          </View>
          )}

          {/* Livreur — infos réelles dès qu'un livreur est assigné */}
          {suivi?.livreur && (
            <View style={[styles.courier, { backgroundColor: colors.surface, borderColor: colors.border }]}>
              <LinearGradient colors={[Brand.green, Brand.greenDark]} start={{ x: 0.1, y: 0 }} end={{ x: 0.9, y: 1 }} style={styles.courierAvatar}>
                <Bike size={24} color="#fff" strokeWidth={2} />
              </LinearGradient>
              <View style={{ flex: 1 }}>
                <Text style={[displayFont(15.5, '700'), { color: colors.text }]}>
                  {suivi.livreur.nom || 'Livreur'} · Livreur
                </Text>
                {suivi.livreur.note > 0 && (
                  <View style={[styles.row, { gap: 4, marginTop: 2 }]}>
                    <Star size={12} color={Brand.yellow} fill={Brand.yellow} strokeWidth={0} />
                    <Text style={[bodyFont(12, '700'), { color: Brand.yellow }]}>{suivi.livreur.note.toFixed(1)}</Text>
                  </View>
                )}
              </View>
              {!!suivi.livreur.telephone && (
                <PressableScale onPress={() => callDriver(suivi.livreur!.telephone)}>
                  <View style={[styles.contactBtn, { backgroundColor: Brand.green + '22', borderColor: Brand.green + '55' }]}>
                    <Phone size={18} color="#8fd6a8" strokeWidth={2.2} />
                  </View>
                </PressableScale>
              )}
            </View>
          )}

          {/* Confirmation de réception — visible quand le livreur est en route */}
          {enLivraison && (
            <PressableScale onPress={() => setShowConfirm(true)} style={{ marginTop: 16 }}>
              <LinearGradient colors={[Brand.accentTop, Brand.accentBot]} start={{ x: 0, y: 0 }} end={{ x: 1, y: 1 }} style={[styles.confirmCta, glow(Brand.accent, 20)]}>
                <QrCode size={20} color="#fff" strokeWidth={2.3} />
                <View style={{ flex: 1 }}>
                  <Text style={[bodyFont(15, '800'), { color: '#fff' }]}>J'ai reçu ma commande</Text>
                  <Text style={[bodyFont(11.5, '600'), { color: '#ffffffcc', marginTop: 1 }]}>Scanner le QR du livreur ou saisir le code</Text>
                </View>
              </LinearGradient>
            </PressableScale>
          )}

          {/* Détail de la commande (repliable) */}
          <View style={[styles.detailCard, { backgroundColor: colors.surface, borderColor: colors.border }]}>
            <PressableScale scaleTo={0.99} onPress={() => { animateListChange(); setDetails(d => !d); }}>
              <View style={styles.row}>
                <Receipt size={18} color={Brand.accentLight} strokeWidth={2.3} />
                <Text style={[displayFont(15.5, '700'), { color: colors.text, flex: 1, marginLeft: 10 }]}>Détail de la commande</Text>
                <Text style={[displayFont(14.5, '800'), { color: colors.text, marginRight: 8 }]}>{formatPrice(Number(activeOrder.montant_total), activeOrder.devise)}</Text>
                <View style={{ transform: [{ rotate: details ? '180deg' : '0deg' }] }}>
                  <ChevronDown size={18} color={colors.muted} strokeWidth={2.4} />
                </View>
              </View>
            </PressableScale>
            {details && (
              <View style={{ marginTop: 12, gap: 8 }}>
                {(activeOrder.lignes ?? []).map(l => (
                  <View key={l.id} style={styles.row}>
                    <Text style={[bodyFont(13, '800'), { color: Brand.accentLight, width: 30 }]}>{l.quantite}×</Text>
                    <Text numberOfLines={1} style={[bodyFont(13, '600'), { color: colors.text, flex: 1 }]}>{l.plat_details?.nom ?? 'Plat'}</Text>
                    <Text style={[bodyFont(13, '700'), { color: colors.muted }]}>{formatPrice(Number(l.prix_unitaire) * l.quantite, activeOrder.devise)}</Text>
                  </View>
                ))}
                {!emporter && Number(activeOrder.frais_livraison ?? 0) > 0 && (
                  <View style={styles.row}>
                    <Bike size={14} color={colors.faint} strokeWidth={2.3} style={{ width: 30 }} />
                    <Text style={[bodyFont(13, '600'), { color: colors.muted, flex: 1 }]}>Livraison</Text>
                    <Text style={[bodyFont(13, '700'), { color: colors.muted }]}>{formatPrice(Number(activeOrder.frais_livraison), activeOrder.devise)}</Text>
                  </View>
                )}
                <View style={[styles.sep, { backgroundColor: colors.border }]} />
                {!emporter && !!activeOrder.adresse_livraison && (
                  <View style={[styles.row, { alignItems: 'flex-start' }]}>
                    <MapPin size={14} color={Brand.green} strokeWidth={2.4} style={{ width: 30, marginTop: 2 }} />
                    <Text style={[bodyFont(12.5, '600'), { color: colors.muted, flex: 1 }]}>{activeOrder.adresse_livraison}</Text>
                  </View>
                )}
                {!!activeOrder.notes && (
                  <Text style={[bodyFont(12.5, '500'), { color: colors.faint, fontStyle: 'italic' }]}>« {activeOrder.notes} »</Text>
                )}
              </View>
            )}
          </View>

          {/* Progression */}
          <View style={[styles.progress, { backgroundColor: colors.surface, borderColor: colors.border }]}>
            <View style={styles.row}>
              <Text style={[displayFont(16, '700'), { color: colors.text, flex: 1 }]}>Progression</Text>
              <Text style={[bodyFont(12.5, '700'), { color: colors.muted }]}>Étape {Math.min(stepIndex + 1, steps.length)} / {steps.length}</Text>
            </View>

            <View style={{ marginTop: 16 }}>
              {steps.map((step, i) => {
                const done = i < stepIndex;
                const active = i === stepIndex;
                const last = i === steps.length - 1;
                const dotBg = done ? Brand.green : active ? Brand.accent : colors.surface2;
                const dotBorder = done ? Brand.green : active ? Brand.accent : colors.border;
                const titleColor = done || active ? colors.text : colors.faint;
                return (
                  <View key={i} style={styles.stepRow}>
                    <View style={styles.stepAxis}>
                      <TimelineDot done={done} active={active} dotBg={dotBg} dotBorder={dotBorder} />
                      {!last && <View style={[styles.line, { backgroundColor: done ? Brand.green : colors.border }]} />}
                    </View>
                    <View style={{ flex: 1, paddingBottom: 16 }}>
                      <Text style={[bodyFont(14.5, '700'), { color: titleColor }]}>{step.title}</Text>
                      <Text style={[bodyFont(12, '500'), { color: colors.faint, marginTop: 2 }]}>{step.desc}</Text>
                    </View>
                  </View>
                );
              })}
            </View>
          </View>
        </ScrollView>
      </SafeAreaView>

      {activeOrder && (
        <ConfirmReception
          visible={showConfirm}
          orderId={activeOrder.id}
          onClose={() => setShowConfirm(false)}
          onConfirmed={async () => {
            setShowConfirm(false);
            // Recharge avant de quitter : la page Profil (liste « Mes commandes »)
            // doit déjà voir la commande comme livrée à son arrivée.
            await reloadOrders();
            router.replace('/profil');
            toast.success('Commande livrée avec succès !');
          }}
        />
      )}
    </ScreenBg>
  );
}

/** Pastille de choix quand plusieurs commandes sont en cours. */
function ChoixCommande({ order, actif, onPress }: { order: CommandeDTO; actif: boolean; onPress: () => void }) {
  const { colors } = useApp();
  const r = useResumeCommande(order);
  const st = statutAffiche(order);
  return (
    <PressableScale onPress={onPress} scaleTo={0.95}>
      <View style={[
        styles.choix,
        actif ? { backgroundColor: Brand.accent + '1f', borderColor: Brand.accent } : { backgroundColor: colors.surface, borderColor: colors.border },
      ]}>
        <Text numberOfLines={1} style={[bodyFont(12.5, '800'), { color: colors.text, maxWidth: 140 }]}>{r.restoName}</Text>
        <Text style={[bodyFont(11, '700'), { color: st.color }]}>{st.label}</Text>
      </View>
    </PressableScale>
  );
}

/** Grande carte d'état : étape actuelle, délai estimé, progression. */
function EtatCommande({ order, etaLabel, total, index }: { order: CommandeDTO; etaLabel: string; total: number; index: number }) {
  const { colors } = useApp();
  const st = statutAffiche(order);
  const termine = !estEnCours(order);
  return (
    <LinearGradient
      colors={[st.color + '30', colors.surface as string]} start={{ x: 0, y: 0 }} end={{ x: 1, y: 1 }}
      style={[styles.etat, { borderColor: st.color + '55' }]}
    >
      <View style={styles.row}>
        {!termine && <PointDirect />}
        <Text style={[bodyFont(11, '800'), { color: termine ? colors.muted : Brand.green, letterSpacing: 0.6, marginLeft: termine ? 0 : 8 }]}>
          {termine ? 'COMMANDE TERMINÉE' : 'EN DIRECT'}
        </Text>
      </View>
      <View style={[styles.row, { gap: 12, marginTop: 12 }]}>
        <View style={[styles.etatIcon, { backgroundColor: st.color + '26' }]}>
          <st.Icon size={26} color={st.color} strokeWidth={2.3} />
        </View>
        <View style={{ flex: 1 }}>
          <Text style={[displayFont(22, '800'), { color: colors.text }]}>{st.label}</Text>
          <Text style={[bodyFont(13, '700'), { color: Brand.accentLight, marginTop: 2 }]}>{etaLabel}</Text>
        </View>
      </View>
      <View style={{ marginTop: 16 }}><EtapesBar total={total} index={termine ? total : index} /></View>
    </LinearGradient>
  );
}

/** Anneau qui pulse (radar) sur le point de destination — signale un suivi « en direct ». */
function PingDot() {
  const pulse = useRef(new Animated.Value(0)).current;
  useEffect(() => {
    const loop = Animated.loop(
      Animated.timing(pulse, { toValue: 1, duration: 1400, easing: Easing.out(Easing.ease), useNativeDriver: true }),
    );
    loop.start();
    return () => loop.stop();
  }, [pulse]);
  const scale = pulse.interpolate({ inputRange: [0, 1], outputRange: [1, 1.9] });
  const opacity = pulse.interpolate({ inputRange: [0, 1], outputRange: [0.5, 0] });
  return <Animated.View style={[styles.destPing, { opacity, transform: [{ scale }] }]} />;
}

/** Point de la timeline — celui de l'étape active pulse (anneau qui se dilate en boucle). */
function TimelineDot({ done, active, dotBg, dotBorder }: {
  done: boolean; active: boolean; dotBg: string; dotBorder: string;
}) {
  const pulse = useRef(new Animated.Value(0)).current;
  useEffect(() => {
    if (!active) return;
    const loop = Animated.loop(
      Animated.timing(pulse, { toValue: 1, duration: 1100, easing: Easing.out(Easing.ease), useNativeDriver: true }),
    );
    loop.start();
    return () => loop.stop();
  }, [active, pulse]);
  const ringScale = pulse.interpolate({ inputRange: [0, 1], outputRange: [1, 1.8] });
  const ringOpacity = pulse.interpolate({ inputRange: [0, 1], outputRange: [0.55, 0] });

  return (
    <View style={styles.dotWrap}>
      {active && (
        <Animated.View
          pointerEvents="none"
          style={[styles.dotRing, { borderColor: Brand.accent, opacity: ringOpacity, transform: [{ scale: ringScale }] }]}
        />
      )}
      <View style={[
        styles.dot,
        { backgroundColor: dotBg, borderColor: dotBorder },
        active && { shadowColor: Brand.accent, shadowOpacity: 0.6, shadowRadius: 8, shadowOffset: { width: 0, height: 0 }, elevation: 6 },
      ]}>
        {done && <Check size={15} color="#fff" strokeWidth={3} />}
        {active && <View style={styles.activeDot} />}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  content: { paddingHorizontal: 20, paddingTop: 8, paddingBottom: 28 },
  row: { flexDirection: 'row', alignItems: 'center' },
  header: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  backBtn: { width: 40, height: 40, borderRadius: 20, borderWidth: 1, alignItems: 'center', justifyContent: 'center' },
  map: { height: 196, borderRadius: 26, marginTop: 18, overflow: 'hidden', borderWidth: 1 },
  startDot: {
    position: 'absolute', left: 26, bottom: 20, width: 20, height: 20, borderRadius: 10,
    backgroundColor: Brand.green, borderWidth: 5, borderColor: Brand.green + '33',
  },
  destWrap: { position: 'absolute', right: 22, top: 24, alignItems: 'center', justifyContent: 'center' },
  destPing: { position: 'absolute', width: 28, height: 28, borderRadius: 14, backgroundColor: Brand.accent, opacity: 0.4 },
  scooter: { position: 'absolute', left: '50%', top: '50%', marginLeft: -22, marginTop: -22 },
  scooterBadge: {
    width: 44, height: 44, borderRadius: 22, backgroundColor: Brand.accent,
    alignItems: 'center', justifyContent: 'center',
  },
  courier: { flexDirection: 'row', alignItems: 'center', gap: 12, padding: 14, borderRadius: 22, borderWidth: 1, marginTop: 16 },
  courierAvatar: { width: 52, height: 52, borderRadius: 16, alignItems: 'center', justifyContent: 'center' },
  contactBtn: { width: 44, height: 44, borderRadius: 22, borderWidth: 1, alignItems: 'center', justifyContent: 'center' },
  confirmCta: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 15, paddingHorizontal: 18, borderRadius: Radius.pill },
  choix: { paddingHorizontal: 14, paddingVertical: 9, borderRadius: 16, borderWidth: 1.5, gap: 2 },
  etat: { padding: 18, borderRadius: 24, borderWidth: 1, marginTop: 16 },
  etatIcon: { width: 54, height: 54, borderRadius: 18, alignItems: 'center', justifyContent: 'center' },
  detailCard: { padding: 16, borderRadius: 22, borderWidth: 1, marginTop: 16 },
  sep: { height: 1, marginVertical: 4 },
  pickupCard: { padding: 18, borderRadius: 22, borderWidth: 1, marginTop: 18 },
  progress: { padding: 18, borderRadius: 24, borderWidth: 1, marginTop: 16 },
  stepRow: { flexDirection: 'row', gap: 14, alignItems: 'flex-start' },
  stepAxis: { alignItems: 'center', alignSelf: 'stretch' },
  dotWrap: { width: 34, height: 34, alignItems: 'center', justifyContent: 'center' },
  dotRing: { position: 'absolute', width: 34, height: 34, borderRadius: 17, borderWidth: 2 },
  dot: { width: 34, height: 34, borderRadius: 17, borderWidth: 2, alignItems: 'center', justifyContent: 'center' },
  activeDot: { width: 10, height: 10, borderRadius: 5, backgroundColor: '#fff' },
  line: { width: 2.5, flex: 1, minHeight: 24, marginVertical: 2, borderRadius: 2 },
});
