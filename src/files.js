// A second, tiny Worker that only hands out photos as downloads. The Android app keeps links of its own address inside its window, where a
// download does nothing; a link to another address opens in the phone's browser, which saves the photo. So the app never needs a new install.
import { servePhoto } from './photos.js';
export default { async fetch(req, env) { try { return await servePhoto(req, env, true); } catch { return new Response('Try again', { status: 500 }); } } };
