// Formes des réponses de l'API Django (côté client)

export interface UserDTO {
  id: number;
  username: string;
  email: string;
  first_name: string;
  last_name: string;
  role: string;
  telephone?: string;
  allergies?: string;
  /** Localisation déclarée à l'inscription (pays_code = ISO alpha-2). */
  pays?: string;
  pays_code?: string;
  ville?: string;
  avatar?: string | null;
  /** Fidélité : solde de points et niveau déduit (bronze/argent/or). */
  points_solde?: number;
  niveau?: NiveauFidelite;
  /** Livreur : compte mobile money cible des versements + soldes. */
  paiement_numero?: string;
  paiement_operateur?: '' | 'mtn_money' | 'orange_money';
  gain_total?: string;
  nombre_livraisons?: number;
  solde_livreur?: number;
  /** Faux pour un compte créé via Google/Apple (aucun mot de passe défini). */
  a_mot_de_passe?: boolean;
}

export type NiveauFidelite = 'bronze' | 'argent' | 'or';

export interface AuthDTO {
  token: string;
  refresh?: string;
  user: UserDTO;
}

export interface CategorieDTO {
  id: number;
  nom: string;
  description?: string;
  /** « icone » (clé Lucide dans `icone`) ou « image » (`icone_image`) */
  icone_type?: 'icone' | 'image';
  icone: string;
  icone_image?: string | null;
  image_presentation?: string | null;
  nb_plats?: number;
}

export interface PlatDTO {
  id: number;
  restaurant: number;
  restaurant_nom: string | null;
  categorie: number | null;
  categorie_nom: string | null;
  nom: string;
  description: string;
  prix: string;          // prix de base fixé par le restaurant
  prix_client?: number;  // prix payé par le client (base + pourcentage plateforme)
  devise?: string;       // devise du restaurant (XAF, XOF…) — absente sur un ancien serveur
  dans_zone?: boolean;   // restaurant dans la zone du client (listes de l'accueil / page Plats)
  frais_livraison?: string; // frais de livraison du plat (fixé par le restaurant)
  /** Options à choisir : un seul choix par groupe. */
  groupes_complements?: {
    id: number; nom: string; obligatoire: boolean;
    options: { id: number; nom: string; supplement: number }[];
  }[];
  /** Ce qui vient avec le plat : information seule. */
  elements_inclus?: string[];
  image: string | null;
  images: string[];
  is_available: boolean;
  is_popular: boolean;
  allergies: string;
  ingredients: string;
  composition: string[];
  note: number;
  nombre_notes: number;
  ma_note: number | null;
  nombre_commandes: number;
  nombre_likes: number;
  /** Date d'ajout du plat — sert au tri « Nouveautés ». */
  /** Moments de repas où le plat est servi (bannières horaires). */
  moments?: number[];
  created_at?: string;
  /** Horaire EFFECTIF de livraison (restaurant ∩ plat). Absent : serveur antérieur. */
  horaires?: HorairesDTO;
  /** Le plat a ses propres créneaux (sinon il suit son restaurant). */
  horaires_propres?: boolean;
}

/** Plage de livraison d'un jour (heure du restaurant). `fin` < `debut` : finit
 *  le lendemain ; `debut` = `fin` : journée entière. */
export interface PlageDTO {
  jour: number;     // 0 = lundi … 6 = dimanche
  debut: string;    // « HH:MM »
  fin: string;
}

/** Créneaux de livraison (backend/core/creneaux.py, resume()). */
export interface HorairesDTO {
  toute_heure: boolean;
  plages: PlageDTO[] | null;
  decalage_minutes: number;
  livrable_maintenant: boolean;
  prochain_creneau: string | null;
}

/** Réponse de GET /client/creneaux/ : un bloc par restaurant du panier. */
export interface CreneauxRestoDTO {
  restaurant_id: number;
  restaurant_nom: string;
  livrable_maintenant: boolean;
  prochain_creneau: string | null;
  delai_minutes: number;
  jours: { date: string; libelle: string; heures: string[] }[];
}

export type FondBanniereType = 'image' | 'couleur' | 'degrade';

export interface BanniereDTO {
  id: number;
  badge: string;
  titre: string;
  sous_titre: string;
  texte_couleur: string;
  /** Repas relié — le bouton « Commander » n'existe que si non-null. */
  plat: number | null;
  bouton_texte_couleur: string;
  bouton_fond_couleur: string;
  fond_type: FondBanniereType;
  fond_image: string | null;
  fond_couleur: string;
  fond_degrade_debut: string;
  fond_degrade_fin: string;
  image_droite: string | null;
}

