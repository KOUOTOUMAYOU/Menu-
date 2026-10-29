// ═══════════════════════════════════════════════════════════
//  AppContext — état global + accès au backend Django
//  Auth, catalogue (restos/plats/catégories), favoris,
//  abonnements, panier, commandes, suivi.
// ═══════════════════════════════════════════════════════════

import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import AsyncStorage from '@react-native-async-storage/async-storage';
import * as Location from 'expo-location';
import { getPalette, type Palette, type ThemeMode } from '../constants/theme';
import {
  mapResto, mapPlat, mapCategory, statutToStep, DELIVERY_FEE,
  type Resto, type Dish, type Category,
} from '../data/menuData';
import * as authService from '../services/auth';
import { obtenirJeton, type Fournisseur } from '../services/socialAuth';
import * as menu from '../services/menu';
import { deviceCountry } from '../lib/geo';
import { reinitialiserSync } from '../lib/tempsReel';
import { setAuthExpiredHandler } from '../services/http';
import { registerForPush, resetPushRegistration } from '../services/push';
import { useToast } from './ToastContext';
import * as addr from '../services/addresses';
import * as publications from '../services/publications';
import type { PaymentMode } from '../services/menu';
import type { UserDTO, CommandeDTO, CommandeGroupeDTO, AdresseDTO, BanniereDTO, CreneauxRestoDTO } from '../services/dto';
import { estCompteDemo } from '../constants/demo';
import { describeError, type ErrorInfo } from '../services/errors';

/** Complément retenu sur une ligne de panier (libellé figé pour l'affichage). */
export interface ComplementChoisi {
  optionId: number;
  groupeNom: string;
  optionNom: string;
  supplement: number;
}

/** Ce qui est réellement stocké dans le panier, sous une clé de ligne. */
export interface LignePanier {
  platId: number;
  qty: number;
  complements: ComplementChoisi[];
  /** true = ce plat est à emporter (aucun frais de livraison). Défaut : livré. */
  emporter: boolean;
}

export interface CartLine {
  /** Identifie la ligne, pas le plat : un même plat peut figurer plusieurs
   *  fois avec des compléments différents. */
  cle: string;
  dish: Dish;
  qty: number;
  complements: ComplementChoisi[];
  /** Somme des suppléments, pour UNE unité. */
  supplement: number;
  /** Prix unitaire réellement facturé (plat + suppléments). */
  prixUnitaire: number;
  /** true = à emporter (pas de frais de livraison sur ce plat). */
  emporter: boolean;
}

/** Clé de ligne : « 12:3,7:L ». Les identifiants d'options sont triés pour que
 *  deux sélections identiques faites dans un ordre différent se regroupent ; le
 *  suffixe L/E sépare « livré » et « à emporter » pour un même plat. */
export function cleLigne(platId: number, optionIds: number[], emporter = false): string {
  return `${platId}:${[...optionIds].sort((a, b) => a - b).join(',')}:${emporter ? 'E' : 'L'}`;
}

/** Panier regroupé par restaurant : le panier peut mélanger plusieurs
 *  restaurants (une Commande par restaurant à la validation), et chacun a
 *  son propre frais de livraison (son barème, sa distance à l'adresse). */
export interface CartGroup {
  restoId: number;
  resto: Resto | undefined;
  lines: CartLine[];
  /** Sous-total de CE restaurant (plats + suppléments), hors livraison. */
  subtotal: number;
  /** Frais de livraison de CE restaurant : estimation serveur si connue, sinon
   *  repli local. Toujours 0 pour un groupe à emporter. */
  deliveryFee: number;
  /** Distance restaurant → adresse, en km (null si pas encore estimée ou à emporter). */
  distanceKm: number | null;
  /** Cette adresse est hors de la zone de livraison de CE restaurant : ses
   *  plats ne seront PAS inclus dans le paiement (mais restent au panier).
   *  Jamais vrai pour un groupe à emporter. */
  horsZone: boolean;
  /** Ce groupe est à retirer sur place (pas de livraison, pas d'adresse). */
  emporter: boolean;
  /** Identifiant du groupe dans le panier : « restoId|L » ou « restoId|E ». */
  cle: string;
  /** Coché par le client : fait partie de ce qu'il paie maintenant. */
  selectionne: boolean;
  /** Créneaux du serveur pour CE groupe (undefined tant qu'ils ne sont pas chargés). */
  creneaux: CreneauxRestoDTO | undefined;
  /** Le restaurant livre (ou sert, si à emporter) ces plats maintenant. */
  livrableMaintenant: boolean;
  /** Heure programmée choisie par le client (ISO, heure du restaurant) ; null = dès que possible. */
  heureProgrammee: string | null;
  /** Hors créneau et aucune heure choisie : le paiement attend que le client en choisisse une. */
  heureRequise: boolean;
}

/** Lieu de livraison choisi pour la commande en cours. */
export interface DeliveryTarget {
  adresse: string;
  details?: string;
  latitude: number | null;
  longitude: number | null;
  label?: string;
  savedId?: number;
}

interface AppContextValue {
  // thème
  mode: ThemeMode;
  colors: Palette;
  toggleTheme: () => void;

  // préférences (persistées)
  notifsEnabled: boolean;
  setNotifsEnabled: (v: boolean) => void;
  promoEnabled: boolean;
  setPromoEnabled: (v: boolean) => void;

  // auth
  user: UserDTO | null;
  authReady: boolean;
  /** Compte de démonstration : navigation libre, actions engageantes bloquées. */
  estDemo: boolean;
  signIn: (email: string, password: string) => Promise<UserDTO>;
  /** « Continuer avec Google / Apple ». null si l'utilisateur a annulé. */
  signInWithProvider: (fournisseur: Fournisseur) => Promise<UserDTO | null>;
  register: (p: authService.RegisterParams) => Promise<void>;
  signOut: () => Promise<void>;
  updateUser: (p: authService.ProfileUpdate) => Promise<void>;
  /** Recharge le profil serveur (points, avatar…). */
  refreshUser: () => Promise<void>;

