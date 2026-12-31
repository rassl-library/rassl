import { initializeApp } from './vendor/firebase-app.js';
import { initializeAuth, inMemoryPersistence, browserPopupRedirectResolver, connectAuthEmulator, GoogleAuthProvider, signInWithPopup } from './vendor/firebase-auth.js';
import { $, api, toast } from './ui.js';

const config = await fetch('/catalogue/firebase-config.json').then(r => r.json());
// Nothing is remembered in the browser: the sign-in goes to the library system, which checks the account
const auth = initializeAuth(initializeApp(config), { persistence: inMemoryPersistence, popupRedirectResolver: browserPopupRedirectResolver });
if (config.authEmulator) connectAuthEmulator(auth, config.authEmulator);
const google = new GoogleAuthProvider();
google.setCustomParameters({ prompt: 'select_account', login_hint: 'rassl.library@gmail.com' });
$('#go').disabled = false;
$('#go').onclick = async () => {
  try {
    const { user } = await signInWithPopup(auth, google);
    await api('firebase', { refresh_token: user.refreshToken });
    location.href = '/#admin';
  } catch (e) {
    toast({
      'auth/unauthorized-domain': 'Add “localhost” under Authentication, Settings, Authorized domains in the Firebase console.',
      'auth/operation-not-allowed': 'Turn on Google under Authentication, Sign-in method in the Firebase console.',
      'auth/popup-blocked': 'The browser blocked the Google window. Allow pop-ups for this page and try again.',
      'auth/popup-closed-by-user': 'The Google window was closed before signing in.',
      'auth/network-request-failed': 'Google could not be reached. Check the internet connection.',
    }[e.code] || e.message, true);
  }
};
