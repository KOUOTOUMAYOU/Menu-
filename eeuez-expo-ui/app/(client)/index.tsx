// ═══════════════════════════════════════════════════════════
//  Accueil (Home)
// ═══════════════════════════════════════════════════════════

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Platform,
  View, Text, StyleSheet, ScrollView, FlatList, RefreshControl, ActivityIndicator,
  type ViewToken,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { LinearGradient } from 'expo-linear-gradient';
import { Image as ExpoImage } from 'expo-image';
import { useRouter, useFocusEffect } from 'expo-router';
import { Search, SlidersHorizontal, Bell, Sun, Moon } from 'lucide-react-native';
import { Brand, Radius, hexToRgba } from '../../constants/theme';
import { useApp } from '../../context/AppContext';
import { SectionBannieresMoments } from '../../components/moments/BannieresMoments';
import { ScreenBg } from '../../components/ScreenBg';
import { LogoMark } from '../../components/Logo';
import {
  PressableScale, IconButton, DishTile, SectionTitle, CenterMessage,
  AccentButton, displayFont, bodyFont,
} from '../../components/ui';
import { SkeletonBlock } from '../../components/Skeleton';
import { CategoryTile, DishCarousel, RestoFloatCard } from '../../components/cards';
import { PromoBanner } from '../../components/PromoBanner';
import { PublicationCard } from '../../components/PublicationCard';
import { AvisZone } from '../../components/AvisZone';
import { fetchFeed } from '../../services/publications';
import type { PublicationDTO } from '../../services/dto';
import { errorIcon } from '../../components/ErrorNotice';

/** Publications chargées par page du fil (puis 10 de plus en arrivant en bas). */
const TAILLE_PAGE_FIL = 10;


/** Une ligne du fil : soit une publication, soit le bloc « Restaurants ». */
type LigneFil =
  | { type: 'pub'; pub: PublicationDTO }
  | { type: 'restos' };

