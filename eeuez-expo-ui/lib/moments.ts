// ═══════════════════════════════════════════════════════════
//  Programmation des bannières horaires — à l'heure du téléphone.
//  Même règle que BanniereMoment.est_active_a (backend).
// ═══════════════════════════════════════════════════════════

import type { BanniereMomentDTO } from '../services/dto';

const minutes = (hhmm: string) => {
  const [h, m] = hhmm.split(':').map(Number);
  return (h || 0) * 60 + (m || 0);
};
const isoJour = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
/** 0 = lundi … 6 = dimanche (getDay() renvoie 0 = dimanche). */
const jourSemaine = (d: Date) => (d.getDay() + 6) % 7;

export function estActiveA(b: BanniereMomentDTO, maintenant: Date): boolean {
  const jour = isoJour(maintenant);
  if (b.date_debut && jour < b.date_debut) return false;
  if (b.date_fin && jour > b.date_fin) return false;
  const h = maintenant.getHours() * 60 + maintenant.getMinutes();
  const debut = minutes(b.heure_debut), fin = minutes(b.heure_fin);
  let dansPlage: boolean;
  let j = jourSemaine(maintenant);
  if (debut <= fin) {
    dansPlage = h >= debut && h < fin;
  } else {
    // Passe minuit : après minuit, c'est la plage commencée la veille
    const apresMinuit = h < fin;
    dansPlage = h >= debut || apresMinuit;
    if (apresMinuit) j = (j + 6) % 7;
  }
  return dansPlage && (!b.jours.length || b.jours.includes(j));
}

/** « 08:00 » → « 8h », « 08:30 » → « 8h30 ». */
export function formatHeure(hhmm: string): string {
  const [h, m] = hhmm.split(':');
  return `${Number(h)}h${m && m !== '00' ? m : ''}`;
}