export interface MessageDTO {
  id: number;
  sender: 'client' | 'restaurant';
  texte: string;
  image: string | null;
  is_read: boolean;
  created_at: string;
}

export interface ConversationDTO {
  id: number;
  plat: number;
  plat_details: PlatDTO;
  restaurant: number;
  restaurant_nom: string | null;
  dernier_message: MessageDTO | null;
  non_lus: number;
  updated_at: string;
}

export interface NoteResultDTO {
  ma_note: number;
  note: number;
  nombre_notes: number;
}

export interface AdresseDTO {
  id: number;
  label: string;
  adresse: string;
  details: string;
  latitude: string;
  longitude: string;
  is_default: boolean;
  created_at: string;
}

export interface RestoDTO {
  id: number;
  nom: string;
  devise?: string;
  dans_zone?: boolean;
  description: string;
  adresse: string;
  ville: string;
  latitude: string | null;
  longitude: string | null;
  logo: string | null;
  cover_image: string | null;
  is_open: boolean;
  note_moyenne: number;
  temps_livraison_moyen: number;
  frais_livraison: string;
  /** Barème de livraison par distance (trié par jusqu_a_km croissant). Vide = tarif unique. */
  paliers_livraison?: PalierLivraisonDTO[];
  prix_reservation?: string;
  /** Services optionnels du restaurant — le bouton correspondant n'est affiché
   *  dans l'app que si le service est actif. */
  reservations_actives?: boolean;
  plats_a_emporter_actifs?: boolean;
  livraison_active?: boolean;
  nombre_plats: number;
  nombre_abonnes: number;
  is_following?: boolean;
  plat_du_jour?: number | null;
  plats?: PlatDTO[];
  horaires?: HorairesDTO;
}

export interface PalierLivraisonDTO {
  jusqu_a_km: string;
  prix: string;
}

/** Réponse de POST /client/livraison/estimer */
export interface EstimationLivraisonDTO {
  frais_livraison: number | null;
  distance_km: number | null;
  hors_zone: boolean;
}

export interface LigneCommandeDTO {
  id: number;
  plat: number | null;
  plat_details: PlatDTO | null;
  quantite: number;
  prix_unitaire: string;
}

export interface CommandeDTO {
  id: number;
  statut: string;
  /** Devise de tous les montants de la commande (celle du restaurant). */
  devise?: string;
  livraison_statut: string | null;
  montant_total: string;
  frais_livraison?: string;
  part_livreur?: string;
  /** Renseigné selon le demandeur (client complet, contact réduit pour le livreur, sinon null). */
  client_details?: {
    id: number; first_name: string; last_name: string; telephone: string;
  } | null;
  adresse_livraison: string;
  /** Commande à retirer sur place (pas de livraison, pas de frais). */
  emporter?: boolean;
  /** Code de retrait à présenter au restaurant — renseigné pour le seul client
   *  propriétaire, une fois la commande à emporter payée. */
  code_retrait?: string | null;
  notes: string;
  delai_estime: number | null;
  /** Commande programmée : heure de livraison/retrait (ISO, heure du restaurant). Null = dès que possible. */
  livraison_prevue_le?: string | null;
  created_at: string;
  restaurant: number | null;
  restaurant_details: RestoDTO | null;
  lignes: LigneCommandeDTO[];
  // false tant qu'un paiement mobile money n'a pas abouti (commande « fantôme »).
  paiement_confirme?: boolean;
  // Suivi cartographique en direct (présent dès qu'une livraison existe).
  suivi?: SuiviDTO | null;
}

/** Restaurant écarté d'un checkout groupé (hors zone, fermé, panier vide
 *  pour lui…) — ses plats restent dans le panier local. */
export interface ExclusionCommandeDTO {
  restaurant_id: number;
  restaurant_nom: string;
  motif: 'hors_zone' | 'ferme' | 'aucun_plat_valide' | 'complement_invalide'
    | 'hors_creneau' | 'heure_invalide' | 'livraison_indisponible' | 'emporter_indisponible';
  message: string;
  distance_km: number | null;
}

/** Panier multi-restaurant : une Commande par restaurant livrable, réglées
 *  en un seul paiement. `exclusions` liste les restaurants écartés (paiement
 *  partiel assumé) — absents de `commandes`. */
