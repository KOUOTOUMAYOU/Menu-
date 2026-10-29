// ═══════════════════════════════════════════════════════════
//  Créneaux de livraison d'un restaurant / d'un plat.
//  Même règle que backend/core/creneaux.py : évaluée EN DIRECT à
//  l'heure du restaurant (décalage UTC envoyé par l'API), jamais à
//  celle du téléphone — un client à Douala qui regarde un restaurant
//  de Dakar voit les heures de Dakar.
//  Le serveur revalide tout au paiement.
// ═══════════════════════════════════════════════════════════

import type { HorairesDTO, PlageDTO } from '../services/dto';

const JOUR = 24 * 60;
const SEMAINE = 7 * JOUR;

export const NOMS_JOURS = ['Lundi', 'Mardi', 'Mercredi', 'Jeudi', 'Vendredi', 'Samedi', 'Dimanche'];
const COURTS = ['Lun', 'Mar', 'Mer', 'Jeu', 'Ven', 'Sam', 'Dim'];

export interface Horaires {
  /** true : livraison à toute heure (aucun créneau fixé). */
  touteHeure: boolean;
  plages: PlageDTO[];
  /** Décalage UTC du restaurant, en minutes (Douala : 60). */
  decalage: number;
}

export function mapHoraires(d: HorairesDTO | null | undefined): Horaires | null {
  // Serveur antérieur aux créneaux : comportement historique (toute heure).
  if (!d) return null;
  return { touteHeure: d.toute_heure, plages: d.plages ?? [], decalage: d.decalage_minutes ?? 0 };
}

const minutes = (hhmm: string) => {
  const [h, m] = hhmm.split(':').map(Number);
  return (h || 0) * 60 + (m || 0);
};

/** Plages → intervalles [début, fin) en minutes depuis lundi 00:00 (cf. horaire_de côté serveur). */
function intervalles(h: Horaires): [number, number][] {
  const res: [number, number][] = [];
  for (const p of h.plages) {
    const d = p.jour * JOUR + minutes(p.debut);
    const duree = ((minutes(p.fin) - minutes(p.debut)) % JOUR + JOUR) % JOUR || JOUR;
    const f = d + duree;
    if (f <= SEMAINE) res.push([d, f]);
    else res.push([d, SEMAINE], [0, f - SEMAINE]);
  }
  return res.sort((a, b) => a[0] - b[0]);
}

/** Heure « murale » du restaurant : un Date dont les champs UTC sont l'heure locale du restaurant. */
const murale = (instant: Date, decalage: number) => new Date(instant.getTime() + decalage * 60000);
const minuteSemaine = (m: Date) => ((m.getUTCDay() + 6) % 7) * JOUR + m.getUTCHours() * 60 + m.getUTCMinutes();

export interface EtatLivraison {
  livrableMaintenant: boolean;
  /** Fin du créneau en cours (null : toute heure ou fermé). */
  jusqua: Date | null;
  /** Début du prochain créneau, si on est hors créneau (null : aucun). */
  prochain: Date | null;
}

export function etatLivraison(h: Horaires | null | undefined, maintenant = new Date()): EtatLivraison {
  if (!h || h.touteHeure) return { livrableMaintenant: true, jusqua: null, prochain: null };
  const ints = intervalles(h);
  if (!ints.length) return { livrableMaintenant: false, jusqua: null, prochain: null };
  const m = minuteSemaine(murale(maintenant, h.decalage));
  const base = maintenant.getTime() - (maintenant.getTime() % 60000);
  const dans = ints.find(([d, f]) => d <= m && m < f);
  if (dans) {
    // Un créneau qui finit dimanche 24:00 peut se prolonger lundi 00:00.
    let fin = dans[1];
    if (fin === SEMAINE && ints[0][0] === 0) fin = SEMAINE + ints[0][1];
    return { livrableMaintenant: true, jusqua: new Date(base + (fin - m) * 60000), prochain: null };
  }
  const attente = Math.min(...ints.map(([d]) => (((d - m) % SEMAINE) + SEMAINE) % SEMAINE));
  return { livrableMaintenant: false, jusqua: null, prochain: new Date(base + attente * 60000) };
}

/** « 12:00 » → « 12h », « 12:30 » → « 12h30 » (heure du restaurant). */
function heure(instant: Date, decalage: number): string {
  const m = murale(instant, decalage);
  const mm = m.getUTCMinutes();
  return `${m.getUTCHours()}h${mm ? String(mm).padStart(2, '0') : ''}`;
}

/** « aujourd'hui », « demain », « mercredi » — jours du restaurant. */
function jourRelatif(instant: Date, decalage: number, maintenant: Date): string {
  const jour = (d: Date) => Math.floor(murale(d, decalage).getTime() / 86400000);
  const ecart = jour(instant) - jour(maintenant);
  if (ecart <= 0) return "aujourd'hui";
  if (ecart === 1) return 'demain';
  return NOMS_JOURS[(murale(instant, decalage).getUTCDay() + 6) % 7].toLowerCase();
}