export default function HomeScreen() {
  const {
    colors, mode, toggleTheme, user,
    categories, restaurants, restosZone, positionZone, popular, dataLoading, dataError, reloadCatalogue,
    recommended, recoRestos, positionUsed, reloadRecommendations,
    bannieres, checkBannieres,
  } = useApp();
  const router = useRouter();
  const goPlats = () => router.push('/(client)/plats');
  const firstName = user?.first_name || 'Gourmand';

  // Suggestions personnalisées (proximité + retours) ; repli : populaires.
  // Tout est limité à la zone du client (sa ville + 15 km — côté serveur).
  const forYou = recommended.length ? recommended : popular;
  const restoList = recoRestos.length ? recoRestos : restosZone;
  // Position lue au moment de charger une page du fil (ref : pas de re-création)
  const positionFil = useRef(positionZone);
  positionFil.current = positionZone;

  // ─── Fil de publications (défilement infini) ─────────────────
  // Le curseur fige le classement : sans lui, la page 2 serait recalculée
  // et on verrait des doublons.
  const [pubs, setPubs] = useState<PublicationDTO[]>([]);
  const [aSuivant, setASuivant] = useState(false);
  const [chargePlus, setChargePlus] = useState(false);
  // État de pagination en refs : lu et modifié de façon synchrone. Avec un
  // simple state, onEndReached pouvait partir deux fois avant le re-rendu et
  // charger deux fois la même page (doublons, requêtes inutiles).
  const pagination = useRef({ page: 1, curseur: undefined as string | undefined, enCours: false, generation: 0 });
  // La page suivante n'est demandée qu'après un vrai geste de défilement :
  // sinon onEndReached se déclenche seul à l'affichage (contenu court) et
  // enchaîne les pages sans que l'utilisateur ait rien fait.
  const aDefile = useRef(false);

  const chargerPage = useCallback(async (reset: boolean) => {
    const p = pagination.current;
    if (p.enCours && !reset) return;
    if (reset) { p.page = 1; p.curseur = undefined; p.generation += 1; }
    const generation = p.generation;
    p.enCours = true;
    try {
      const pos = positionFil.current;
      const res = await fetchFeed(p.page, p.curseur, TAILLE_PAGE_FIL, pos ? { lat: pos.lat, lon: pos.lon } : {});
      if (generation !== p.generation) return;  // un rafraîchissement a eu lieu entre-temps
      p.curseur = res.curseur;
      p.page += 1;
      setASuivant(res.aSuivant);
      setPubs(prev => {
        if (reset) return res.resultats;
        const deja = new Set(prev.map(x => x.id));
        return [...prev, ...res.resultats.filter(x => !deja.has(x.id))];
      });
      // Pré-chargement des images de la page reçue : elles sont déjà en cache
      // quand l'utilisateur arrive dessus (défilement sans « trous » blancs).
      const images = res.resultats.flatMap(x => x.medias.filter(m => m.type === 'image').map(m => m.url)).filter(Boolean);
      if (images.length) ExpoImage.prefetch(images).catch(() => {});
    } catch {
      if (reset) { setPubs([]); setASuivant(false); }
      // échec d'une page suivante : on garde le fil et on réessaiera au prochain défilement
    } finally {
      if (generation === p.generation) p.enCours = false;
    }
  }, []);

  // Au montage, puis quand la zone change (adresse de livraison, position GPS obtenue)
  const cleZoneFil = positionZone ? `${positionZone.lat.toFixed(2)},${positionZone.lon.toFixed(2)}` : '';
  useEffect(() => { chargerPage(true); }, [chargerPage, cleZoneFil]);

  const chargerSuite = useCallback(async () => {
    if (!aSuivant || !aDefile.current || pagination.current.enCours) return;
    setChargePlus(true);
    try { await chargerPage(false); } finally { setChargePlus(false); }
  }, [aSuivant, chargerPage]);

  const refreshAll = async () => {
    aDefile.current = false;
    await Promise.allSettled([reloadCatalogue(), reloadRecommendations(), chargerPage(true)]);
  };

  // Le fil est une seule liste : le bloc « Restaurants » (juste après
  // « Pour vous »), puis les publications. Tout étant item, la détection de
  // visibilité couvre chaque publication (impossible dans un ListHeaderComponent).
  const lignes = useMemo<LigneFil[]>(() => [
    { type: 'restos' },
    ...pubs.map(p => ({ type: 'pub' as const, pub: p })),
  ], [pubs]);

  // ─── Lecture vidéo : seule la publication qui occupe l'écran est lue ──
  const [pubActive, setPubActive] = useState<number | null>(null);

  // Le seuil de 60 % garantit qu'une seule carte est « la » visible : une
  // carte pleine largeur dépasse la moitié de l'écran en hauteur.
  const viewabilityConfig = useRef({ itemVisiblePercentThreshold: 60 }).current;

  const onViewableItemsChanged = useRef(
    ({ viewableItems }: { viewableItems: ViewToken[] }) => {
      const premiere = viewableItems.find(v => (v.item as LigneFil)?.type === 'pub');
      setPubActive(premiere ? (premiere.item as { pub: PublicationDTO }).pub.id : null);
    },
  ).current;

  // Quitter l'accueil met tout en pause (sinon le son continue en arrière-plan).
  // On NE remet PAS la publication active à null : la FlatList ne réémet pas
  // la visibilité au retour, la vidéo resterait donc en pause jusqu'au
  // prochain défilement. On coupe via un indicateur de focus distinct.
  const [ecranActif, setEcranActif] = useState(true);
  useFocusEffect(useCallback(() => {
    setEcranActif(true);
    checkBannieres();
    return () => setEcranActif(false);
  }, [checkBannieres]));

  // En-tête de la liste : tout le contenu au-dessus du fil.
  // Référence stable indispensable — sinon l'en-tête se remonte à chaque
  // rendu et perd son état (focus, position des carrousels).
  // NB : ce hook doit rester AVANT tout retour anticipé (règles des hooks).
  const EnTete = useCallback(() => (
        <>
          {/* Header */}
          <View style={styles.header}>
            <View style={styles.greetRow}>
              <LogoMark size={48} radius={15} />
              <View>
                <Text style={[bodyFont(12.5, '600'), { color: colors.muted }]}>Bonjour</Text>
                <Text style={[displayFont(18, '700'), { color: colors.text }]}>{firstName}</Text>
              </View>
            </View>
            <View style={styles.headerBtns}>
              <IconButton Icon={mode === 'dark' ? Sun : Moon} onPress={toggleTheme} colors={colors} />
              <IconButton Icon={Bell} onPress={() => router.push('/notifications')} colors={colors} color={Brand.accentLight} dot />
            </View>
          </View>

          {/* Recherche */}
          <View style={styles.searchRow}>
            <PressableScale onPress={goPlats} style={{ flex: 1 }}>
              <View style={[styles.searchPill, { backgroundColor: colors.surface, borderColor: colors.border }]}>
                <Search size={16} color={Brand.accentLight} strokeWidth={2.4} />
                <Text style={[bodyFont(14, '500'), { color: colors.faint }]}>Rechercher un plat, un restaurant…</Text>
              </View>
            </PressableScale>
            <PressableScale onPress={goPlats}>
              <DishTile Icon={SlidersHorizontal} grad={[Brand.accentTop, Brand.accentBot]} size={44} iconSize={18} radius={Radius.pill} />
            </PressableScale>
          </View>

          {/* Bannière promo */}
          <PromoBanner banners={bannieres} />

          {/* Catégories */}
          {dataLoading && !categories.length ? (
            <View style={{ flexDirection: 'row', gap: 12, marginTop: 24 }}>
              {Array.from({ length: 5 }).map((_, i) => (
                <View key={i} style={{ width: 74, alignItems: 'center', gap: 8 }}>
                  <SkeletonBlock width={64} height={64} radius={22} colors={colors} />
                  <SkeletonBlock width={50} height={10} radius={5} colors={colors} />
                </View>
              ))}
            </View>
          ) : categories.length > 0 && (
            <ScrollView
              horizontal showsHorizontalScrollIndicator={false}
              style={{ marginTop: 24, marginHorizontal: -20 }}
              contentContainerStyle={{ gap: 8, paddingHorizontal: 16, paddingVertical: 6 }}
            >
              {categories.map((cat, i) => (
                <CategoryTile key={cat.id} cat={cat} index={i} onPress={() => router.push(`/categorie/${cat.id}`)} />
              ))}
            </ScrollView>
          )}

          {/* Aucun restaurant près du client / zone inconnue */}
          <AvisZone />

          {/* Pour vous — suggestions personnalisées */}
          {dataLoading && !forYou.length ? (
            <>
              <SkeletonBlock width={130} height={20} radius={6} colors={colors} style={{ marginTop: 26, marginBottom: 14 }} />
              <View style={{ flexDirection: 'row', gap: 14 }}>
                {Array.from({ length: 3 }).map((_, i) => (
                  <SkeletonBlock key={i} width={210} height={252} radius={Radius.xl} colors={colors} />
                ))}
              </View>
            </>
          ) : forYou.length > 0 && (
            <>
              <SectionTitle
                title={positionUsed ? 'Près de vous' : 'Pour vous'}
                colors={colors} action="Tout voir" onAction={goPlats}
              />
              {positionUsed && (
                <Text style={[bodyFont(11.5, '600'), { color: colors.faint, marginTop: -8, marginBottom: 10 }]}>
                  Les meilleurs plats au plus près, pour réduire vos frais de livraison
                </Text>
              )}
              <DishCarousel dishes={forYou.slice(0, 10)} />
            </>
          )}

          {/* Bannières horaires animées (petit-déj le matin, dîner le soir…) */}
          <SectionBannieresMoments />

        </>
  ), [colors, mode, firstName, categories, forYou, positionUsed, bannieres, dataLoading, router]);

  /** Bloc « Restaurants » : premier item du fil, juste après « Pour vous ». */
  const SectionRestaurants = useCallback(() => (
    <>
      <SectionTitle title="Restaurants" colors={colors} />
      {dataLoading && !restoList.length ? (
        <View style={{ flexDirection: 'row', gap: 12 }}>
          {Array.from({ length: 3 }).map((_, i) => (
            <SkeletonBlock key={i} width={156} height={196} radius={22} colors={colors} />
          ))}
        </View>
      ) : (
        <View style={{ position: 'relative' }}>
          <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 12, paddingVertical: 6, paddingHorizontal: 2, paddingRight: 28 }}>
            {restoList.map((r, i) => <RestoFloatCard key={r.id} resto={r} index={i} />)}
          </ScrollView>
          {/* Dégradé de bord discret : signale qu'il y a plus à découvrir en scrollant. */}
          {restoList.length > 2 && (
            <LinearGradient
              pointerEvents="none"
              colors={[hexToRgba(colors.page, 0), colors.page]}
              start={{ x: 0, y: 0 }} end={{ x: 1, y: 0 }}
              style={styles.edgeFade}
            />
          )}
        </View>
      )}
      {/* Les publications suivent dans le fil (items de la liste, pour que
          la détection de visibilité — lecture vidéo — les couvre). */}
      {pubs.length > 0 && <SectionTitle title="À la une" colors={colors} />}
    </>
  ), [colors, restoList, dataLoading, pubs.length]);

  // Écran de repli — placé après tous les hooks. Le chargement initial du
  // catalogue reste dans le flux normal (squelettes par section, cf. EnTete /
  // SectionRestaurants) : seule une vraie erreur bloque tout l'écran.
  if (dataError && !restaurants.length) {
    return (
      <ScreenBg><SafeAreaView style={{ flex: 1 }}>
        <CenterMessage
          Icon={errorIcon(dataError.kind)} colors={colors}
          title={dataError.title} subtitle={dataError.message}
          action={<AccentButton label="Réessayer" onPress={reloadCatalogue} style={{ marginTop: 20, minWidth: 180 }} />}
        />
      </SafeAreaView></ScreenBg>
    );
  }

  return (
    <ScreenBg>
      <SafeAreaView style={{ flex: 1 }} edges={['top']}>
        <FlatList
          data={lignes}
          keyExtractor={l => (l.type === 'pub' ? `pub-${l.pub.id}` : 'restos')}
          renderItem={({ item }) =>
            item.type === 'restos'
              ? <SectionRestaurants />
              : <PublicationCard publication={item.pub} actif={ecranActif && item.pub.id === pubActive} />
          }
          ListHeaderComponent={EnTete}
          showsVerticalScrollIndicator={false}
          contentContainerStyle={styles.content}
          refreshControl={<RefreshControl refreshing={dataLoading} onRefresh={refreshAll} tintColor={Brand.accent} />}
          onViewableItemsChanged={onViewableItemsChanged}
          viewabilityConfig={viewabilityConfig}
          onScrollBeginDrag={() => { aDefile.current = true; }}
          onEndReached={chargerSuite}
          // Page suivante demandée un peu avant la fin (≈ 1 écran) : elle est
          // souvent prête quand l'utilisateur atteint le bas.
          onEndReachedThreshold={1}
          // Rendu par lots : 10 publications à la fois, cartes hors écran
          // démontées (vidéos et images lourdes → mémoire maîtrisée).
          initialNumToRender={3}
          maxToRenderPerBatch={4}
          windowSize={7}
          removeClippedSubviews={Platform.OS === 'android'}
          ListFooterComponent={
            chargePlus
              ? <ActivityIndicator color={Brand.accent} style={{ marginVertical: 20 }} />
              : null
          }
        />
      </SafeAreaView>
    </ScreenBg>
  );
}

const styles = StyleSheet.create({
  content: { paddingHorizontal: 20, paddingTop: 8, paddingBottom: 28 },
  row: { flexDirection: 'row', alignItems: 'center' },
  header: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  greetRow: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  headerBtns: { flexDirection: 'row', gap: 10 },
  searchRow: { flexDirection: 'row', alignItems: 'center', gap: 12, marginTop: 22 },
  searchPill: {
    flexDirection: 'row', alignItems: 'center', gap: 10,
    paddingHorizontal: 16, paddingVertical: 11, borderRadius: Radius.pill, borderWidth: 1,
  },
  edgeFade: { position: 'absolute', right: 0, top: 0, bottom: 0, width: 32 },
});