export interface CommandeGroupeDTO {
  id: number;
  montant_total: string;
  devise?: string;
  paiement_confirme: boolean;
  /** en_attente / complete / echouee / remboursee (null sans paiement en ligne). */
  paiement_statut?: string | null;
  commandes: CommandeDTO[];
  exclusions: ExclusionCommandeDTO[];
  created_at: string;
}

// ─── Publications (fil social) ───────────────────────────────
export interface AuteurMiniDTO {
  id: number;
  prenom: string;
  nom: string;
  pseudo: string;
  avatar: string | null;
  points: number;
  niveau: 'bronze' | 'argent' | 'or';
}

export interface PublicationMediaDTO {
  id: number;
  type: 'image' | 'video';
  /** Version allégée servie dans le fil (aperçu ~1080 px côté serveur). */
  url: string;
  /** Fichier d'origine, pour un affichage plein écran. */
  url_original: string;
  /** Miniature en data-URI, affichée pendant le chargement de `url`. */
  flou: string;
  ordre: number;
}

export interface PublicationPlatDTO {
  id: number;
  nom: string;
  prix: number;
  devise?: string;
  image: string | null;
}

export interface CommentaireDTO {
  id: number;
  texte: string;
  created_at: string;
  auteur_details: AuteurMiniDTO;
  peut_supprimer: boolean;
}

export interface PublicationDTO {
  id: number;
  restaurant: number;
  restaurant_nom: string;
  restaurant_logo: string | null;
  texte: string;
  statut: string;
  created_at: string;
  medias: PublicationMediaDTO[];
  plat: number | null;
  plat_details: PublicationPlatDTO | null;
  /** Non nul uniquement pour une contribution client. */
  auteur_details: AuteurMiniDTO | null;
  nombre_likes: number;
  nombre_commentaires: number;
  est_like: boolean;
  est_abonne: boolean;
  peut_supprimer: boolean;
  /** Présent seulement sur le détail. */
  commentaires?: CommentaireDTO[];
}

export interface FeedPageDTO {
  resultats: PublicationDTO[];
  /** À renvoyer tel quel pour la page suivante (fige le classement). */
  curseur: string;
  a_suivant: boolean;
  /** 'ok' (zone du client), 'vide' (rien près de lui : publications de partout), 'inconnue'. */
  zone?: 'ok' | 'vide' | 'inconnue';
}

export interface PublicationLikeToggleDTO {
  liked: boolean;
  publication: number;
  publications_likees: number[];
  nombre_likes: number;
}

export interface GeoPointDTO { lat: number; lon: number; }

export interface SuiviDTO {
  statut: string;
  livreur: { nom: string | null; telephone: string; note: number } | null;
  livreur_position: GeoPointDTO | null;
  destination: GeoPointDTO | null;
  restaurant_position: GeoPointDTO | null;
  code_present: boolean;
  eta_minutes?: number | null;
  /** Présent seulement pour le livreur assigné / le client / le resto. */
  client?: { nom: string; telephone: string; adresse: string } | null;
}

// ─── Livraison libre (app livreur) ───────────────────────────
export interface MissionPoolDTO {
  id: number;
  devise?: string;
  restaurant: {
    nom: string; adresse: string; ville: string;
    latitude: number | null; longitude: number | null;
  } | null;
  zone_livraison: string;
  montant_total: string;
  frais_livraison: string;
  part_livreur: string;
  nb_articles: number;
  created_at: string;
  livraison_prevue_le?: string | null;
}

export interface CourseLivraisonDTO {
  id: number;
  commande: number;
  statut: 'assignee' | 'en_collecte' | 'en_livraison' | 'livree_sans_code' | 'livree' | 'echec';
  code_confirmation: string;
  confirmee_par: string;
  motif_sans_code: string;
  latitude_actuelle: string | null;
  longitude_actuelle: string | null;
  estimated_delivery_time: string | null;
  delivered_at: string | null;
  created_at: string;
}

/** Une course active = la commande complète (contact client visible) + le bloc livraison. */
export interface CourseDTO extends CommandeDTO {
  livraison: CourseLivraisonDTO;
}

export interface RecoPlatDTO extends PlatDTO {
  score: number;
  distance_km: number | null;
  temps_estime: number | null;
}

export interface RecoRestoDTO extends RestoDTO {
  score: number;
  distance_km: number | null;
  temps_estime: number | null;
}