/** Phrase courte : « Livre jusqu'à 15h », « Livre à partir de 19h », « Prochaine livraison demain à 12h ». */
export function resumeLivraison(h: Horaires | null | undefined, maintenant = new Date()): string {
  if (!h || h.touteHeure) return 'Livraison à toute heure';
  const e = etatLivraison(h, maintenant);
  if (e.livrableMaintenant) return e.jusqua ? `Livre jusqu'à ${heure(e.jusqua, h.decalage)}` : 'Livre maintenant';
  if (!e.prochain) return 'Pas de livraison cette semaine';
  const jour = jourRelatif(e.prochain, h.decalage, maintenant);
  return jour === "aujourd'hui"
    ? `Livre à partir de ${heure(e.prochain, h.decalage)}`
    : `Prochaine livraison ${jour} à ${heure(e.prochain, h.decalage)}`;
}

const libellePlage = (p: PlageDTO) =>
  p.debut === p.fin ? 'Toute la journée' : `${p.debut.replace(':', 'h')} – ${p.fin.replace(':', 'h')}`;

/** Semaine regroupée : [{ jours: 'Lun – Ven', plages: '12h00 – 15h00 · 19h00 – 22h00' }, …]. */
export function semaine(h: Horaires): { jours: string; plages: string }[] {
  const parJour = COURTS.map((_, i) =>
    h.plages.filter(p => p.jour === i).map(libellePlage).join(' · ') || 'Pas de livraison');
  const lignes: { jours: string; plages: string }[] = [];
  let debut = 0;
  for (let i = 1; i <= 7; i++) {
    if (i === 7 || parJour[i] !== parJour[debut]) {
      lignes.push({
        jours: i - 1 === debut ? COURTS[debut] : `${COURTS[debut]} – ${COURTS[i - 1]}`,
        plages: parJour[debut],
      });
      debut = i;
    }
  }
  return lignes;
}

/** Décalage UTC (minutes) porté par une heure ISO du serveur (« +01:00 »). */
function decalageIso(iso: string, repli: number): number {
  const m = /([+-])(\d{2}):(\d{2})$/.exec(iso);
  return m ? (m[1] === '-' ? -1 : 1) * (Number(m[2]) * 60 + Number(m[3])) : repli;
}

/** « demain à 12h30 » : une heure ISO du serveur, à l'heure du restaurant. */
export function quandIso(iso: string, maintenant = new Date()): string {
  const decalage = decalageIso(iso, -maintenant.getTimezoneOffset());
  const instant = new Date(iso);
  return `${jourRelatif(instant, decalage, maintenant)} à ${heure(instant, decalage)}`;
}

/** « Livraison prévue mercredi à 12h30 » pour une commande programmée. */
export function libelleProgramme(iso: string | null | undefined, emporter = false, maintenant = new Date()): string {
  if (!iso) return '';
  return `${emporter ? 'Retrait prévu' : 'Livraison prévue'} ${quandIso(iso, maintenant)}`;
}

/** « 12h30 » d'une heure ISO renvoyée par le serveur, à l'heure du restaurant. */
export function heureIso(iso: string): string {
  return heure(new Date(iso), decalageIso(iso, 0));
}

/** Statut court d'un restaurant pour les listes : ouvert, fermé, ou ouvert
 *  mais hors créneau (« Précommande » : on commande pour plus tard). */
export function statutResto(r: { isOpen: boolean; horaires: Horaires | null }, maintenant = new Date()):
  'ouvert' | 'ferme' | 'precommande' {
  if (!r.isOpen) return 'ferme';
  return etatLivraison(r.horaires, maintenant).livrableMaintenant ? 'ouvert' : 'precommande';
}

export const LIBELLE_STATUT_RESTO = { ouvert: 'Ouvert', ferme: 'Fermé', precommande: 'Précommande' } as const;

/** Commande vue en cuisine : sa préparation « commence » à sa création, ou,
 *  si elle est programmée, à l'heure prévue moins le délai de préparation —
 *  pour qu'une commande passée la veille n'apparaisse pas en retard. */
export function debutPreparation(c: { created_at: string; livraison_prevue_le?: string | null; delai_estime?: number | null }): string {
  if (!c.livraison_prevue_le) return c.created_at;
  return new Date(new Date(c.livraison_prevue_le).getTime() - (c.delai_estime ?? 0) * 60000).toISOString();
}

/** Jour (« AAAA-MM-JJ ») auquel une commande concerne le restaurant : celui
 *  de son heure prévue si elle est programmée, sinon celui de sa création. */
export const jourDeCommande = (c: { created_at: string; livraison_prevue_le?: string | null }) =>
  (c.livraison_prevue_le ?? c.created_at).slice(0, 10);
