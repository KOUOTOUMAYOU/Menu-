// ═══════════════════════════════════════════════════════════
//  Temps réel hybride — un seul moteur partagé par toute l'app.
//
//  · Polling léger : GET /api/sync renvoie des numéros de version par
//    domaine (commandes, messages, missions, pool). Seuls les écrans
//    abonnés au domaine qui a bougé rechargent leurs données.
//  · Rythme adaptatif : 3 s quand un écran « en direct » est ouvert
//    (suivi de commande, chat, mission), 15 s sinon, rien sans abonné,
//    rien en arrière-plan.
//  · WebSocket : si le serveur l'annonce (REALTIME_WS), l'app s'y connecte
//    et réagit instantanément ; le polling ralentit alors à 60 s (filet).
//    Sur hébergement mutualisé, le serveur ne l'annonce pas : polling seul.
// ═══════════════════════════════════════════════════════════

import { useCallback, useEffect, useRef } from 'react';
import { AppState, type AppStateStatus } from 'react-native';
import { useFocusEffect } from '@react-navigation/native';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { apiGet } from '../services/http';
import { API_BASE_URL, AUTH_TOKEN_KEY } from '../constants/api';

export type DomaineSync = 'commandes' | 'messages' | 'missions' | 'pool';

interface ReponseSync { versions: Record<string, number>; ws: boolean; ws_chemin: string | null }
interface Abonne { domaines: DomaineSync[]; rappel: () => void; rapide: boolean }

const RYTHME_RAPIDE = 3000;
const RYTHME_NORMAL = 15000;
const RYTHME_AVEC_WS = 60000;
const RECONNEXION_WS = 10000;

const abonnes = new Set<Abonne>();
let versions: Record<string, number> | null = null;
let minuteur: ReturnType<typeof setTimeout> | null = null;
let enCours = false;
let premierPlan = AppState.currentState === 'active';
let ws: WebSocket | null = null;
let wsChemin: string | null = null;
let reconnexion: ReturnType<typeof setTimeout> | null = null;

function rythme() {
  if (ws && ws.readyState === WebSocket.OPEN) return RYTHME_AVEC_WS;
  return [...abonnes].some(a => a.rapide) ? RYTHME_RAPIDE : RYTHME_NORMAL;
}

function planifier(delai = rythme()) {
  if (minuteur) clearTimeout(minuteur);
  minuteur = null;
  if (!abonnes.size || !premierPlan) return;
  minuteur = setTimeout(verifier, delai);
}

function notifier(domaine: string) {
  abonnes.forEach(a => { if (a.domaines.includes(domaine as DomaineSync)) a.rappel(); });
}

/** Une requête : compare les versions et prévient les écrans concernés. */
async function verifier() {
  if (enCours || !abonnes.size || !premierPlan) return;
  enCours = true;
  try {
    const r = await apiGet<ReponseSync>('/sync', { auth: true });
    const anciennes = versions;
    versions = r.versions;
    // Premier appel : simple point de départ (les écrans viennent de charger)
    if (anciennes) {
      Object.keys(r.versions).forEach(d => { if (r.versions[d] !== anciennes[d]) notifier(d); });
    }
    wsChemin = r.ws ? r.ws_chemin : null;
    if (wsChemin && !ws) connecterWs();
  } catch {
    // hors ligne / session expirée : on réessaiera au prochain tour
  } finally {
    enCours = false;
    planifier();
  }
}

async function connecterWs() {
  if (!wsChemin || ws || !premierPlan || !abonnes.size) return;
  const jeton = await AsyncStorage.getItem(AUTH_TOKEN_KEY);
  if (!jeton) return;
  const base = API_BASE_URL.replace(/\/api\/?$/, '').replace(/^http/, 'ws');
  try {
    const socket = new WebSocket(`${base}${wsChemin}?token=${encodeURIComponent(jeton)}`);
    ws = socket;
    socket.onmessage = e => {
      try {
        const msg = JSON.parse(String(e.data));
        // L'événement déclenche une vérification immédiate : les versions
        // restent la source de vérité (pas de double rechargement).
        if (msg.type === 'sync') verifier();
      } catch { /* message illisible : ignoré */ }
    };
    socket.onopen = () => planifier();
    socket.onclose = () => {
      if (ws === socket) ws = null;
      planifier();  // retour au polling rapide
      if (reconnexion) clearTimeout(reconnexion);
      reconnexion = setTimeout(connecterWs, RECONNEXION_WS);
    };
    socket.onerror = () => socket.close();
  } catch {
    ws = null;
  }
}

function fermerWs() {
  if (reconnexion) clearTimeout(reconnexion);
  reconnexion = null;
  const s = ws;
  ws = null;
  s?.close();
}

AppState.addEventListener('change', (etat: AppStateStatus) => {
  premierPlan = etat === 'active';
  if (premierPlan) { verifier(); connecterWs(); }   // retour dans l'app : rattrapage immédiat
  else { planifier(); fermerWs(); }                 // arrière-plan : plus rien ne tourne
});

/** À appeler quand une notification push arrive : synchronisation immédiate. */
export function declencherSync() {
  if (abonnes.size) verifier();
}

/** Oublie l'état (déconnexion) : le prochain compte repart de zéro. */
export function reinitialiserSync() {
  versions = null;
  fermerWs();
}

/**
 * Recharge les données d'un écran quand son domaine change côté serveur.
 * Actif seulement quand l'écran est affiché (focus).
 *   useTempsReel('commandes', reloadOrders, { rapide: true })
 */
export function useTempsReel(
  domaines: DomaineSync | DomaineSync[],
  rappel: () => void,
  { rapide = false }: { rapide?: boolean } = {},
) {
  const ref = useRef(rappel);
  useEffect(() => { ref.current = rappel; }, [rappel]);
  const cle = Array.isArray(domaines) ? domaines.join(',') : domaines;

  useFocusEffect(useCallback(() => {
    const abonne: Abonne = { domaines: cle.split(',') as DomaineSync[], rappel: () => ref.current(), rapide };
    abonnes.add(abonne);
    verifier();      // point de départ / rattrapage à l'arrivée sur l'écran
    connecterWs();
    return () => {
      abonnes.delete(abonne);
      if (!abonnes.size) { planifier(); fermerWs(); }
      else planifier();
    };
  }, [cle, rapide]));
}
