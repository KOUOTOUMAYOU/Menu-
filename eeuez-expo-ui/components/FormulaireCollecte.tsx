// ═══════════════════════════════════════════════════════════
//  Popup « collecte de données » — enquête créée par l'admin
//
//  <CollecteGate /> (monté dans le layout client) demande au serveur, une
//  fois par ouverture de l'app et après le splash, s'il y a un formulaire à
//  montrer à ce client (ciblage pays / ville / zone géré côté serveur).
//  Le popup présente une question par étape. Fermer = « Non intéressé ».
// ═══════════════════════════════════════════════════════════

import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Animated, Easing, KeyboardAvoidingView, Modal, Platform, Pressable, ScrollView, StyleSheet,
  Text, TextInput, View, useWindowDimensions,
} from 'react-native';
import Reanimated, {
  FadeIn, FadeInLeft, FadeInRight, FadeOut, FadeOutLeft, FadeOutRight, ZoomIn,
} from 'react-native-reanimated';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { Image } from 'expo-image';
import { LinearGradient } from 'expo-linear-gradient';
import DateTimePicker, { type DateTimePickerEvent } from '@react-native-community/datetimepicker';
import {
  X, Check, ChevronDown, ChevronLeft, CalendarDays, Star, ThumbsUp, ThumbsDown, PartyPopper,
} from 'lucide-react-native';
import { AccentGradient, Brand, Radius, hexToRgba, type Palette } from '../constants/theme';
import { useApp } from '../context/AppContext';
import { categoryIcon } from '../lib/categoryIcons';
import { deviceCountry } from '../lib/geo';
import { bodyFont, displayFont, PressableScale } from './ui';
import { finDuSplash } from './AnimatedSplash';
import {
  fermerFormulaire, fetchFormulaireAAfficher, repondreFormulaire, type CibleCollecte,
} from '../services/collecte';
import type {
  FormulaireCollecteDTO, OptionCollecteDTO, QuestionCollecteDTO, ReponseCollecteInput, VisuelType,
} from '../services/dto';

type Reponses = Record<number, ReponseCollecteInput>;

const LIBELLES_NOTE = ['', 'Très décevant', 'Décevant', 'Correct', 'Très bien', 'Excellent !'];

function estVide(q: QuestionCollecteDTO, r?: ReponseCollecteInput): boolean {
  if (!r) return true;
  switch (q.type) {
    case 'choix_unique': case 'choix_multiple': case 'liste': case 'grille_images':
      return !r.options?.length;
    case 'note': case 'echelle': case 'nombre':
      return r.nombre === undefined || Number.isNaN(r.nombre);
    case 'date':
      return !r.date;
    default:
      return !r.texte?.trim();
  }
}

const isoDate = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

// ─── Garde : décide s'il faut ouvrir le popup ─────────────────
// Une seule vérification par lancement de l'app (un formulaire max par ouverture).
let dejaVerifie = false;