  // adresses de livraison enregistrées
  addresses: AdresseDTO[];
  reloadAddresses: () => Promise<void>;
  addAddress: (a: addr.NewAddress) => Promise<AdresseDTO>;
  removeAddress: (id: number) => Promise<void>;
  makeDefaultAddress: (id: number) => Promise<void>;
  deliveryAddress: DeliveryTarget | null;
  setDeliveryAddress: (a: DeliveryTarget | null) => void;

  // catalogue
  categories: Category[];
  /** TOUS les restaurants / plats (recherche, panier, fiches). */
  restaurants: Resto[];
  plats: Dish[];
  /** Ceux du pays du client, dans l'ordre 15 km → ville → pays — à afficher hors recherche.
   *  Zone vide ou inconnue : repli sur tous (plus proches / populaires d'abord). */
  restosZone: Resto[];
  platsZone: Dish[];
  /** 'ok' · 'vide' (aucun restaurant dans son pays) · 'inconnue' (ni position, ni ville, ni pays). */
  zoneEtat: 'ok' | 'vide' | 'inconnue';
  /** Position servant à la zone : adresse de livraison choisie, sinon GPS. */
  positionZone: { lat: number; lon: number } | null;
  /** Paramètres de zone à envoyer au serveur (position + pays du client). */
  paramsZone: menu.PositionZone;
  popular: Dish[];
  dataLoading: boolean;
  dataError: ErrorInfo | null;
  reloadCatalogue: () => Promise<void>;

  // bannières promo (accueil) — mises en cache en mémoire, revérifiées
  // (requête légère) à chaque arrivée sur l'accueil ; ne se re-téléchargent
  // en entier que si la version a changé côté serveur.
  bannieres: BanniereDTO[];
  checkBannieres: () => Promise<void>;

  // géolocalisation & recommandations personnalisées
  userLoc: { lat: number; lon: number } | null;
  recommended: Dish[];
  recoRestos: Resto[];
  positionUsed: boolean;
  reloadRecommendations: () => Promise<void>;
  restoById: (id: number) => Resto | undefined;
  dishById: (id: number) => Dish | undefined;
  dishesOfResto: (id: number) => Dish[];

  // favoris
  likes: Record<number, boolean>;
  toggleLike: (id: number) => void;
  favList: Dish[];

  // abonnements
  follows: Record<number, boolean>;
  toggleFollow: (id: number) => void;
  isFollowing: (id: number) => boolean;

  // publications (fil social)
  pubLikes: Record<number, boolean>;
  togglePubLike: (id: number) => void;
  reloadPubLikes: () => Promise<void>;

  // panier
  /** Panier indexé par clé de ligne (plat + compléments), cf. cleLigne(). */
  cart: Record<string, LignePanier>;
  /** false si le plat n'est pas dans la devise du panier (rien n'est ajouté) :
   *  un panier ne mélange jamais deux devises (voir MESSAGE_DEVISE_PANIER). */
  addToCart: (platId: number, qty?: number, complements?: ComplementChoisi[], emporter?: boolean) => boolean;
  /** Devise du panier (celle de ses plats), null s'il est vide. */
  cartDevise: string | null;
  /** Les suivantes prennent une CLÉ DE LIGNE, pas un identifiant de plat. */
  cartInc: (cle: string) => void;
  cartDec: (cle: string) => void;
  cartRemove: (cle: string) => void;
  /** Bascule une ligne entre « livré » et « à emporter » (change sa clé). */
  cartSetEmporter: (cle: string, emporter: boolean) => void;
  clearCart: () => void;
  /** Retire du panier les lignes des restaurants donnés (après un checkout
   *  réussi pour eux) — les autres restaurants restent au panier. */
  removeCartForRestaurants: (restoIds: number[]) => void;
  /** Retire du panier les groupes (restaurant + mode) effectivement commandés. */
  removeCartForCommandes: (commandes: { restaurant: number | null; emporter?: boolean }[]) => void;
  /** Coche / décoche un restaurant du panier (paiement par restaurant). */
  basculerGroupePanier: (cle: string) => void;
  /** Choisit l'heure de livraison/retrait d'un groupe du panier (null = dès que possible). */
  programmerGroupe: (cle: string, heure: string | null) => void;
  /** Tout cocher (true) ou tout décocher (false). */
  selectionnerTousGroupes: (tous: boolean, cles: string[]) => void;
  cartLines: CartLine[];
  /** Panier groupé par restaurant — un restaurant hors zone y reste visible,
   *  mais son sous-total/frais sont exclus de `subtotal`/`deliveryFee`. */
  cartGroups: CartGroup[];
  cartCount: number;
  /** Somme des sous-totaux des restaurants PAYABLES (hors zone exclue). */
  subtotal: number;
  /** Somme des frais de livraison des groupes LIVRÉS payables (hors zone exclue). */
  deliveryFee: number;
  /** Vrai quand AUCUN restaurant du panier n'est payable (tous hors zone).
   *  Un panier 100 % à emporter n'est jamais « hors zone ». */
  deliveryHorsZone: boolean;
  /** Au moins une ligne du panier est à livrer → une adresse est requise. */
  besoinAdresse: boolean;
  total: number;

  // commandes / suivi
  orders: CommandeDTO[];
  /** Résout à false en cas d'échec, plutôt que d'échouer silencieusement. */
  reloadOrders: () => Promise<boolean>;
  /** Crée une Commande par restaurant du panier (ceux hors zone/fermés sont
   *  écartés, voir `exclusions` dans la réponse). Ne modifie PAS le panier —
   *  à l'appelant de retirer les restaurants effectivement commandés une
   *  fois le paiement confirmé (`removeCartForRestaurants`). */
  checkout: (mode?: PaymentMode, utiliserPoints?: boolean) => Promise<CommandeGroupeDTO>;
  activeOrder: CommandeDTO | null;
  trackStep: number;
}

const AppContext = createContext<AppContextValue | null>(null);

const PREFS_KEY = '@menu_prefs';