export interface RecommandationsDTO {
  position_utilisee: boolean;
  plats: RecoPlatDTO[];
  restaurants: RecoRestoDTO[];
}

export interface FavoriToggleDTO {
  liked: boolean;
  plat: number;
  favoris: number[];
}

export interface AbonnementToggleDTO {
  following: boolean;
  restaurant: number;
  abonnements: number[];
}

/** Réponse d'initiation de paiement CamerPay (commande ou réservation).
 *  `free` = réservation gratuite déjà confirmée (pas de paiement). */
export interface CamerPayPaymentDTO {
  /** Vide pour un paiement « push » (validation directement sur le téléphone). */
  payment_url?: string;
  payment_ref?: string;
  free?: boolean;
  flux?: 'redirection' | 'push';
  message?: string;
  agregateur?: string;
}

// ─── Galerie ─────────────────────────────────────────────────
export interface GalleryMediaDTO {
  id?: number;
  type: 'image' | 'video';
  url: string;
  legende: string;
  ordre?: number;
}
export interface GalleryDTO {
  medias: GalleryMediaDTO[];
  plats_photos: { type: 'image'; url: string; legende: string }[];
}

// ─── Réservations ────────────────────────────────────────────
export type ReservationStatut = 'en_attente' | 'acceptee' | 'refusee' | 'payee' | 'annulee';
export interface ReservationDTO {
  id: number;
  devise?: string;
  restaurant: number;
  restaurant_nom: string | null;
  nom: string;
  date_reservation: string;
  nombre_personnes: number;
  statut: ReservationStatut;
  prix: number;
  code: string;
  notes: string;
  created_at: string;
}

// ─── Formulaires de collecte (popup enquête) ─────────────────
export type QuestionCollecteType =
  | 'texte_court' | 'texte_long' | 'choix_unique' | 'choix_multiple' | 'liste'
  | 'grille_images' | 'note' | 'echelle' | 'oui_non' | 'nombre' | 'date';
export type VisuelType = 'aucune' | 'icone' | 'image';

export interface OptionCollecteDTO {
  id: number;
  libelle: string;
  icone_type: VisuelType;
  icone: string;        // clé Lucide (cf. lib/categoryIcons.ts)
  image: string | null;
}

export interface QuestionCollecteDTO {
  id: number;
  texte: string;
  aide: string;
  type: QuestionCollecteType;
  obligatoire: boolean;
  choix_multiples: boolean;
  icone_type: VisuelType;
  icone: string;
  image: string | null;
  options: OptionCollecteDTO[];
}

export interface FormulaireCollecteDTO {
  id: number;
  titre: string;
  description: string;
  image_entete: string | null;
  questions: QuestionCollecteDTO[];
}

/** Réponse à une question, au format attendu par l'API. */
export interface ReponseCollecteInput {
  question: number;
  texte?: string;
  nombre?: number;
  date?: string;        // AAAA-MM-JJ
  options?: number[];
}

// ─── Bannières horaires (moments de repas) ───────────────────
export interface MomentRepasDTO { id: number; nom: string; icone: string }
export type AnimationMoment =
  | 'lever_soleil' | 'soleil_zenith' | 'apres_midi' | 'coucher_soleil'
  | 'nuit_etoilee' | 'vapeur' | 'braises' | 'confettis' | 'aucune';

export interface BanniereMomentDTO {
  id: number;
  moments: MomentRepasDTO[];
  badge: string;
  titre: string;
  sous_titre: string;
  texte_couleur: string;
  icone: string;
  bouton_texte: string;
  bouton_fond_couleur: string;
  bouton_texte_couleur: string;
  fond_type: 'image' | 'couleur' | 'degrade';
  fond_image: string | null;
  fond_couleur: string;
  fond_degrade_debut: string;
  fond_degrade_fin: string;
  voile_opacite: number;          // 0 à 80 (%)
  animation: AnimationMoment;
  anim_couleur_1: string;
  anim_couleur_2: string;
  anim_vitesse: 'lente' | 'normale' | 'rapide';
  anim_intensite: number;         // 1 à 3
  anim_position: 'droite' | 'gauche';
  heure_debut: string;            // « HH:MM », heure locale du téléphone
  heure_fin: string;
  jours: number[];                // 0 = lundi … 6 = dimanche ; vide = tous
  date_debut: string | null;      // AAAA-MM-JJ
  date_fin: string | null;
  updated_at: string;
}
