// ═══════════════════════════════════════════════════════════
//  Bannières horaires animées (moments de repas)
// ═══════════════════════════════════════════════════════════

import { apiGet, apiPost } from './http';
import type { BanniereMomentDTO } from './dto';

export interface CibleMoments { pays?: string; ville?: string; lat?: number; lon?: number }

/** Bannières candidates (ciblage + période) : l'app retient celles de
 *  l'instant, à l'heure locale du téléphone (cf. lib/moments.ts). */
export const fetchBannieresMoments = (cible: CibleMoments = {}) =>
  apiGet<BanniereMomentDTO[]>('/client/bannieres-moments', { query: { ...cible } });

/** Statistiques admin (best effort, sans bloquer l'interface). */
export const statBanniereMoment = (id: number, type: 'affichage' | 'clic') =>
  apiPost<{ ok: true }>(`/client/bannieres-moments/${id}/stat`, { type }).catch(() => undefined);