export function AppProvider({ children }: { children: React.ReactNode }) {
  const toast = useToast();
  const [mode, setMode] = useState<ThemeMode>('dark');
  const [notifsEnabled, setNotifsEnabledState] = useState(true);
  const [promoEnabled, setPromoEnabledState] = useState(true);

  // Charge / persiste les préférences
  useEffect(() => {
    AsyncStorage.getItem(PREFS_KEY).then(raw => {
      if (!raw) return;
      try {
        const p = JSON.parse(raw);
        if (p.mode === 'light' || p.mode === 'dark') setMode(p.mode);
        if (typeof p.notifs === 'boolean') setNotifsEnabledState(p.notifs);
        if (typeof p.promo === 'boolean') setPromoEnabledState(p.promo);
      } catch { /* préférences corrompues : on repart des défauts */ }
    });
  }, []);
  const persistPrefs = (patch: Record<string, unknown>) => {
    AsyncStorage.mergeItem(PREFS_KEY, JSON.stringify(patch)).catch(() => {
      toast.error('Ce réglage n\'a pas pu être enregistré.');
    });
  };
  const setNotifsEnabled = (v: boolean) => { setNotifsEnabledState(v); persistPrefs({ notifs: v }); };
  const setPromoEnabled = (v: boolean) => { setPromoEnabledState(v); persistPrefs({ promo: v }); };

  // auth
  const [user, setUser] = useState<UserDTO | null>(null);
  const userRef = useRef<UserDTO | null>(null);
  userRef.current = user;
  const [authReady, setAuthReady] = useState(false);
  // Dérivé de l'e-mail : reste juste après un redémarrage de l'app.
  const estDemo = estCompteDemo(user?.email);

  // catalogue
  const [categories, setCategories] = useState<Category[]>([]);
  const [restaurants, setRestaurants] = useState<Resto[]>([]);
  const [plats, setPlats] = useState<Dish[]>([]);
  const [dataLoading, setDataLoading] = useState(true);
  const [dataError, setDataError] = useState<ErrorInfo | null>(null);

  // bannières promo (accueil)
  const [bannieres, setBannieres] = useState<BanniereDTO[]>([]);
  // Dernière version connue : en mémoire seulement (pas de persistance disque),
  // donc redemandée au serveur au redémarrage de l'app — c'est voulu.
  const bannieresVersionRef = useRef<string | null>(null);

  // état utilisateur
  const [likes, setLikes] = useState<Record<number, boolean>>({});
  const [follows, setFollows] = useState<Record<number, boolean>>({});
  const [pubLikes, setPubLikes] = useState<Record<number, boolean>>({});
  const [cart, setCart] = useState<Record<string, LignePanier>>({});
  const [orders, setOrders] = useState<CommandeDTO[]>([]);
  const [addresses, setAddresses] = useState<AdresseDTO[]>([]);
  const [deliveryAddress, setDeliveryAddress] = useState<DeliveryTarget | null>(null);
  // Position de la zone du client : adresse de livraison choisie, sinon GPS.
  const positionZoneRef = useRef<{ lat: number; lon: number } | null>(null);
  // Pays du client : profil, sinon celui du téléphone
  const paysClient = (): string | undefined => userRef.current?.pays_code || deviceCountry() || undefined;

  // géolocalisation & recommandations
  const [userLoc, setUserLoc] = useState<{ lat: number; lon: number } | null>(null);
  const [recommended, setRecommended] = useState<Dish[]>([]);
  const [recoRestos, setRecoRestos] = useState<Resto[]>([]);
  const [positionUsed, setPositionUsed] = useState(false);
  const userLocRef = useRef<{ lat: number; lon: number } | null>(null);
  userLocRef.current = userLoc;

  /** Position de l'utilisateur (permission demandée une fois, échec silencieux). */
  const getLocation = useCallback(async (): Promise<{ lat: number; lon: number } | null> => {
    try {
      const { status } = await Location.requestForegroundPermissionsAsync();
      if (status !== 'granted') return null;
      const last = await Location.getLastKnownPositionAsync();
      const pos = last ?? await Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.Balanced });
      if (!pos) return null;
      const loc = { lat: pos.coords.latitude, lon: pos.coords.longitude };
      userLocRef.current = loc;
      setUserLoc(loc);
      return loc;
    } catch {
      return null;
    }
  }, []);

  /** Charge les suggestions personnalisées (proximité + popularité + fraîcheur). */
  const reloadRecommendations = useCallback(async () => {
    try {
      const loc = positionZoneRef.current ?? userLoc ?? await getLocation();
      const reco = await menu.fetchRecommendations(loc?.lat, loc?.lon, 20, paysClient());
      setPositionUsed(reco.position_utilisee);
      setRecommended(reco.plats.map(p => ({
        ...mapPlat(p), distanceKm: p.distance_km, etaMin: p.temps_estime,
      })));
      setRecoRestos(reco.restaurants.map(r => ({
        ...mapResto(r), distanceKm: r.distance_km, etaMin: r.temps_estime,
      })));
    } catch {
      // pas bloquant : l'accueil retombe sur les plats populaires
    }
  }, [userLoc, getLocation]);

  // ─── Chargement initial ────────────────────────────────────
  const reloadCatalogue = useCallback(async () => {
    setDataLoading(true);
    setDataError(null);
    try {
      // Le serveur marque `dans_zone` d'après cette position (sinon la ville du profil)
      const pos = positionZoneRef.current;
      const zone = { ...(pos ? { lat: pos.lat, lon: pos.lon } : {}), pays: paysClient() };
      const [cats, restos, dishes] = await Promise.all([
        menu.fetchCategories(),
        menu.fetchRestaurants(undefined, zone),
        menu.fetchPlats(zone),
      ]);
      setCategories(cats.map(mapCategory));
      setRestaurants(restos.map(mapResto));
      setPlats(dishes.map(mapPlat));
    } catch (e) {
      setDataError(describeError(e, 'Le menu n\'a pas pu être chargé.'));
    } finally {
      setDataLoading(false);
    }
  }, []);

  /** Vérifie une version légère avant de retélécharger la liste complète
   *  (images incluses) — appelée à chaque arrivée sur l'accueil. */
  const checkBannieres = useCallback(async () => {
    try {
      // Ciblage par pays / ville / position — lus via des refs pour toujours
      // envoyer les valeurs à jour (compte connecté, dernière position connue).
      const u = userRef.current;
      const loc = userLocRef.current;
      const cible: menu.CibleBannieres = {
        pays: u?.pays_code || deviceCountry() || undefined,
        ville: u?.ville || undefined,
        lat: loc?.lat, lon: loc?.lon,
      };
      const { version } = await menu.fetchBannieresVersion(cible);
      if (version === bannieresVersionRef.current) return;
      const list = await menu.fetchBannieres(cible);
      bannieresVersionRef.current = version;
      setBannieres(list);
    } catch {
      // hors ligne ou erreur réseau : on garde la liste déjà en mémoire
    }
  }, []);

  const loadUserState = useCallback(async () => {
    // Trois chargements indépendants, en parallèle ; un échec n'empêche pas
    // les autres d'hydrater l'état. Seuls les identifiants sont demandés.
    const [favs, abos, liked] = await Promise.allSettled([
      menu.fetchFavorisIds(), menu.fetchAbonnementsIds(), publications.fetchPublicationsLikees(),
    ]);
    if (favs.status === 'fulfilled') setLikes(Object.fromEntries(favs.value.map(f => [f.plat, true])));
    if (abos.status === 'fulfilled') setFollows(Object.fromEntries(abos.value.map(a => [a.restaurant, true])));
    if (liked.status === 'fulfilled') setPubLikes(Object.fromEntries(liked.value.map(p => [p.id, true])));
  }, []);

  // Renvoie false en cas d'échec plutôt que de laisser l'appelant deviner :
  // le rafraîchissement en tâche de fond (polling) ignore ce résultat
  // volontairement (pas de toast à chaque coupure passagère), mais une
  // action explicite (pull-to-refresh) peut s'en servir pour prévenir l'utilisateur.
  const reloadOrders = useCallback(async (): Promise<boolean> => {
    try {
      const all = await menu.fetchOrders();
      // On masque les commandes dont le paiement mobile money n'a pas abouti :
      // tant que ce n'est pas payé, ce n'est pas une commande (ça reste au panier).
      setOrders(all.filter(o => o.paiement_confirme !== false));
      return true;
    } catch {
      setOrders([]);
      return false;
    }
  }, []);

  // ─── Adresses de livraison ─────────────────────────────────
  const reloadAddresses = useCallback(async () => {
    try {
      const list = await addr.fetchAddresses();
      setAddresses(list);
      // Sélectionne l'adresse par défaut si aucune n'est encore choisie
      setDeliveryAddress(cur => {
        if (cur) return cur;
        const def = list.find(a => a.is_default) ?? list[0];
        return def
          ? { adresse: def.adresse, details: def.details, latitude: Number(def.latitude), longitude: Number(def.longitude), label: def.label, savedId: def.id }
          : null;
      });
    } catch {
      setAddresses([]);
    }
  }, []);

  const addAddress = useCallback(async (a: addr.NewAddress) => {
    const created = await addr.createAddress(a);
    await reloadAddresses();
    return created;
  }, [reloadAddresses]);

  const removeAddress = useCallback(async (id: number) => {
    await addr.deleteAddress(id);
    setDeliveryAddress(cur => (cur?.savedId === id ? null : cur));
    await reloadAddresses();
  }, [reloadAddresses]);

  const makeDefaultAddress = useCallback(async (id: number) => {
    await addr.setDefaultAddress(id);
    await reloadAddresses();
  }, [reloadAddresses]);

  useEffect(() => {
    (async () => {
      const stored = await authService.getStoredUser();
      if (stored) setUser(stored);
      setAuthReady(true);
      // Tout part en parallèle : ces chargements sont indépendants. Enchaînés
      // un par un, ils faisaient attendre l'accueil plusieurs secondes.
      const taches: Promise<unknown>[] = [reloadCatalogue(), reloadRecommendations(), checkBannieres()];
      if (stored) {
        registerForPush();
        if (stored.role === 'client') {
          taches.push(
            loadUserState(), reloadOrders(), reloadAddresses(),
            // Les points ont pu évoluer côté serveur depuis la dernière session.
            refreshUser(),
          );
        }
      }
      await Promise.allSettled(taches);
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // ─── Auth ──────────────────────────────────────────────────
  const signIn = async (email: string, password: string) => {
    const u = await authService.login(email, password);
    await ouvrirSession(u);
    return u;
  };
  const signInWithProvider = async (fournisseur: Fournisseur) => {
    const jeton = await obtenirJeton(fournisseur);
    if (!jeton) return null;
    const u = await authService.loginWithProvider(jeton);
    await ouvrirSession(u);
    return u;
  };
  const ouvrirSession = async (u: UserDTO) => {
    setUser(u);
    reloadCatalogue(); // ordre des plats personnalisé (ville, goûts) — sans bloquer l'entrée
    registerForPush();
    if (u.role === 'client') {
      await Promise.allSettled([loadUserState(), reloadOrders(), reloadAddresses()]);
    }
  };
  const register = async (p: authService.RegisterParams) => {
    const u = await authService.registerClient(p);
    setUser(u);
    reloadCatalogue();
    await Promise.allSettled([reloadOrders(), reloadAddresses()]);
  };
  const updateUser = async (p: authService.ProfileUpdate) => {
    const villeAvant = user?.ville;
    const u = await authService.updateProfile(p);
    setUser(u);
    // Nouvelle ville → les plats locaux changent
    if ((u.ville ?? '') !== (villeAvant ?? '')) reloadCatalogue();
  };

  /** Recharge le profil depuis le serveur.
   *  Indispensable pour les points : ils évoluent côté serveur (quelqu'un
   *  aime ou commente votre publication), sans aucune action de votre part. */
  const refreshUser = useCallback(async () => {
    try {
      const frais = await authService.fetchProfile();
      setUser(frais);
      await authService.storeUser(frais);
    } catch {
      // Hors ligne ou session expirée : on garde la copie locale.
    }
  }, []);
  // Stable (useCallback) : des écrans s'en servent dans leurs dépendances d'effet.
  const signOut = useCallback(async () => {
    // L'état mémoire est vidé quoi qu'il arrive : si l'effacement du stockage
    // échouait, l'écran de connexion verrait encore un utilisateur et
    // renverrait aussitôt dans l'app.
    try { await authService.logout(); } catch { /* best-effort */ }
    resetPushRegistration();
    reinitialiserSync();  // le prochain compte repart de zéro (versions, WebSocket)
    setUser(null);
    setLikes({});
    setFollows({});
    setPubLikes({});
    setCart({});
    setOrders([]);
    setAddresses([]);
    setDeliveryAddress(null);
  }, []);

  // Session périmée (token invalidé / refresh échoué) : le client HTTP a déjà
  // effacé les jetons, on remet l'app dans l'état déconnecté.
  useEffect(() => {
    setAuthExpiredHandler(() => {
      setUser(null);
      setLikes({});
      setFollows({});
      setPubLikes({});
      setOrders([]);
      setAddresses([]);
      setDeliveryAddress(null);
    });
    return () => setAuthExpiredHandler(null);
  }, []);

  // ─── Thème ─────────────────────────────────────────────────
  const toggleTheme = () => setMode(m => {
    const next = m === 'dark' ? 'light' : 'dark';
    persistPrefs({ mode: next });
    return next;
  });

  // ─── Caches de lookup ──────────────────────────────────────
  const restoMap = useMemo(() => new Map(restaurants.map(r => [r.id, r])), [restaurants]);
  const dishMap = useMemo(() => new Map(plats.map(d => [d.id, d])), [plats]);
  const restoById = useCallback((id: number) => restoMap.get(id), [restoMap]);
  const dishById = useCallback((id: number) => dishMap.get(id), [dishMap]);
  const dishesOfResto = useCallback((id: number) => plats.filter(d => d.restoId === id), [plats]);
  // ─── Zone du client (15 km, sa ville, son pays) ────────────
  const positionZone = useMemo(() => {
    if (deliveryAddress?.latitude != null && deliveryAddress?.longitude != null) {
      return { lat: Number(deliveryAddress.latitude), lon: Number(deliveryAddress.longitude) };
    }
    return userLoc;
  }, [deliveryAddress?.latitude, deliveryAddress?.longitude, userLoc]);
  positionZoneRef.current = positionZone;

  // Nouvelle position (adresse changée, GPS obtenu) : la zone change, on recharge.
  // Clé arrondie (~1 km) : de petits mouvements ne relancent rien.
  const cleZone = positionZone ? `${positionZone.lat.toFixed(2)},${positionZone.lon.toFixed(2)}` : '';
  const cleZonePrecedente = useRef(cleZone);
  useEffect(() => {
    if (cleZone === cleZonePrecedente.current) return;
    cleZonePrecedente.current = cleZone;
    reloadCatalogue();
    reloadRecommendations();
  }, [cleZone, reloadCatalogue, reloadRecommendations]);

  const restosDeLaZone = useMemo(() => restaurants.filter(r => r.dansZone), [restaurants]);
  const platsDeLaZone = useMemo(() => plats.filter(d => d.dansZone), [plats]);
  const zoneEtat: 'ok' | 'vide' | 'inconnue' =
    !positionZone && !user?.ville && !user?.pays_code && !deviceCountry()
      ? 'inconnue' : (restosDeLaZone.length ? 'ok' : 'vide');
  const paramsZone = useMemo<menu.PositionZone>(() => ({
    ...(positionZone ? { lat: positionZone.lat, lon: positionZone.lon } : {}),
    pays: user?.pays_code || deviceCountry() || undefined,
  }), [positionZone, user?.pays_code]);
  // Zone vide / inconnue : repli sur tout (le serveur a mis les plus proches en tête)
  const restosZone = restosDeLaZone.length ? restosDeLaZone : restaurants;
  const platsZone = platsDeLaZone.length ? platsDeLaZone : plats;

  const popular = useMemo(() => {
    const pop = platsZone.filter(d => d.isPopular);
    return (pop.length ? pop : platsZone).slice(0, 8);
  }, [platsZone]);
  const favList = useMemo(() => plats.filter(d => likes[d.id]), [plats, likes]);

  // ─── Favoris (optimiste puis réconcilié avec la réponse serveur) ───────
  const toggleLike = (id: number) => {
    setLikes(s => ({ ...s, [id]: !s[id] }));
    menu.toggleFavori(id)
      .then(res => setLikes(Object.fromEntries(res.favoris.map(p => [p, true]))))
      .catch(() => {
        setLikes(s => ({ ...s, [id]: !s[id] }));
        toast.error("Impossible d'enregistrer ce favori. Réessayez.");
      });
  };
  const toggleFollow = (id: number) => {
    setFollows(s => ({ ...s, [id]: !s[id] }));
    menu.toggleAbonnement(id)
      .then(res => setFollows(Object.fromEntries(res.abonnements.map(r => [r, true]))))
      .catch(() => {
        setFollows(s => ({ ...s, [id]: !s[id] }));
        toast.error("Impossible de mettre à jour l'abonnement. Réessayez.");
      });
  };

  // ─── Likes de publications (même schéma optimiste/réconcilié) ──────────
  const togglePubLike = (id: number) => {
    setPubLikes(s => ({ ...s, [id]: !s[id] }));
    publications.togglePublicationLike(id)
      .then(res => setPubLikes(Object.fromEntries(res.publications_likees.map(p => [p, true]))))
      .catch(() => {
        setPubLikes(s => ({ ...s, [id]: !s[id] }));
        toast.error("Impossible d'enregistrer ce j'aime. Réessayez.");
      });
  };

  const reloadPubLikes = useCallback(async () => {
    try {
      const liked = await publications.fetchPublicationsLikees();
      setPubLikes(Object.fromEntries(liked.map(p => [p.id, true])));
    } catch {
      // Utilisateur déconnecté : on n'écrase pas l'état existant.
    }
  }, []);

  // ─── Panier ────────────────────────────────────────────────
  // Le panier est indexé par CLÉ DE LIGNE (plat + compléments choisis), et non
  // par plat : le même Poulet DG avec des frites et avec du riz sont deux
  // lignes distinctes, à quantités et prix distincts.
  // Devise du panier = celle de ses plats (un panier n'en a jamais qu'une)
  const cartDevise = useMemo(() => {
    for (const ligne of Object.values(cart)) {
      const d = dishMap.get(ligne.platId);
      if (d) return d.devise;
    }
    return null;
  }, [cart, dishMap]);

  const addToCart = (
    platId: number, qty = 1, complements: ComplementChoisi[] = [], emporter?: boolean,
  ): boolean => {
    // Si l'appelant ne précise pas le mode, on force « à emporter » pour un
    // restaurant qui ne fait pas de livraison (le bouton panier n'est même
    // proposé dans ce cas que si la vente à emporter est active — voir
    // components/cards.tsx et app/dish/[id].tsx).
    const dish = dishMap.get(platId);
    // Un seul paiement par panier, donc une seule devise (le serveur le refuse aussi)
    if (dish && cartDevise && dish.devise !== cartDevise) return false;
    const resto = dish ? restoMap.get(dish.restoId) : undefined;
    const emporterEffectif = emporter ?? (resto ? !resto.livraisonActive : false);
    const cle = cleLigne(platId, complements.map(c => c.optionId), emporterEffectif);
    setCart(s => ({
      ...s,
      [cle]: {
        platId,
        complements,
        emporter: emporterEffectif,
        qty: (s[cle]?.qty || 0) + qty,
      },
    }));
    return true;
  };

  /** Bascule une ligne entre livré / à emporter : la clé de ligne dépend du
   *  mode, donc on retire l'ancienne et on réinsère sous la nouvelle (fusion
   *  des quantités si une ligne identique existe déjà dans l'autre mode). */
  const cartSetEmporter = (cle: string, emporter: boolean) => setCart(s => {
    const ligne = s[cle];
    if (!ligne || ligne.emporter === emporter) return s;
    // Restaurant sans livraison : impossible de repasser une ligne en « livré ».
    const dish = dishMap.get(ligne.platId);
    const resto = dish ? restoMap.get(dish.restoId) : undefined;
    if (!emporter && resto && !resto.livraisonActive) return s;
    const nouvelleCle = cleLigne(ligne.platId, ligne.complements.map(c => c.optionId), emporter);
    const next = { ...s };
    delete next[cle];
    next[nouvelleCle] = {
      ...ligne,
      emporter,
      qty: (next[nouvelleCle]?.qty || 0) + ligne.qty,
    };
    return next;
  });

  const cartInc = (cle: string) => setCart(s => (
    s[cle] ? { ...s, [cle]: { ...s[cle], qty: s[cle].qty + 1 } } : s
  ));

  const cartDec = (cle: string) => setCart(s => {
    const ligne = s[cle];
    if (!ligne) return s;
    const next = { ...s };
    if (ligne.qty <= 1) delete next[cle];
    else next[cle] = { ...ligne, qty: ligne.qty - 1 };
    return next;
  });

  const cartRemove = (cle: string) => setCart(s => {
    const next = { ...s }; delete next[cle]; return next;
  });

  const clearCart = () => setCart({});

  const cartLines = useMemo<CartLine[]>(
    () => Object.entries(cart)
      .map(([cle, ligne]) => {
        const dish = dishMap.get(ligne.platId);
        if (!dish) return null;
        const supplement = ligne.complements.reduce((a, c) => a + c.supplement, 0);
        return {
          cle, dish, qty: ligne.qty,
          complements: ligne.complements,
          supplement,
          prixUnitaire: dish.price + supplement,
          emporter: ligne.emporter ?? false,
        };
      })
      .filter((l): l is CartLine => l !== null),
    [cart, dishMap],
  );

  const cartCount = useMemo(
    () => Object.values(cart).reduce((a, l) => a + l.qty, 0), [cart],
  );

  /** Retire du panier exactement ce qui a été commandé : même restaurant ET
   *  même mode (livré / à emporter). Un restaurant dont seule la partie livrée
   *  a été payée garde ainsi ses plats à emporter, et inversement. */
  const removeCartForCommandes = (commandes: { restaurant: number | null; emporter?: boolean }[]) => {
    const payes = new Set(
      commandes.filter(c => c.restaurant != null).map(c => `${c.restaurant}|${c.emporter ? 'E' : 'L'}`),
    );
    if (!payes.size) return;
    setCart(s => {
      const next: typeof s = {};
      for (const [cle, ligne] of Object.entries(s)) {
        const dish = dishMap.get(ligne.platId);
        if (dish && payes.has(`${dish.restoId}|${ligne.emporter ? 'E' : 'L'}`)) continue; // commandé → retiré
        next[cle] = ligne;
      }
      return next;
    });
  };

  const removeCartForRestaurants = (restoIds: number[]) => {
    if (!restoIds.length) return;
    const aRetirer = new Set(restoIds);
    setCart(s => {
      const next: typeof s = {};
      for (const [cle, ligne] of Object.entries(s)) {
        const dish = dishMap.get(ligne.platId);
        if (dish && aRetirer.has(dish.restoId)) continue; // commandé → retiré
        next[cle] = ligne;
      }
      return next;
    });
  };

  // ─── Panier groupé par restaurant + frais de livraison PAR restaurant ──
  // Chaque restaurant du panier a son propre barème et sa propre distance à
  // l'adresse choisie : impossible de résumer ça en un frais unique dès que
  // le panier mélange plusieurs restaurants.
  // Seuls les restaurants ayant au moins une ligne LIVRÉE ont besoin d'une
  // estimation de frais (les lignes à emporter n'ont jamais de livraison).
  const cartRestoIdsKey = useMemo(
    () => Array.from(new Set(cartLines.filter(l => !l.emporter).map(l => l.dish.restoId)))
      .sort((a, b) => a - b).join(','),
    [cartLines],
  );

  // Estimations RÉELLES (serveur), une par restaurant du panier. Le serveur
  // refait le même calcul — et le fige — à la création de chaque commande.
  const [estimations, setEstimations] = useState<
    Record<number, { frais: number | null; distanceKm: number | null; horsZone: boolean } | undefined>
  >({});

  const estimLat = deliveryAddress?.latitude ?? userLoc?.lat ?? null;
  const estimLon = deliveryAddress?.longitude ?? userLoc?.lon ?? null;

  useEffect(() => {
    if (!cartRestoIdsKey || !deliveryAddress) { setEstimations({}); return; }
    const restoIds = cartRestoIdsKey.split(',').map(Number);
    let annule = false;
    const t = setTimeout(async () => {
      const resultats = await Promise.all(restoIds.map(async (id) => {
        try {
          const r = await menu.estimerFraisLivraison({
            restaurant: id,
            latitude: estimLat != null ? Number(estimLat) : null,
            longitude: estimLon != null ? Number(estimLon) : null,
          });
          return [id, { frais: r.frais_livraison, distanceKm: r.distance_km, horsZone: r.hors_zone }] as const;
        } catch {
          return [id, undefined] as const; // repli silencieux sur l'estimation locale
        }
      }));
      if (!annule) setEstimations(Object.fromEntries(resultats));
    }, 400);
    return () => { annule = true; clearTimeout(t); };
  }, [cartRestoIdsKey, deliveryAddress, estimLat, estimLon]);

  // ─── Créneaux de livraison ────────────────────────────────────
  // Pour chaque groupe (restaurant, livré / à emporter) : le serveur dit s'il
  // est livrable maintenant et propose les heures programmables. Rechargé quand
  // les plats du panier changent, et toutes les 5 minutes (les heures passent).
  const groupesPlatsKey = useMemo(() => {
    const parGroupe = new Map<string, Set<number>>();
    cartLines.forEach(l => {
      const cle = `${l.dish.restoId}|${l.emporter ? 'E' : 'L'}`;
      parGroupe.set(cle, (parGroupe.get(cle) ?? new Set()).add(l.dish.id));
    });
    return Array.from(parGroupe.entries())
      .map(([cle, ids]) => `${cle}=${Array.from(ids).sort((a, b) => a - b).join(',')}`)
      .sort().join(';');
  }, [cartLines]);
  const [creneauxGroupes, setCreneauxGroupes] = useState<Record<string, CreneauxRestoDTO | undefined>>({});
  const [tickCreneaux, setTickCreneaux] = useState(0);
  useEffect(() => {
    const t = setInterval(() => setTickCreneaux(n => n + 1), 5 * 60000);
    return () => clearInterval(t);
  }, []);
  useEffect(() => {
    if (!groupesPlatsKey) { setCreneauxGroupes({}); return; }
    let annule = false;
    const groupes = groupesPlatsKey.split(';').map(g => {
      const [cle, ids] = g.split('=');
      return { cle, ids: ids.split(',').map(Number) };
    });
    Promise.all(groupes.map(async ({ cle, ids }) => {
      try {
        const [bloc] = await menu.fetchCreneauxPanier(ids);
        return [cle, bloc] as const;
      } catch {
        return [cle, undefined] as const; // hors ligne / ancien serveur : dès que possible
      }
    })).then(res => { if (!annule) setCreneauxGroupes(Object.fromEntries(res)); });
    return () => { annule = true; };
  }, [groupesPlatsKey, tickCreneaux]);

  const [heuresProgrammees, setHeuresProgrammees] = useState<Record<string, string | null>>({});
  const programmerGroupe = useCallback((cle: string, heure: string | null) => {
    setHeuresProgrammees(prev => ({ ...prev, [cle]: heure }));
  }, []);

  // ─── Paiement par restaurant ─────────────────────────────────
  // Groupes DÉCOCHÉS par le client (tout est coché par défaut, y compris un
  // restaurant ajouté plus tard). Ils restent au panier mais ne sont ni
  // comptés dans le total, ni envoyés à la commande.
  const [groupesDecoches, setGroupesDecoches] = useState<Set<string>>(new Set());
  const basculerGroupePanier = useCallback((cle: string) => {
    setGroupesDecoches(prev => {
      const next = new Set(prev);
      if (next.has(cle)) next.delete(cle); else next.add(cle);
      return next;
    });
  }, []);
  const selectionnerTousGroupes = useCallback((tous: boolean, cles: string[]) => {
    setGroupesDecoches(tous ? new Set() : new Set(cles));
  }, []);

  const cartGroups = useMemo<CartGroup[]>(() => {
    // Groupe = (restaurant, mode de retrait) : des plats livrés et des plats à
    // emporter d'un même restaurant forment deux groupes → deux commandes.
    const parGroupe = new Map<string, { restoId: number; emporter: boolean; lines: CartLine[] }>();
    cartLines.forEach(l => {
      const cle = `${l.dish.restoId}|${l.emporter ? 'E' : 'L'}`;
      const g = parGroupe.get(cle) ?? { restoId: l.dish.restoId, emporter: l.emporter, lines: [] };
      g.lines.push(l);
      parGroupe.set(cle, g);
    });
    return Array.from(parGroupe.values()).map(({ restoId, emporter, lines }) => {
      const resto = restoMap.get(restoId);
      const subtotal = lines.reduce((a, l) => a + l.prixUnitaire * l.qty, 0);
      const cle = `${restoId}|${emporter ? 'E' : 'L'}`;
      // Créneaux : sans réponse du serveur, on suppose « dès que possible »
      // (le serveur tranchera au paiement). Une heure choisie qui n'est plus
      // proposée (passée entre-temps) est ignorée.
      const creneaux = creneauxGroupes[cle];
      const livrableMaintenant = creneaux?.livrable_maintenant ?? true;
      const choisie = heuresProgrammees[cle] ?? null;
      const heureProgrammee = choisie && creneaux?.jours.some(j => j.heures.includes(choisie)) ? choisie : null;
      // Rien de proposable (restaurant fermé…) : on ne bloque pas, le serveur l'écartera avec son motif.
      const heureRequise = !livrableMaintenant && !heureProgrammee && !!creneaux?.jours.length;
      const programmation = { creneaux, livrableMaintenant, heureProgrammee, heureRequise };
      if (emporter) {
        // Retrait sur place : ni frais, ni distance, jamais hors zone.
        return { restoId, resto, lines, subtotal, deliveryFee: 0, distanceKm: null, horsZone: false, emporter: true, cle, selectionne: !groupesDecoches.has(cle), ...programmation };
      }
      // Repli local, affiché le temps que le serveur réponde (ou s'il échoue).
      const fraisLocal = resto?.paliersLivraison?.length
        ? resto.paliersLivraison[0].prix
        : (() => {
            const platFees = lines.map(l => l.dish.fraisLivraison).filter(f => f > 0);
            return platFees.length ? Math.max(...platFees) : (resto?.fraisLivraison ?? DELIVERY_FEE);
          })();
      const estim = estimations[restoId];
      const horsZone = estim?.horsZone ?? false;
      const deliveryFee = horsZone
        ? 0
        : (estim && estim.frais != null ? estim.frais : fraisLocal);
      return { restoId, resto, lines, subtotal, deliveryFee, distanceKm: estim?.distanceKm ?? null, horsZone, emporter: false, cle, selectionne: !groupesDecoches.has(cle), ...programmation };
    });
  }, [cartLines, restoMap, estimations, groupesDecoches, creneauxGroupes, heuresProgrammees]);

  // Agrégats PAYABLES : un restaurant hors zone n'entre dans aucun des deux —
  // ses plats restent visibles au panier mais ne comptent pas dans le total.
  // Payable = coché par le client ET livrable (pas hors zone)
  const groupesPayables = useMemo(() => cartGroups.filter(g => g.selectionne && !g.horsZone), [cartGroups]);
  const subtotal = useMemo(
    () => groupesPayables.reduce((a, g) => a + g.subtotal, 0), [groupesPayables],
  );
  const deliveryFee = useMemo(
    () => groupesPayables.reduce((a, g) => a + g.deliveryFee, 0), [groupesPayables],
  );
  // Groupes livrés uniquement (les groupes à emporter n'ont ni frais ni zone).
  const groupesLivres = useMemo(() => cartGroups.filter(g => g.selectionne && !g.emporter), [cartGroups]);
  // Vrai seulement si TOUS les groupes livrés sont hors zone (et qu'il y en a) —
  // un panier partiellement hors zone, ou 100 % à emporter, reste commandable.
  const deliveryHorsZone = groupesLivres.length > 0 && groupesLivres.every(g => g.horsZone);
  // Une adresse n'est requise que si au moins un groupe COCHÉ est à livrer.
  const besoinAdresse = groupesLivres.length > 0;

  // ─── Commandes / suivi ─────────────────────────────────────
  const checkout = async (
    mode: PaymentMode = 'especes', utiliserPoints = false,
  ): Promise<CommandeGroupeDTO> => {
    // Seuls les restaurants cochés sont commandés ; les autres restent au panier.
    const lignesChoisies = groupesPayables.flatMap(g => g.lines.map(l => ({ l, heure: g.heureProgrammee })));
    if (!lignesChoisies.length) throw new Error('Sélectionnez au moins un restaurant à payer.');
    const sansHeure = groupesPayables.filter(g => g.heureRequise);
    if (sansHeure.length) {
      throw new Error(`Choisissez une heure de livraison pour ${sansHeure.map(g => g.resto?.name ?? 'ce restaurant').join(', ')}.`);
    }
    if (besoinAdresse && (!deliveryAddress || !deliveryAddress.adresse)) {
      throw new Error('Choisissez un lieu de livraison.');
    }
    // Un item par ligne de panier, TOUS restaurants confondus : le serveur
    // retrouve lui-même le restaurant de chaque plat_id (seule source de
    // vérité) et crée une Commande par restaurant livrable / à emporter.
    const items = lignesChoisies.map(({ l, heure }) => ({
      plat_id: l.dish.id,
      quantite: l.qty,
      // On n'envoie QUE les identifiants d'options : le serveur retrouve les
      // prix lui-même. Transmettre un montant depuis l'app le rendrait
      // falsifiable.
      complements: l.complements.map(c => c.optionId),
      emporter: l.emporter,
      // Même heure pour tous les plats du groupe → une seule commande programmée.
      livraison_prevue_le: heure,
    }));
    const adresseText = deliveryAddress
      ? [deliveryAddress.adresse, deliveryAddress.details].filter(Boolean).join(' — ')
      : '';
    const groupe = await menu.createOrderGroup({
      adresse_livraison: adresseText, items, mode_paiement: mode,
      // Coordonnées GPS précises du lieu de livraison → carte du livreur + suivi
      latitude: deliveryAddress?.latitude ?? userLoc?.lat ?? null,
      longitude: deliveryAddress?.longitude ?? userLoc?.lon ?? null,
      utiliser_points: utiliserPoints,
    });
    // La dépense de points modifie le solde : on resynchronise le profil.
    if (utiliserPoints) await refreshUser();
    // On NE MODIFIE PAS le panier ici : pour le mobile money, la commande
    // n'existe vraiment qu'une fois payée. C'est à l'appelant de retirer les
    // restaurants effectivement commandés une fois le paiement confirmé
    // (espèces tout de suite, mobile money après le webhook) via
    // `removeCartForRestaurants` — les restaurants exclus (hors zone…)
    // restent au panier dans tous les cas.
    await reloadOrders();
    return groupe;
  };

  const activeOrder = useMemo(() => {
    const live = orders.filter(o => !['livree', 'recuperee', 'refusee', 'annulee'].includes(o.statut));
    return (live[0] ?? orders[0]) ?? null;
  }, [orders]);
  const trackStep = useMemo(
    () => (activeOrder ? statutToStep(activeOrder.livraison_statut || activeOrder.statut) : 0),
    [activeOrder],
  );

  const colors = useMemo(() => getPalette(mode), [mode]);

  const value: AppContextValue = {
    mode, colors, toggleTheme,
    notifsEnabled, setNotifsEnabled, promoEnabled, setPromoEnabled,
    user, authReady, estDemo, signIn, signInWithProvider, register, signOut, updateUser, refreshUser,
    addresses, reloadAddresses, addAddress, removeAddress, makeDefaultAddress, deliveryAddress, setDeliveryAddress,
    categories, restaurants, plats, restosZone, platsZone, zoneEtat, positionZone, paramsZone, popular,
    dataLoading, dataError, reloadCatalogue,
    bannieres, checkBannieres,
    userLoc, recommended, recoRestos, positionUsed, reloadRecommendations,
    restoById, dishById, dishesOfResto,
    likes, toggleLike, favList,
    follows, toggleFollow, isFollowing: (id) => !!follows[id],
    pubLikes, togglePubLike, reloadPubLikes,
    cart, addToCart, cartDevise, cartInc, cartDec, cartRemove, cartSetEmporter, clearCart, removeCartForRestaurants,
    removeCartForCommandes, basculerGroupePanier, selectionnerTousGroupes, programmerGroupe,
    cartLines, cartGroups, cartCount, subtotal, deliveryFee, deliveryHorsZone, besoinAdresse,
    total: subtotal + deliveryFee,
    orders, reloadOrders, checkout, activeOrder, trackStep,
  };

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}

export function useApp(): AppContextValue {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error('useApp doit être utilisé dans un AppProvider');
  return ctx;
}
