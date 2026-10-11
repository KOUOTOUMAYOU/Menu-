// ═══════════════════════════════════════════════════════
//  MENU — Connexion Google / Apple
//  Identifiants Google Cloud > Identifiants (pas des secrets).
//  Le schéma iOS (com.googleusercontent.apps.…) se règle, lui,
//  dans app.json (plugin @react-native-google-signin).
// ═══════════════════════════════════════════════════════

/** ID client « Application Web » : audience des idTokens vérifiés par le backend. */
export const GOOGLE_WEB_CLIENT_ID = '1049324862571-s1g3lave2280tnkh05knbb8ktsal0t7p.apps.googleusercontent.com';

/** ID client iOS (type « iOS », bundle cm.cambus.menu). */
export const GOOGLE_IOS_CLIENT_ID = '1049324862571-qotd3ue2nf9eonl292ihist68i026g69.apps.googleusercontent.com';

/** Faux tant que les identifiants ci-dessus n'ont pas été renseignés. */
export const GOOGLE_CONFIGURE = !GOOGLE_WEB_CLIENT_ID.startsWith('REMPLACER');
