// ═══════════════════════════════════════════════════════════
//  Garde de navigation des layouts à onglets (client, livreur,
//  restaurant). Remplace <Redirect> : rendu par un layout qui reste
//  monté pendant la navigation, il relançait un replace à chaque
//  rendu (« Maximum update depth exceeded »). Ici la redirection
//  part une seule fois par destination.
// ═══════════════════════════════════════════════════════════

import { useEffect, useRef } from 'react';
import { useRouter, type Href } from 'expo-router';

/** Redirige vers `dest` (une fois) ; renvoie vrai tant qu'une redirection est due. */
export function useRedirectOnce(dest: Href | null): boolean {
  const router = useRouter();
  const deja = useRef<Href | null>(null);
  useEffect(() => {
    if (dest == null) { deja.current = null; return; }
    if (deja.current === dest) return;
    deja.current = dest;
    router.replace(dest);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dest]);
  return dest != null;
}