export function CollecteGate() {
  const { user, authReady, userLoc } = useApp();
  const [formulaire, setFormulaire] = useState<FormulaireCollecteDTO | null>(null);
  const cibleRef = useRef<CibleCollecte>({});

  useEffect(() => {
    if (!authReady || user?.role !== 'client' || dejaVerifie) return;
    dejaVerifie = true;
    let annule = false;
    (async () => {
      await finDuSplash;
      await new Promise(r => setTimeout(r, 900)); // laisse l'accueil apparaître
      const cible: CibleCollecte = {
        pays: user.pays_code || deviceCountry() || undefined,
        ville: user.ville || undefined,
        lat: userLoc?.lat, lon: userLoc?.lon,
      };
      cibleRef.current = cible;
      const { formulaire: f } = await fetchFormulaireAAfficher(cible);
      if (!annule && f?.questions.length) setFormulaire(f);
    })().catch(() => { /* hors ligne : on réessaiera à la prochaine ouverture */ });
    return () => { annule = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authReady, user?.id]);

  if (!formulaire) return null;
  return (
    <FormulaireCollectePopup
      formulaire={formulaire}
      cible={cibleRef.current}
      onClose={() => setFormulaire(null)}
    />
  );
}

// ─── Visuel d'une question / d'une réponse (icône Lucide ou image) ───
function Visuel({ type, icone, image, taille, couleur }: {
  type: VisuelType; icone: string; image: string | null; taille: number; couleur: string;
}) {
  if (type === 'image' && image) {
    return <Image source={{ uri: image }} style={{ width: taille, height: taille, borderRadius: taille * 0.28 }} contentFit="cover" transition={200} />;
  }
  const Icone = type === 'icone' ? categoryIcon(icone) : null;
  if (!Icone) return null;
  return (
    <View style={[styles.visuelIcone, { width: taille, height: taille, borderRadius: taille * 0.3, backgroundColor: hexToRgba(Brand.accent, 0.14) }]}>
      <Icone size={taille * 0.52} color={couleur} strokeWidth={2.1} />
    </View>
  );
}

// ─── Popup ────────────────────────────────────────────────────
function FormulaireCollectePopup({ formulaire, cible, onClose }: {
  formulaire: FormulaireCollecteDTO; cible: CibleCollecte; onClose: () => void;
}) {
  const { colors } = useApp();
  const insets = useSafeAreaInsets();
  const { height: H } = useWindowDimensions();
  const questions = formulaire.questions;
  const aIntro = !!(formulaire.description || formulaire.image_entete);

  // étape : -1 = intro, 0..n-1 = questions, n = merci
  const [etape, setEtape] = useState(aIntro ? -1 : 0);
  const [sens, setSens] = useState<1 | -1>(1);
  const [reponses, setReponses] = useState<Reponses>({});
  const [erreur, setErreur] = useState<string | null>(null);
  const [envoi, setEnvoi] = useState(false);
  const termine = etape === questions.length;

  // Entrée / sortie de la feuille
  const apparition = useRef(new Animated.Value(0)).current;
  useEffect(() => {
    Animated.spring(apparition, { toValue: 1, useNativeDriver: true, damping: 18, stiffness: 140, mass: 0.9 }).start();
  }, [apparition]);
  const disparaitre = (puis: () => void) => {
    Animated.timing(apparition, { toValue: 0, duration: 260, easing: Easing.in(Easing.cubic), useNativeDriver: true }).start(puis);
  };

  // Progression
  const progression = useRef(new Animated.Value(0)).current;
  useEffect(() => {
    const p = termine ? 1 : Math.max(0, etape + 1) / questions.length;
    Animated.timing(progression, { toValue: p, duration: 380, easing: Easing.out(Easing.cubic), useNativeDriver: false }).start();
  }, [etape, termine, questions.length, progression]);

  // Merci → fermeture automatique
  useEffect(() => {
    if (!termine) return;
    const t = setTimeout(() => disparaitre(onClose), 2000);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [termine]);

  const fermer = () => {
    if (termine) { disparaitre(onClose); return; }
    // Fermeture sans répondre → « Non intéressé » (best effort, hors ligne inclus)
    fermerFormulaire(formulaire.id, cible).catch(() => {});
    disparaitre(onClose);
  };

  const aller = (cibleEtape: number) => {
    setSens(cibleEtape > etape ? 1 : -1);
    setErreur(null);
    setEtape(cibleEtape);
  };

  const question = etape >= 0 && etape < questions.length ? questions[etape] : null;

  const suivant = async () => {
    if (!question) { aller(0); return; }
    if (question.obligatoire && estVide(question, reponses[question.id])) {
      setErreur('Merci de répondre à cette question.');
      return;
    }
    if (etape < questions.length - 1) { aller(etape + 1); return; }
    // Dernière question : envoi
    setEnvoi(true); setErreur(null);
    try {
      const liste = questions
        .filter(q => !estVide(q, reponses[q.id]))
        .map(q => reponses[q.id]);
      await repondreFormulaire(formulaire.id, liste, cible);
      aller(questions.length);
    } catch {
      setErreur("L'envoi a échoué. Vérifiez votre connexion et réessayez.");
    } finally {
      setEnvoi(false);
    }
  };

  const majReponse = (q: QuestionCollecteDTO, r: Omit<ReponseCollecteInput, 'question'>) => {
    setErreur(null);
    setReponses(prev => ({ ...prev, [q.id]: { question: q.id, ...r } }));
  };

  const translateY = apparition.interpolate({ inputRange: [0, 1], outputRange: [H * 0.6, 0] });
  const entree = sens === 1 ? FadeInRight : FadeInLeft;
  const sortie = sens === 1 ? FadeOutLeft : FadeOutRight;

  return (
    <Modal visible transparent animationType="none" statusBarTranslucent onRequestClose={fermer}>
      <Animated.View style={[StyleSheet.absoluteFill, styles.voile, { opacity: apparition }]}>
        <Pressable style={StyleSheet.absoluteFill} onPress={() => {}} />
      </Animated.View>

      <KeyboardAvoidingView style={styles.bas} behavior={Platform.OS === 'ios' ? 'padding' : undefined} pointerEvents="box-none">
        <Animated.View style={[
          styles.feuille,
          { backgroundColor: colors.page, borderColor: colors.border, maxHeight: H * 0.9, paddingBottom: insets.bottom + 16 },
          { transform: [{ translateY }], opacity: apparition },
        ]}>
          <View style={[styles.poignee, { backgroundColor: colors.border }]} />

          {/* En-tête : titre, compteur, fermer */}
          <View style={styles.entete}>
            <View style={{ flex: 1 }}>
              <Text numberOfLines={1} style={[bodyFont(12.5, '700'), { color: colors.muted }]}>{formulaire.titre}</Text>
              {question && (
                <Text style={[bodyFont(11.5, '600'), { color: colors.faint, marginTop: 1 }]}>
                  Question {etape + 1} sur {questions.length}
                </Text>
              )}
            </View>
            <PressableScale onPress={fermer}>
              <View style={[styles.boutonRond, { backgroundColor: colors.surface2 }]} accessibilityLabel="Fermer">
                <X size={18} color={colors.text} />
              </View>
            </PressableScale>
          </View>

          {etape >= 0 && (
            <View style={[styles.barre, { backgroundColor: colors.surface2 }]}>
              <Animated.View style={{
                height: '100%', borderRadius: 3, overflow: 'hidden',
                width: progression.interpolate({ inputRange: [0, 1], outputRange: ['0%', '100%'] }),
              }}>
                <LinearGradient colors={AccentGradient} start={{ x: 0, y: 0 }} end={{ x: 1, y: 0 }} style={StyleSheet.absoluteFill} />
              </Animated.View>
            </View>
          )}

          <ScrollView
            style={{ flexGrow: 0 }}
            contentContainerStyle={{ paddingBottom: 6 }}
            keyboardShouldPersistTaps="handled"
            showsVerticalScrollIndicator={false}
          >
            {etape === -1 && (
              <Reanimated.View key="intro" entering={FadeIn.duration(300)} exiting={FadeOutLeft.duration(200)}>
                {formulaire.image_entete && (
                  <Image source={{ uri: formulaire.image_entete }} style={styles.imageEntete} contentFit="cover" transition={250} />
                )}
                <Text style={[displayFont(23, '800'), { color: colors.text, marginTop: 6 }]}>{formulaire.titre}</Text>
                {!!formulaire.description && (
                  <Text style={[bodyFont(14.5, '500'), { color: colors.muted, marginTop: 8, lineHeight: 21 }]}>{formulaire.description}</Text>
                )}
                <Text style={[bodyFont(12.5, '600'), { color: colors.faint, marginTop: 14 }]}>
                  {questions.length} question{questions.length > 1 ? 's' : ''} · moins d'une minute
                </Text>
              </Reanimated.View>
            )}

            {question && (
              <Reanimated.View key={`q${question.id}`} entering={entree.duration(300)} exiting={sortie.duration(200)}>
                <EnteteQuestion question={question} colors={colors} />
                <View style={{ marginTop: 16 }}>
                  <ChampReponse
                    question={question}
                    reponse={reponses[question.id]}
                    onChange={r => majReponse(question, r)}
                    colors={colors}
                  />
                </View>
              </Reanimated.View>
            )}

            {termine && (
              <Reanimated.View key="merci" entering={FadeIn.duration(250)} style={styles.merci}>
                <Reanimated.View entering={ZoomIn.springify().damping(12)} style={styles.merciRond}>
                  <LinearGradient colors={[Brand.green, Brand.greenDark]} style={StyleSheet.absoluteFill} />
                  <Check size={44} color="#fff" strokeWidth={3} />
                </Reanimated.View>
                <Reanimated.View entering={FadeIn.delay(250).duration(300)} style={{ alignItems: 'center' }}>
                  <Text style={[displayFont(24, '800'), { color: colors.text, marginTop: 18 }]}>Merci ! <PartyPopper size={22} color={Brand.yellow} /></Text>
                  <Text style={[bodyFont(14, '500'), { color: colors.muted, marginTop: 6, textAlign: 'center' }]}>
                    Vos réponses nous aident à améliorer Menu pour vous.
                  </Text>
                </Reanimated.View>
              </Reanimated.View>
            )}
          </ScrollView>

          {!!erreur && (
            <Reanimated.Text entering={FadeIn.duration(200)} exiting={FadeOut.duration(150)} style={[bodyFont(13, '600'), styles.erreur]}>
              {erreur}
            </Reanimated.Text>
          )}

          {!termine && (
            <View style={styles.pied}>
              {etape > 0 && (
                <PressableScale onPress={() => aller(etape - 1)}>
                  <View style={[styles.boutonRetour, { borderColor: colors.border }]}>
                    <ChevronLeft size={20} color={colors.text} />
                  </View>
                </PressableScale>
              )}
              <PressableScale onPress={suivant} disabled={envoi} style={{ flex: 1 }}>
                <LinearGradient colors={AccentGradient} style={[styles.boutonPrincipal, envoi && { opacity: 0.7 }]}>
                  <Text style={[bodyFont(15.5, '800'), { color: '#fff' }]}>
                    {etape === -1 ? 'Commencer' : envoi ? 'Envoi…' : etape === questions.length - 1 ? 'Envoyer' : 'Suivant'}
                  </Text>
                </LinearGradient>
              </PressableScale>
            </View>
          )}
          {question && !question.obligatoire && etape < questions.length - 1 && estVide(question, reponses[question.id]) && (
            <Pressable onPress={() => aller(etape + 1)} hitSlop={8}>
              <Text style={[bodyFont(12.5, '700'), { color: colors.faint, textAlign: 'center', marginTop: 10 }]}>Passer cette question</Text>
            </Pressable>
          )}
        </Animated.View>
      </KeyboardAvoidingView>
    </Modal>
  );
}

function EnteteQuestion({ question, colors }: { question: QuestionCollecteDTO; colors: Palette }) {
  const grandeImage = question.icone_type === 'image' && !!question.image;
  return (
    <View>
      {grandeImage ? (
        <Image source={{ uri: question.image! }} style={styles.imageQuestion} contentFit="cover" transition={250} />
      ) : (
        <View style={{ marginBottom: 12 }}>
          <Visuel type={question.icone_type} icone={question.icone} image={question.image} taille={54} couleur={Brand.accentLight} />
        </View>
      )}
      <Text style={[displayFont(20, '800'), { color: colors.text, lineHeight: 26 }]}>
        {question.texte}
        {!question.obligatoire && <Text style={[bodyFont(12.5, '600'), { color: colors.faint }]}>  (facultatif)</Text>}
      </Text>
      {!!question.aide && <Text style={[bodyFont(13, '500'), { color: colors.muted, marginTop: 5 }]}>{question.aide}</Text>}
      {question.choix_multiples && !question.aide && (
        <Text style={[bodyFont(12.5, '600'), { color: colors.faint, marginTop: 5 }]}>Plusieurs choix possibles</Text>
      )}
    </View>
  );
}

// ─── Champs de réponse, par type ──────────────────────────────
interface ChampProps {
  question: QuestionCollecteDTO;
  reponse?: ReponseCollecteInput;
  onChange: (r: Omit<ReponseCollecteInput, 'question'>) => void;
  colors: Palette;
}

function ChampReponse(props: ChampProps) {
  switch (props.question.type) {
    case 'choix_unique': case 'choix_multiple': return <ChoixListe {...props} />;
    case 'liste': return <ListeDeroulante {...props} />;
    case 'grille_images': return <GrilleImages {...props} />;
    case 'note': return <Etoiles {...props} />;
    case 'echelle': return <Echelle {...props} />;
    case 'oui_non': return <OuiNon {...props} />;
    case 'date': return <ChampDate {...props} />;
    default: return <ChampTexte {...props} />;
  }
}

function basculer(q: QuestionCollecteDTO, actuelles: number[], id: number): number[] {
  if (!q.choix_multiples) return [id];
  return actuelles.includes(id) ? actuelles.filter(x => x !== id) : [...actuelles, id];
}

function ChoixListe({ question, reponse, onChange, colors }: ChampProps) {
  const choisies = reponse?.options ?? [];
  const multiple = question.choix_multiples;
  return (
    <View style={{ gap: 10 }}>
      {question.options.map((o, i) => {
        const sel = choisies.includes(o.id);
        return (
          <Reanimated.View key={o.id} entering={FadeInRight.delay(60 * i).duration(260)}>
            <PressableScale scaleTo={0.97} onPress={() => onChange({ options: basculer(question, choisies, o.id) })}>
              <View style={[
                styles.option,
                { backgroundColor: sel ? hexToRgba(Brand.accent, 0.12) : colors.surface, borderColor: sel ? Brand.accent : colors.border },
              ]}>
                <Visuel type={o.icone_type} icone={o.icone} image={o.image} taille={36} couleur={Brand.accentLight} />
                <Text style={[bodyFont(15, '700'), { color: colors.text, flex: 1 }]}>{o.libelle}</Text>
                <View style={[
                  styles.coche, multiple ? { borderRadius: 7 } : { borderRadius: 12 },
                  { borderColor: sel ? Brand.accent : colors.border, backgroundColor: sel ? Brand.accent : 'transparent' },
                ]}>
                  {sel && <Check size={14} color="#fff" strokeWidth={3.2} />}
                </View>
              </View>
            </PressableScale>
          </Reanimated.View>
        );
      })}
    </View>
  );
}

function ListeDeroulante({ question, reponse, onChange, colors }: ChampProps) {
  const [ouvert, setOuvert] = useState(false);
  const choisie = question.options.find(o => o.id === reponse?.options?.[0]);
  const rotation = useRef(new Animated.Value(0)).current;
  useEffect(() => {
    Animated.timing(rotation, { toValue: ouvert ? 1 : 0, duration: 200, useNativeDriver: true }).start();
  }, [ouvert, rotation]);
  return (
    <View>
      <PressableScale scaleTo={0.98} onPress={() => setOuvert(o => !o)}>
        <View style={[styles.option, { backgroundColor: colors.surface, borderColor: ouvert ? Brand.accent : colors.border }]}>
          {choisie && <Visuel type={choisie.icone_type} icone={choisie.icone} image={choisie.image} taille={30} couleur={Brand.accentLight} />}
          <Text style={[bodyFont(15, '700'), { color: choisie ? colors.text : colors.faint, flex: 1 }]}>
            {choisie?.libelle ?? 'Choisir une réponse…'}
          </Text>
          <Animated.View style={{ transform: [{ rotate: rotation.interpolate({ inputRange: [0, 1], outputRange: ['0deg', '180deg'] }) }] }}>
            <ChevronDown size={20} color={colors.muted} />
          </Animated.View>
        </View>
      </PressableScale>
      {ouvert && (
        <Reanimated.View entering={FadeIn.duration(180)} style={[styles.listeOuverte, { backgroundColor: colors.surface, borderColor: colors.border }]}>
          {question.options.map((o, i) => {
            const sel = o.id === choisie?.id;
            return (
              <Pressable
                key={o.id}
                onPress={() => { onChange({ options: [o.id] }); setOuvert(false); }}
                style={[styles.ligneListe, i > 0 && { borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: colors.border }]}
              >
                <Visuel type={o.icone_type} icone={o.icone} image={o.image} taille={28} couleur={Brand.accentLight} />
                <Text style={[bodyFont(14.5, sel ? '800' : '600'), { color: sel ? Brand.accentLight : colors.text, flex: 1 }]}>{o.libelle}</Text>
                {sel && <Check size={17} color={Brand.accentLight} strokeWidth={3} />}
              </Pressable>
            );
          })}
        </Reanimated.View>
      )}
    </View>
  );
}

function GrilleImages({ question, reponse, onChange, colors }: ChampProps) {
  const choisies = reponse?.options ?? [];
  return (
    <View style={styles.grille}>
      {question.options.map((o: OptionCollecteDTO, i) => {
        const sel = choisies.includes(o.id);
        return (
          <Reanimated.View key={o.id} entering={ZoomIn.delay(60 * i).duration(260)} style={styles.carteGrilleConteneur}>
            <PressableScale scaleTo={0.95} onPress={() => onChange({ options: basculer(question, choisies, o.id) })}>
              <View style={[styles.carteGrille, { borderColor: sel ? Brand.accent : colors.border, backgroundColor: colors.surface }]}>
                {o.image
                  ? <Image source={{ uri: o.image }} style={styles.imageGrille} contentFit="cover" transition={200} />
                  : <View style={[styles.imageGrille, { backgroundColor: colors.surface2 }]} />}
                <Text numberOfLines={2} style={[bodyFont(13.5, '700'), { color: colors.text, padding: 10 }]}>{o.libelle}</Text>
                {sel && (
                  <Reanimated.View entering={ZoomIn.duration(180)} style={styles.badgeGrille}>
                    <Check size={14} color="#fff" strokeWidth={3.2} />
                  </Reanimated.View>
                )}
              </View>
            </PressableScale>
          </Reanimated.View>
        );
      })}
    </View>
  );
}

function Etoiles({ reponse, onChange, colors }: ChampProps) {
  const note = reponse?.nombre ?? 0;
  return (
    <View style={{ alignItems: 'center' }}>
      <View style={{ flexDirection: 'row', gap: 10 }}>
        {[1, 2, 3, 4, 5].map(n => (
          <PressableScale key={n} scaleTo={0.8} onPress={() => onChange({ nombre: n })}>
            <Star size={42} color={n <= note ? Brand.yellow : colors.border} fill={n <= note ? Brand.yellow : 'transparent'} strokeWidth={1.8} />
          </PressableScale>
        ))}
      </View>
      <Text style={[bodyFont(14, '700'), { color: note ? Brand.accentLight : colors.faint, marginTop: 12, minHeight: 20 }]}>
        {note ? LIBELLES_NOTE[note] : 'Touchez une étoile'}
      </Text>
    </View>
  );
}

function Echelle({ reponse, onChange, colors }: ChampProps) {
  const valeur = reponse?.nombre;
  return (
    <View>
      <View style={styles.echelle}>
        {Array.from({ length: 11 }, (_, n) => {
          const sel = valeur === n;
          // Teinte progressive : du rouge doux (0) au vert (10)
          const teinte = n <= 6 ? Brand.danger : n <= 8 ? Brand.yellow : Brand.green;
          return (
            <PressableScale key={n} scaleTo={0.85} onPress={() => onChange({ nombre: n })} style={{ flex: 1 }}>
              <View style={[styles.caseEchelle, {
                backgroundColor: sel ? teinte : colors.surface,
                borderColor: sel ? teinte : colors.border,
              }]}>
                <Text style={[bodyFont(13, '800'), { color: sel ? '#fff' : colors.text }]}>{n}</Text>
              </View>
            </PressableScale>
          );
        })}
      </View>
      <View style={{ flexDirection: 'row', justifyContent: 'space-between', marginTop: 8 }}>
        <Text style={[bodyFont(11.5, '600'), { color: colors.faint }]}>Pas du tout</Text>
        <Text style={[bodyFont(11.5, '600'), { color: colors.faint }]}>Tout à fait</Text>
      </View>
    </View>
  );
}

function OuiNon({ reponse, onChange, colors }: ChampProps) {
  const v = reponse?.texte;
  const bouton = (valeur: 'oui' | 'non', libelle: string, Icone: typeof ThumbsUp, teinte: string) => {
    const sel = v === valeur;
    return (
      <PressableScale scaleTo={0.95} onPress={() => onChange({ texte: valeur })} style={{ flex: 1 }}>
        <View style={[styles.ouiNon, { borderColor: sel ? teinte : colors.border, backgroundColor: sel ? hexToRgba(teinte, 0.16) : colors.surface }]}>
          <Icone size={30} color={sel ? teinte : colors.muted} strokeWidth={2} />
          <Text style={[displayFont(17, '800'), { color: sel ? teinte : colors.text, marginTop: 8 }]}>{libelle}</Text>
        </View>
      </PressableScale>
    );
  };
  return (
    <View style={{ flexDirection: 'row', gap: 12 }}>
      {bouton('oui', 'Oui', ThumbsUp, Brand.green)}
      {bouton('non', 'Non', ThumbsDown, Brand.danger)}
    </View>
  );
}

function ChampTexte({ question, reponse, onChange, colors }: ChampProps) {
  const [focus, setFocus] = useState(false);
  const long = question.type === 'texte_long';
  const nombre = question.type === 'nombre';
  const [brut, setBrut] = useState(nombre ? (reponse?.nombre?.toString() ?? '') : (reponse?.texte ?? ''));
  return (
    <TextInput
      value={brut}
      onChangeText={t => {
        setBrut(t);
        if (nombre) {
          const n = parseFloat(t.replace(',', '.'));
          onChange({ nombre: t.trim() === '' || Number.isNaN(n) ? undefined : n });
        } else {
          onChange({ texte: t });
        }
      }}
      onFocus={() => setFocus(true)}
      onBlur={() => setFocus(false)}
      placeholder={nombre ? '0' : 'Votre réponse…'}
      placeholderTextColor={colors.faint}
      keyboardType={nombre ? 'decimal-pad' : 'default'}
      multiline={long}
      maxLength={long ? 3000 : nombre ? 15 : 300}
      style={[
        bodyFont(15.5, '600'), styles.saisie,
        { color: colors.text, backgroundColor: colors.surface, borderColor: focus ? Brand.accent : colors.border },
        long && { minHeight: 120, textAlignVertical: 'top' },
      ]}
    />
  );
}

function ChampDate({ reponse, onChange, colors }: ChampProps) {
  const [ouvert, setOuvert] = useState(false);
  const valeur = useMemo(() => (reponse?.date ? new Date(`${reponse.date}T12:00:00`) : new Date()), [reponse?.date]);

  if (Platform.OS === 'web') {
    return (
      <TextInput
        value={reponse?.date ?? ''}
        onChangeText={t => onChange({ date: /^\d{4}-\d{2}-\d{2}$/.test(t) ? t : undefined })}
        placeholder="AAAA-MM-JJ"
        placeholderTextColor={colors.faint}
        style={[bodyFont(15.5, '600'), styles.saisie, { color: colors.text, backgroundColor: colors.surface, borderColor: colors.border }]}
      />
    );
  }
  const onPicker = (e: DateTimePickerEvent, d?: Date) => {
    if (Platform.OS === 'android') setOuvert(false);
    if (e.type === 'set' && d) onChange({ date: isoDate(d) });
  };
  return (
    <View>
      <PressableScale scaleTo={0.98} onPress={() => setOuvert(o => !o)}>
        <View style={[styles.option, { backgroundColor: colors.surface, borderColor: ouvert ? Brand.accent : colors.border }]}>
          <CalendarDays size={22} color={Brand.accentLight} />
          <Text style={[bodyFont(15, '700'), { color: reponse?.date ? colors.text : colors.faint, flex: 1 }]}>
            {reponse?.date
              ? valeur.toLocaleDateString('fr-FR', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })
              : 'Choisir une date'}
          </Text>
        </View>
      </PressableScale>
      {ouvert && (
        <DateTimePicker value={valeur} mode="date" display={Platform.OS === 'ios' ? 'inline' : 'default'} onChange={onPicker} locale="fr-FR" />
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  voile: { backgroundColor: 'rgba(0,0,0,0.55)' },
  bas: { flex: 1, justifyContent: 'flex-end' },
  feuille: {
    borderTopLeftRadius: 30, borderTopRightRadius: 30, borderWidth: 1, borderBottomWidth: 0,
    paddingHorizontal: 20, paddingTop: 10,
    shadowColor: '#000', shadowOpacity: 0.35, shadowRadius: 30, shadowOffset: { width: 0, height: -8 }, elevation: 24,
  },
  poignee: { width: 42, height: 5, borderRadius: 3, alignSelf: 'center', marginBottom: 12 },
  entete: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  boutonRond: { width: 36, height: 36, borderRadius: 18, alignItems: 'center', justifyContent: 'center' },
  barre: { height: 5, borderRadius: 3, overflow: 'hidden', marginTop: 12, marginBottom: 18 },
  imageEntete: { width: '100%', height: 170, borderRadius: Radius.lg, marginBottom: 12, marginTop: 8 },
  imageQuestion: { width: '100%', height: 150, borderRadius: Radius.lg, marginBottom: 14 },
  visuelIcone: { alignItems: 'center', justifyContent: 'center' },
  option: {
    flexDirection: 'row', alignItems: 'center', gap: 12, minHeight: 56,
    paddingHorizontal: 14, paddingVertical: 10, borderRadius: Radius.md + 2, borderWidth: 1.5,
  },
  coche: { width: 24, height: 24, borderWidth: 2, alignItems: 'center', justifyContent: 'center' },
  listeOuverte: { marginTop: 8, borderRadius: Radius.md, borderWidth: 1, overflow: 'hidden' },
  ligneListe: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingHorizontal: 14, paddingVertical: 13 },
  grille: { flexDirection: 'row', flexWrap: 'wrap', marginHorizontal: -5 },
  carteGrilleConteneur: { width: '50%', padding: 5 },
  carteGrille: { borderRadius: Radius.lg, borderWidth: 2, overflow: 'hidden' },
  imageGrille: { width: '100%', aspectRatio: 1.25 },
  badgeGrille: {
    position: 'absolute', top: 8, right: 8, width: 26, height: 26, borderRadius: 13,
    backgroundColor: Brand.accent, alignItems: 'center', justifyContent: 'center', borderWidth: 2, borderColor: '#fff',
  },
  echelle: { flexDirection: 'row', gap: 4 },
  caseEchelle: { height: 44, borderRadius: 10, borderWidth: 1, alignItems: 'center', justifyContent: 'center' },
  ouiNon: { alignItems: 'center', paddingVertical: 22, borderRadius: Radius.lg, borderWidth: 2 },
  saisie: { borderWidth: 1.5, borderRadius: Radius.md + 2, paddingHorizontal: 16, paddingVertical: 14 },
  erreur: { color: Brand.danger, textAlign: 'center', marginTop: 10 },
  pied: { flexDirection: 'row', gap: 10, marginTop: 16, alignItems: 'center' },
  boutonRetour: { width: 52, height: 52, borderRadius: 26, borderWidth: 1.5, alignItems: 'center', justifyContent: 'center' },
  boutonPrincipal: { height: 52, borderRadius: Radius.pill, alignItems: 'center', justifyContent: 'center' },
  merci: { alignItems: 'center', paddingVertical: 28 },
  merciRond: { width: 92, height: 92, borderRadius: 46, overflow: 'hidden', alignItems: 'center', justifyContent: 'center' },
});
