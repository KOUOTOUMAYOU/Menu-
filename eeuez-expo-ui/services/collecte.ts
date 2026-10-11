// ═══════════════════════════════════════════════════════════
//  Formulaires de collecte — popup enquête à l'ouverture de l'app
// ═══════════════════════════════════════════════════════════

import { apiGet, apiPost } from './http';
import type { FormulaireCollecteDTO, ReponseCollecteInput } from './dto';

/** Même ciblage que les bannières (pays / ville / position, facultatifs). */
export interface CibleCollecte { pays?: string; ville?: string; lat?: number; lon?: number }

/** Le formulaire à montrer maintenant à ce client (un seul), ou null. */
export const fetchFormulaireAAfficher = (cible: CibleCollecte = {}) =>
  apiGet<{ formulaire: FormulaireCollecteDTO | null }>('/client/formulaires/a-afficher', { query: { ...cible }, auth: true });

export const repondreFormulaire = (id: number, reponses: ReponseCollecteInput[], cible: CibleCollecte = {}) =>
  apiPost<{ ok: true }>(`/client/formulaires/${id}/repondre`, { reponses, ...cible }, { auth: true });

/** Bouton fermer : enregistré comme « Non intéressé » côté admin. */
export const fermerFormulaire = (id: number, cible: CibleCollecte = {}) =>
  apiPost<{ ok: true }>(`/client/formulaires/${id}/fermer`, { ...cible }, { auth: true });
