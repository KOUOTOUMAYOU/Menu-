// ═══════════════════════════════════════════════════════════
//  Inscription — une question par écran
//  1. Prénom + nom   2. Email   3. Téléphone   4. Pays   5. Ville
//  6. Mot de passe   7. Allergies   8. Photo (facultative)
//  Chaque étape a son icône, sa couleur et son champ dédié ; on
//  passe de l'une à l'autre par un glissement directionnel.
// ═══════════════════════════════════════════════════════════

import React, { forwardRef, useEffect, useRef, useState } from 'react';
import {
  View, Text, StyleSheet, ScrollView, TextInput, Animated, Easing, Image,
  ActivityIndicator, KeyboardAvoidingView, Platform, Keyboard, BackHandler,
  type TextInputProps,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { useRouter } from 'expo-router';
import { LinearGradient } from 'expo-linear-gradient';
import * as ImagePicker from 'expo-image-picker';
import {
  ChevronLeft, User, Mail, Phone, Lock, TriangleAlert, ArrowRight, Check, Camera,
  Globe, MapPin, ShieldCheck, Eye, EyeOff, Smile, CircleCheck, Circle, X,
  type LucideIcon,
} from 'lucide-react-native';
import { Brand, Radius, glow, type Palette } from '../constants/theme';
import { useApp } from '../context/AppContext';
import { ScreenBg } from '../components/ScreenBg';
import { PressableScale, CascadeReveal, displayFont, bodyFont } from '../components/ui';
import { CountryField, CityField } from '../components/GeoFields';
import { NgAfricaCredit } from '../components/NgAfricaCredit';
import { ErrorNotice } from '../components/ErrorNotice';
import { describeError, type ErrorInfo } from '../services/errors';
import { countryName, deviceCountry, flagEmoji } from '../lib/geo';

const ALLERGY_CHOICES = ['Arachides', 'Gluten', 'Lactose', 'Fruits de mer', 'Œufs', 'Soja'];
const DOMAINES = ['gmail.com', 'yahoo.fr', 'outlook.com', 'hotmail.com', 'icloud.com'];
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const PHONE_RE = /^[0-9+\s-]{8,15}$/;

type StepKey = 'name' | 'email' | 'phone' | 'country' | 'city' | 'password' | 'allergies' | 'photo';

const STEPS: { key: StepKey; Icon: LucideIcon; grad: readonly [string, string]; title: string; subtitle: string }[] = [
  { key: 'name', Icon: Smile, grad: [Brand.accentTop, Brand.accentBot],
    title: 'Comment vous appelez-vous ?', subtitle: 'C\'est ainsi que les restaurants et livreurs vous salueront.' },
  { key: 'email', Icon: Mail, grad: [Brand.yellow, Brand.accent],
    title: 'Votre adresse e-mail', subtitle: 'Pour vous connecter et recevoir vos reçus de commande.' },
  { key: 'phone', Icon: Phone, grad: ['#2bb673', Brand.green],
    title: 'Votre numéro de téléphone', subtitle: 'Le livreur vous appelle s\'il ne trouve pas l\'adresse.' },
  { key: 'country', Icon: Globe, grad: [Brand.green, Brand.greenDark],
    title: 'Dans quel pays êtes-vous ?', subtitle: 'Nous l\'avons deviné d\'après votre téléphone : vérifiez-le.' },
  { key: 'city', Icon: MapPin, grad: [Brand.accent, '#c2410c'],
    title: 'Et dans quelle ville ?', subtitle: 'Pour vous montrer les restaurants qui livrent près de chez vous.' },
  { key: 'password', Icon: ShieldCheck, grad: [Brand.greenDark, '#0a3a24'],
    title: 'Sécurisez votre compte', subtitle: 'Choisissez un mot de passe que vous seul connaissez.' },
  { key: 'allergies', Icon: TriangleAlert, grad: [Brand.yellow, '#e09400'],
    title: 'Des allergies alimentaires ?', subtitle: 'Les restaurants en tiendront compte dans chacune de vos commandes.' },
  { key: 'photo', Icon: Camera, grad: [Brand.accentTop, Brand.accentBot],
    title: 'Une touche finale', subtitle: 'Ajoutez une photo de profil, ou passez cette étape.' },
];
const LAST = STEPS.length - 1;

/** Robustesse du mot de passe (seuls les 6 caractères sont exigés). */
function forceMotDePasse(p: string): { niveau: number; label: string; color: string } {
  if (!p) return { niveau: 0, label: '', color: Brand.danger };
  if (p.length < 6) return { niveau: 1, label: 'Trop court', color: Brand.danger };
  let s = 0;
  if (p.length >= 10) s++;
  if (/[a-z]/.test(p) && /[A-Z]/.test(p)) s++;
  if (/\d/.test(p)) s++;
  if (/[^A-Za-z0-9]/.test(p)) s++;
  if (s <= 1) return { niveau: 2, label: 'Correct', color: Brand.yellow };
  if (s === 2) return { niveau: 3, label: 'Bon', color: '#5cc98b' };
  return { niveau: 4, label: 'Excellent', color: Brand.green };
}

// ─── Champ texte (bordure orange au focus) ─────────────────
type FieldProps = { Icon: LucideIcon; colors: Palette; invalid?: boolean; right?: React.ReactNode } & TextInputProps;
const Field = forwardRef<TextInput, FieldProps>(function Field({ Icon, colors, invalid, right, ...inputProps }, ref) {
  const [focused, setFocused] = useState(false);
  const accent = invalid ? Brand.danger : focused ? Brand.accent : null;
  return (
    <View style={[
      styles.field,
      { backgroundColor: colors.surface, borderColor: accent ?? colors.border },
      accent && styles.fieldActive,
    ]}>
      <Icon size={19} color={accent ?? Brand.accentLight} strokeWidth={2.2} />
      <TextInput
        ref={ref}
        placeholderTextColor={colors.faint}
        style={[styles.fieldInput, { color: colors.text }]}
        {...inputProps}
        onFocus={e => { setFocused(true); inputProps.onFocus?.(e); }}
        onBlur={e => { setFocused(false); inputProps.onBlur?.(e); }}
      />
      {right}
    </View>
  );
});

// ─── Entrée d'un bloc : fondu + glissement depuis le côté d'arrivée ──
function Entrance({ dir, order, children }: { dir: number; order: number; children: React.ReactNode }) {
  const v = useRef(new Animated.Value(0)).current;
  useEffect(() => {
    Animated.timing(v, {
      toValue: 1, duration: 420, delay: 40 + order * 70, easing: Easing.out(Easing.cubic), useNativeDriver: true,
    }).start();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return (
    <Animated.View style={{
      opacity: v,
      transform: [{ translateX: v.interpolate({ inputRange: [0, 1], outputRange: [dir * 42, 0] }) }],
    }}>
      {children}
    </Animated.View>
  );
}

// ─── Icône d'étape : apparition en rebond + onde qui pulse ──
function StepHero({ Icon, grad, dir }: { Icon: LucideIcon; grad: readonly [string, string]; dir: number }) {
  const pop = useRef(new Animated.Value(0)).current;
  const pulse = useRef(new Animated.Value(0)).current;
  useEffect(() => {
    Animated.spring(pop, { toValue: 1, speed: 11, bounciness: 11, useNativeDriver: true }).start();
    const loop = Animated.loop(Animated.timing(pulse, {
      toValue: 1, duration: 1900, easing: Easing.out(Easing.quad), useNativeDriver: true,
    }));
    loop.start();
    return () => loop.stop();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return (
    <View style={styles.heroWrap}>
      <Animated.View style={[styles.heroPulse, {
        borderColor: grad[1],
        opacity: pulse.interpolate({ inputRange: [0, 1], outputRange: [0.55, 0] }),
        transform: [{ scale: pulse.interpolate({ inputRange: [0, 1], outputRange: [1, 1.6] }) }],
      }]} />
      <Animated.View style={{
        transform: [
          { scale: pop },
          { rotate: pop.interpolate({ inputRange: [0, 1], outputRange: [`${dir * -20}deg`, '0deg'] }) },
        ],
      }}>
        <LinearGradient colors={grad} start={{ x: 0, y: 0 }} end={{ x: 1, y: 1 }} style={[styles.hero, glow(grad[1], 22)]}>
          <Icon size={30} color="#fff" strokeWidth={2.2} />
        </LinearGradient>
      </Animated.View>
    </View>
  );
}

// ─── Barre de progression segmentée ────────────────────────
function Progress({ index, colors }: { index: number; colors: Palette }) {
  const v = useRef(new Animated.Value(index + 1)).current;
  useEffect(() => {
    Animated.spring(v, { toValue: index + 1, speed: 12, bounciness: 4, useNativeDriver: true }).start();
  }, [index, v]);
  return (
    <View style={styles.segments}>
      {STEPS.map((s, i) => (
        <View key={s.key} style={[styles.segment, { backgroundColor: colors.surface2 }]}>
          <Animated.View style={[styles.segmentFill, {
            transform: [{ scaleX: v.interpolate({ inputRange: [i, i + 1], outputRange: [0, 1], extrapolate: 'clamp' }) }],
          }]} />
        </View>
      ))}
    </View>
  );
}

// ─── Jauge de robustesse du mot de passe ───────────────────
function StrengthMeter({ password, colors }: { password: string; colors: Palette }) {
  const { niveau, label, color } = forceMotDePasse(password);
  const v = useRef(new Animated.Value(0)).current;
  useEffect(() => {
    Animated.spring(v, { toValue: niveau, speed: 14, bounciness: 6, useNativeDriver: true }).start();
  }, [niveau, v]);
  const criteres = [
    { ok: password.length >= 6, label: '6 caractères minimum' },
    { ok: /[a-z]/.test(password) && /[A-Z]/.test(password), label: 'Majuscules et minuscules' },
    { ok: /\d/.test(password), label: 'Au moins un chiffre' },
    { ok: /[^A-Za-z0-9]/.test(password), label: 'Un symbole (!, @, #…)' },
  ];
  return (
    <View style={{ marginTop: 14 }}>
      <View style={styles.meterRow}>
        {[0, 1, 2, 3].map(i => (
          <View key={i} style={[styles.meterBar, { backgroundColor: colors.surface2 }]}>
            <Animated.View style={[styles.meterFill, {
              backgroundColor: color,
              transform: [{ scaleX: v.interpolate({ inputRange: [i, i + 1], outputRange: [0, 1], extrapolate: 'clamp' }) }],
            }]} />
          </View>
        ))}
        <Text style={[bodyFont(12, '800'), styles.meterLabel, { color: label ? color : colors.faint }]}>
          {label || 'Robustesse'}
        </Text>
      </View>
      <View style={{ marginTop: 12, gap: 7 }}>
        {criteres.map((c, i) => {
          const CIcon = c.ok ? CircleCheck : Circle;
          return (
            <View key={c.label} style={styles.critere}>
              <CIcon size={15} color={c.ok ? Brand.green : colors.faint} strokeWidth={2.3} />
              <Text style={[bodyFont(12.5, c.ok ? '700' : '500'), { color: c.ok ? colors.text : colors.muted }]}>
                {c.label}{i === 0 ? ' (obligatoire)' : ''}
              </Text>
            </View>
          );
        })}
      </View>
    </View>
  );
}

export default function RegisterScreen() {
  const { colors, register, updateUser } = useApp();
  const router = useRouter();

  const [step, setStep] = useState(0);
  // Sens du dernier déplacement : +1 en avançant, -1 en revenant
  const [dir, setDir] = useState(1);
  const [firstName, setFirstName] = useState('');
  const [lastName, setLastName] = useState('');
  const [email, setEmail] = useState('');
  const [phone, setPhone] = useState('');
  // Pré-rempli avec le pays des réglages de l'appareil (modifiable)
  const [countryCode, setCountryCode] = useState<string | null>(() => deviceCountry());
  const [city, setCity] = useState<string | null>(null);
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [allergies, setAllergies] = useState<string[]>([]);
  const [otherAllergy, setOtherAllergy] = useState('');
  const [avatarUri, setAvatarUri] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // Erreur serveur (carte) / erreur de saisie de l'étape (sous le champ)
  const [error, setError] = useState<ErrorInfo | null>(null);
  const [fieldErr, setFieldErr] = useState<string | null>(null);
  const [succes, setSucces] = useState(false);

  const leave = useRef(new Animated.Value(0)).current;
  const shake = useRef(new Animated.Value(0)).current;
  const checkPop = useRef(new Animated.Value(0)).current;
  const succesFade = useRef(new Animated.Value(0)).current;
  const flagPop = useRef(new Animated.Value(1)).current;
  const transition = useRef(false);
  const stepRef = useRef(step);
  stepRef.current = step;

  const firstRef = useRef<TextInput>(null);
  const lastRef = useRef<TextInput>(null);
  const emailRef = useRef<TextInput>(null);
  const phoneRef = useRef<TextInput>(null);
  const passwordRef = useRef<TextInput>(null);

  const current = STEPS[step];

  // Focus automatique du champ de l'étape une fois l'entrée bien engagée ;
  // les étapes sans saisie au clavier le rangent.
  useEffect(() => {
    const ref = { name: firstRef, email: emailRef, phone: phoneRef, password: passwordRef }[current.key as string];
    if (!ref) { Keyboard.dismiss(); return; }
    const t = setTimeout(() => ref.current?.focus(), 320);
    return () => clearTimeout(t);
  }, [current.key]);

  const triggerShake = () => {
    shake.setValue(0);
    Animated.sequence([1, -1, 1, -1, 0].map(toValue =>
      Animated.timing(shake, { toValue, duration: 55, useNativeDriver: true }),
    )).start();
  };

  const goTo = (target: number) => {
    if (transition.current || target === stepRef.current || target < 0 || target > LAST) return;
    transition.current = true;
    setDir(target > stepRef.current ? 1 : -1);
    setError(null);
    setFieldErr(null);
    // Sortie de l'étape courante vers le côté opposé, puis entrée de la suivante
    Animated.timing(leave, { toValue: 1, duration: 170, easing: Easing.in(Easing.cubic), useNativeDriver: true }).start(() => {
      setStep(target);
      leave.setValue(0);
      transition.current = false;
    });
  };

  // Bouton retour Android : étape précédente plutôt que quitter l'inscription
  useEffect(() => {
    const sub = BackHandler.addEventListener('hardwareBackPress', () => {
      if (stepRef.current > 0) { goTo(stepRef.current - 1); return true; }
      return false;
    });
    return () => sub.remove();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /** Message d'erreur de l'étape, ou null si on peut avancer. */
  const erreurEtape = (key: StepKey): string | null => {
    switch (key) {
      case 'name':
        if (!firstName.trim()) return 'Veuillez saisir votre prénom.';
        if (!lastName.trim()) return 'Veuillez saisir votre nom.';
        return null;
      case 'email': return EMAIL_RE.test(email.trim()) ? null : 'Adresse e-mail invalide (ex : awa@gmail.com).';
      case 'phone': return PHONE_RE.test(phone.trim()) ? null : 'Numéro invalide (ex : 699 00 00 00).';
      case 'country': return countryCode ? null : 'Veuillez choisir votre pays.';
      case 'city': return city ? null : 'Veuillez choisir votre ville.';
      case 'password': return password.length >= 6 ? null : 'Le mot de passe doit faire au moins 6 caractères.';
      default: return null;
    }
  };
  const valide = erreurEtape(current.key) == null;

  const avancer = () => {
    if (busy || transition.current) return;
    const err = erreurEtape(current.key);
    if (err) { setFieldErr(err); triggerShake(); return; }
    if (step === LAST) submit();
    else goTo(step + 1);
  };

  const chooseCountry = (code: string) => {
    if (code !== countryCode) setCity(null); // la ville dépend du pays
    setCountryCode(code);
    setFieldErr(null);
    flagPop.setValue(0.4);
    Animated.spring(flagPop, { toValue: 1, speed: 14, bounciness: 14, useNativeDriver: true }).start();
    // Choisir, c'est répondre : on enchaîne sur la ville
    setTimeout(() => goTo(stepRef.current + 1), 450);
  };

  const chooseCity = (c: string) => {
    setCity(c);
    setFieldErr(null);
    setTimeout(() => goTo(stepRef.current + 1), 350);
  };

  const toggleAllergy = (a: string) =>
    setAllergies(list => (list.includes(a) ? list.filter(x => x !== a) : [...list, a]));

  const pickAvatar = async () => {
    const { status } = await ImagePicker.requestMediaLibraryPermissionsAsync();
    if (status !== 'granted') return;
    const res = await ImagePicker.launchImageLibraryAsync({
      mediaTypes: ['images'], allowsEditing: true, aspect: [1, 1], quality: 0.7,
    });
    if (!res.canceled && res.assets[0]) setAvatarUri(res.assets[0].uri);
  };

  const submit = async () => {
    setBusy(true);
    setError(null);
    const allAllergies = [...allergies, ...(otherAllergy.trim() ? [otherAllergy.trim()] : [])].join(', ');
    try {
      await register({
        email: email.trim(),
        password,
        first_name: firstName.trim(),
        last_name: lastName.trim(),
        telephone: phone.trim(),
        allergies: allAllergies,
        pays: countryCode ? countryName(countryCode) : '',
        pays_code: countryCode ?? '',
        ville: city ?? '',
      });
      // Photo de profil (facultative) — envoyée une fois le compte créé & authentifié
      if (avatarUri) {
        try { await updateUser({ avatarUri }); } catch { /* non bloquant */ }
      }
      setBusy(false);
      // Confirmation visuelle avant la redirection, plutôt qu'un retour
      // instantané et silencieux vers l'accueil.
      setSucces(true);
      Animated.parallel([
        Animated.timing(succesFade, { toValue: 1, duration: 220, useNativeDriver: true }),
        Animated.sequence([
          Animated.spring(checkPop, { toValue: 1.15, useNativeDriver: true, speed: 40, bounciness: 12 }),
          Animated.spring(checkPop, { toValue: 1, useNativeDriver: true, speed: 30, bounciness: 6 }),
        ]),
      ]).start();
      // On retire aussi l'écran de connexion resté dessous : il ne doit pas
      // rester monté sous les onglets une fois connecté.
      setTimeout(() => {
        if (router.canDismiss()) router.dismissAll();
        router.replace('/(client)');
      }, 1100);
    } catch (e) {
      setBusy(false);
      const info = describeError(e, 'L\'inscription a échoué. Réessayez.');
      // Adresse déjà utilisée : on ramène directement sur l'étape e-mail
      if (/existe déjà/i.test(info.message)) {
        goTo(STEPS.findIndex(s => s.key === 'email'));
        setTimeout(() => setFieldErr(info.message), 200);
      } else {
        setError(info);
      }
    }
  };

  // ─── Rendu ───────────────────────────────────────────────
  const shakeX = shake.interpolate({ inputRange: [-1, 1], outputRange: [-8, 8] });
  const leaveStyle = {
    opacity: leave.interpolate({ inputRange: [0, 1], outputRange: [1, 0] }),
    transform: [{ translateX: leave.interpolate({ inputRange: [0, 1], outputRange: [0, -dir * 42] }) }],
  };
  const clearErr = () => { if (fieldErr) setFieldErr(null); };

  const [emailLocal, emailDomaine] = email.split('@');
  const suggestions = emailLocal && !/\s/.test(email) && !EMAIL_RE.test(email.trim()) && email.split('@').length <= 2
    ? DOMAINES.filter(d => emailDomaine === undefined || (d.startsWith(emailDomaine.toLowerCase()) && d !== emailDomaine)).slice(0, 4)
    : [];

  const renderChamp = () => {
    switch (current.key) {
      case 'name':
        return (
          <>
            <View style={{ gap: 12 }}>
              <Field
                ref={firstRef} Icon={User} colors={colors} value={firstName} placeholder="Prénom"
                autoCapitalize="words" autoComplete="given-name" textContentType="givenName"
                returnKeyType="next" onSubmitEditing={() => lastRef.current?.focus()} submitBehavior="submit"
                invalid={!!fieldErr && !firstName.trim()}
                onChangeText={t => { setFirstName(t); clearErr(); }}
              />
              <Field
                ref={lastRef} Icon={User} colors={colors} value={lastName} placeholder="Nom"
                autoCapitalize="words" autoComplete="family-name" textContentType="familyName"
                returnKeyType="next" onSubmitEditing={avancer} submitBehavior="submit"
                invalid={!!fieldErr && !!firstName.trim() && !lastName.trim()}
                onChangeText={t => { setLastName(t); clearErr(); }}
              />
            </View>
            {firstName.trim().length > 1 && (
              <Text style={[bodyFont(13.5, '700'), { color: Brand.accentLight, marginTop: 14 }]}>
                Enchanté, {firstName.trim().split(' ')[0]} ! 👋
              </Text>
            )}
          </>
        );
      case 'email':
        return (
          <>
            <Field
              ref={emailRef} Icon={Mail} colors={colors} value={email} placeholder="votre@email.com"
              autoCapitalize="none" autoCorrect={false} keyboardType="email-address"
              autoComplete="email" textContentType="emailAddress"
              returnKeyType="next" onSubmitEditing={avancer} submitBehavior="submit"
              invalid={!!fieldErr}
              right={EMAIL_RE.test(email.trim()) ? <CircleCheck size={19} color={Brand.green} strokeWidth={2.4} /> : null}
              onChangeText={t => { setEmail(t.replace(/\s/g, '')); clearErr(); }}
            />
            {suggestions.length > 0 && (
              <View style={styles.suggestions}>
                {suggestions.map(d => (
                  <PressableScale key={d} scaleTo={0.92} onPress={() => { setEmail(`${emailLocal}@${d}`); clearErr(); }}>
                    <View style={[styles.suggestion, { backgroundColor: colors.surface, borderColor: colors.border }]}>
                      <Text style={[bodyFont(12.5, '700'), { color: colors.muted }]}>@{d}</Text>
                    </View>
                  </PressableScale>
                ))}
              </View>
            )}
          </>
        );
      case 'phone':
        return (
          <Field
            ref={phoneRef} Icon={Phone} colors={colors} value={phone} placeholder="699 00 00 00"
            keyboardType="phone-pad" autoComplete="tel" textContentType="telephoneNumber"
            returnKeyType="done" onSubmitEditing={avancer}
            invalid={!!fieldErr}
            right={PHONE_RE.test(phone.trim()) ? <CircleCheck size={19} color={Brand.green} strokeWidth={2.4} /> : null}
            onChangeText={t => { setPhone(t); clearErr(); }}
          />
        );
      case 'country':
        return (
          <>
            {countryCode && (
              <View style={[styles.flagCard, { backgroundColor: colors.surface, borderColor: colors.border }]}>
                <Animated.Text style={[styles.flagBig, { transform: [{ scale: flagPop }] }]}>
                  {flagEmoji(countryCode)}
                </Animated.Text>
                <Text style={[displayFont(18, '800'), { color: colors.text, marginTop: 6 }]}>
                  {countryName(countryCode)}
                </Text>
              </View>
            )}
            <CountryField code={countryCode} onChange={chooseCountry} colors={colors} invalid={!!fieldErr} />
          </>
        );
      case 'city':
        return countryCode ? (
          <>
            <Text style={[bodyFont(13, '700'), { color: colors.muted, marginBottom: 10 }]}>
              {flagEmoji(countryCode)}  {countryName(countryCode)}
            </Text>
            <CityField
              key={countryCode} countryCode={countryCode} city={city} colors={colors}
              invalid={!!fieldErr} onChange={chooseCity}
            />
          </>
        ) : null;
      case 'password':
        return (
          <>
            <Field
              ref={passwordRef} Icon={Lock} colors={colors} value={password} placeholder="Mot de passe"
              secureTextEntry={!showPassword} autoCapitalize="none" autoCorrect={false}
              autoComplete="new-password" textContentType="newPassword"
              returnKeyType="next" onSubmitEditing={avancer} submitBehavior="submit"
              invalid={!!fieldErr}
              right={(
                <PressableScale onPress={() => setShowPassword(v => !v)} scaleTo={0.85}>
                  <View style={styles.eye}>
                    {showPassword
                      ? <EyeOff size={19} color={colors.muted} strokeWidth={2.2} />
                      : <Eye size={19} color={colors.muted} strokeWidth={2.2} />}
                  </View>
                </PressableScale>
              )}
              onChangeText={t => { setPassword(t); clearErr(); }}
            />
            <StrengthMeter password={password} colors={colors} />
          </>
        );
      case 'allergies':
        return (
          <View style={[styles.allergyBox, { backgroundColor: Brand.yellow + '0d', borderColor: Brand.yellow + '30' }]}>
            <View style={styles.allergyChips}>
              {ALLERGY_CHOICES.map((a, i) => {
                const on = allergies.includes(a);
                return (
                  <CascadeReveal key={a} index={i + 3}>
                    <PressableScale onPress={() => toggleAllergy(a)} scaleTo={0.9}>
                      <View style={[
                        styles.chip,
                        on
                          ? { backgroundColor: Brand.yellow, borderColor: Brand.yellow }
                          : { backgroundColor: colors.surface, borderColor: colors.border },
                      ]}>
                        {on && <Check size={14} color="#1c1710" strokeWidth={3} />}
                        <Text style={[bodyFont(13.5, '700'), { color: on ? '#1c1710' : colors.muted }]}>{a}</Text>
                      </View>
                    </PressableScale>
                  </CascadeReveal>
                );
              })}
            </View>
            <TextInput
              value={otherAllergy} onChangeText={setOtherAllergy}
              placeholder="Autre allergie… (facultatif)" placeholderTextColor={colors.faint}
              style={[styles.otherInput, { backgroundColor: colors.surface, borderColor: colors.border, color: colors.text }]}
            />
          </View>
        );
      case 'photo':
        return (
          <View style={{ alignItems: 'center', marginTop: 6 }}>
            <PressableScale onPress={pickAvatar} scaleTo={0.94}>
              <View style={[styles.avatarRing, { borderColor: avatarUri ? Brand.accent : Brand.accent + '55' }]}>
                {avatarUri ? (
                  <Image source={{ uri: avatarUri }} style={styles.avatarImg} />
                ) : (
                  <View style={[styles.avatarImg, styles.avatarEmpty, { backgroundColor: colors.surface }]}>
                    <User size={52} color={colors.faint} strokeWidth={1.6} />
                  </View>
                )}
                <View style={[styles.avatarBadge, glow(Brand.accent, 10)]}>
                  <Camera size={18} color="#fff" strokeWidth={2.4} />
                </View>
              </View>
            </PressableScale>
            <Text style={[displayFont(17, '800'), { color: colors.text, marginTop: 16 }]}>
              {firstName.trim()} {lastName.trim()}
            </Text>
            <Text style={[bodyFont(12.5, '600'), { color: colors.muted, marginTop: 4 }]}>
              {[city, countryCode && countryName(countryCode)].filter(Boolean).join(', ')}
            </Text>
            {avatarUri && (
              <PressableScale onPress={() => setAvatarUri(null)}>
                <View style={styles.removePhoto}>
                  <X size={14} color={colors.muted} strokeWidth={2.4} />
                  <Text style={[bodyFont(12.5, '700'), { color: colors.muted }]}>Retirer la photo</Text>
                </View>
              </PressableScale>
            )}
          </View>
        );
    }
  };

  const libelleBouton = step === LAST
    ? 'Créer mon compte'
    : current.key === 'allergies' && allergies.length === 0 && !otherAllergy.trim()
      ? 'Je n\'en ai pas'
      : 'Continuer';

  return (
    <ScreenBg>
      <SafeAreaView style={{ flex: 1 }} edges={['top', 'bottom']}>
        <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
          {/* En-tête : retour, progression, compteur */}
          <View style={styles.header}>
            <PressableScale onPress={() => (step > 0 ? goTo(step - 1) : router.back())}>
              <View style={[styles.backBtn, { backgroundColor: colors.surface, borderColor: colors.border }]}>
                <ChevronLeft size={20} color={colors.text} />
              </View>
            </PressableScale>
            <Progress index={step} colors={colors} />
            <Text style={[bodyFont(12.5, '800'), { color: colors.muted, minWidth: 30, textAlign: 'right' }]}>
              {step + 1}/{STEPS.length}
            </Text>
          </View>

          <ScrollView contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled" showsVerticalScrollIndicator={false}>
            <Animated.View style={leaveStyle}>
              {/* La clé remonte l'étape : ses animations d'entrée se rejouent */}
              <View key={current.key}>
                <StepHero Icon={current.Icon} grad={current.grad} dir={dir} />
                <Entrance dir={dir} order={1}>
                  <Text style={[displayFont(26, '800'), { color: colors.text, marginTop: 22 }]}>{current.title}</Text>
                  <Text style={[bodyFont(14, '500'), { color: colors.muted, marginTop: 8, lineHeight: 20 }]}>
                    {current.subtitle}
                  </Text>
                </Entrance>
                <Entrance dir={dir} order={2}>
                  <Animated.View style={{ marginTop: 26, transform: [{ translateX: shakeX }] }}>
                    {renderChamp()}
                    {fieldErr && <Text style={styles.fieldError}>{fieldErr}</Text>}
                  </Animated.View>
                </Entrance>
              </View>
            </Animated.View>

            {error && (
              <ErrorNotice
                key={`${error.kind}:${error.message}`}
                error={error}
                onRetry={submit}
                style={{ marginTop: 14, marginBottom: 0 }}
              />
            )}

            {/* Bouton principal (fixe : seul le contenu de l'étape glisse) */}
            <PressableScale onPress={avancer} style={{ marginTop: 26 }}>
              <LinearGradient
                colors={[Brand.accentTop, Brand.accentBot]} start={{ x: 0, y: 0 }} end={{ x: 1, y: 1 }}
                style={[styles.mainBtn, glow(Brand.accent, 20), !valide && { opacity: 0.55 }]}
              >
                {busy ? (
                  <ActivityIndicator color="#fff" />
                ) : (
                  <>
                    <Text style={[bodyFont(15.5, '800'), { color: '#fff' }]}>{libelleBouton}</Text>
                    {step === LAST
                      ? <Check size={19} color="#fff" strokeWidth={2.8} />
                      : <ArrowRight size={19} color="#fff" strokeWidth={2.6} />}
                  </>
                )}
              </LinearGradient>
            </PressableScale>

            {step === 0 && (
              <PressableScale onPress={() => router.back()}>
                <Text style={[bodyFont(13, '700'), { color: Brand.accentLight, textAlign: 'center', marginTop: 18 }]}>
                  Déjà inscrit ? Se connecter
                </Text>
              </PressableScale>
            )}
            {step === LAST && !avatarUri && (
              <Text style={[bodyFont(12, '500'), { color: colors.faint, textAlign: 'center', marginTop: 14 }]}>
                Facultatif — vous pourrez l'ajouter plus tard depuis votre profil.
              </Text>
            )}

            <NgAfricaCredit style={styles.credit} />
          </ScrollView>
        </KeyboardAvoidingView>
      </SafeAreaView>

      {/* Confirmation visuelle avant la redirection finale */}
      {succes && (
        <Animated.View style={[styles.successOverlay, { opacity: succesFade }]} pointerEvents="none">
          <Animated.View style={[styles.successBadge, glow(Brand.accent, 24), { transform: [{ scale: checkPop }] }]}>
            <Check size={38} color="#fff" strokeWidth={3} />
          </Animated.View>
          <Text style={[displayFont(20, '800'), { color: '#fff', marginTop: 18 }]}>
            Bienvenue, {firstName.trim().split(' ')[0]} !
          </Text>
          <Text style={[bodyFont(13.5, '600'), { color: 'rgba(255,255,255,0.7)', marginTop: 6 }]}>Votre compte est prêt.</Text>
        </Animated.View>
      )}
    </ScreenBg>
  );
}

const styles = StyleSheet.create({
  header: { flexDirection: 'row', alignItems: 'center', gap: 14, paddingHorizontal: 24, paddingTop: 8 },
  backBtn: { width: 40, height: 40, borderRadius: 20, borderWidth: 1, alignItems: 'center', justifyContent: 'center' },
  segments: { flex: 1, flexDirection: 'row', gap: 5 },
  segment: { flex: 1, height: 5, borderRadius: 3, overflow: 'hidden' },
  segmentFill: { ...StyleSheet.absoluteFillObject, backgroundColor: Brand.accent, transformOrigin: 'left' },
  content: { paddingHorizontal: 24, paddingTop: 30, paddingBottom: 30, flexGrow: 1 },
  heroWrap: { width: 68, height: 68, alignItems: 'center', justifyContent: 'center' },
  hero: { width: 68, height: 68, borderRadius: 22, alignItems: 'center', justifyContent: 'center' },
  heroPulse: { position: 'absolute', width: 68, height: 68, borderRadius: 22, borderWidth: 2 },
  field: {
    flexDirection: 'row', alignItems: 'center', gap: 12,
    paddingHorizontal: 18, borderRadius: Radius.lg, borderWidth: 1, minHeight: 60,
  },
  fieldActive: { borderWidth: 1.5 },
  fieldInput: { flex: 1, fontSize: 17, fontWeight: '600', paddingVertical: 16 },
  fieldError: { color: '#ff6b70', fontSize: 12.5, fontWeight: '600', marginTop: 10, paddingHorizontal: 4 },
  suggestions: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginTop: 12 },
  suggestion: { paddingHorizontal: 12, paddingVertical: 7, borderRadius: Radius.pill, borderWidth: 1 },
  flagCard: { alignItems: 'center', paddingVertical: 22, borderRadius: Radius.lg, borderWidth: 1, marginBottom: 12 },
  flagBig: { fontSize: 64, lineHeight: 74 },
  eye: { padding: 4 },
  meterRow: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  meterBar: { flex: 1, height: 6, borderRadius: 3, overflow: 'hidden' },
  meterFill: { ...StyleSheet.absoluteFillObject, transformOrigin: 'left' },
  meterLabel: { minWidth: 76, textAlign: 'right', marginLeft: 4 },
  critere: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  allergyBox: { borderRadius: 20, borderWidth: 1, padding: 15 },
  allergyChips: { flexDirection: 'row', flexWrap: 'wrap', gap: 9 },
  chip: {
    flexDirection: 'row', alignItems: 'center', gap: 6,
    paddingHorizontal: 15, paddingVertical: 10, borderRadius: Radius.pill, borderWidth: 1,
  },
  otherInput: {
    marginTop: 14, borderWidth: 1, borderRadius: Radius.md,
    paddingHorizontal: 14, paddingVertical: 12, fontSize: 14, fontWeight: '600',
  },
  avatarRing: { width: 148, height: 148, borderRadius: 74, borderWidth: 2.5, padding: 5, alignItems: 'center', justifyContent: 'center' },
  avatarImg: { width: 132, height: 132, borderRadius: 66 },
  avatarEmpty: { alignItems: 'center', justifyContent: 'center' },
  avatarBadge: {
    position: 'absolute', right: 2, bottom: 2, width: 40, height: 40, borderRadius: 20,
    backgroundColor: Brand.accent, alignItems: 'center', justifyContent: 'center', borderWidth: 3, borderColor: '#080c09',
  },
  removePhoto: { flexDirection: 'row', alignItems: 'center', gap: 5, marginTop: 12, padding: 6 },
  // Poussé en bas de l'écran (content a flexGrow: 1)
  credit: { marginTop: 'auto', paddingTop: 28 },
  mainBtn: {
    flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 8,
    paddingVertical: 17, borderRadius: Radius.pill,
  },
  successOverlay: {
    ...StyleSheet.absoluteFillObject,
    backgroundColor: 'rgba(8,12,9,0.9)', alignItems: 'center', justifyContent: 'center',
  },
  successBadge: {
    width: 88, height: 88, borderRadius: 44, backgroundColor: Brand.accent,
    alignItems: 'center', justifyContent: 'center',
  },
});
