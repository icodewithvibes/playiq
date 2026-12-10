// PlayIQ voice relay. Turns IQ's reply into natural speech with ElevenLabs. The key never reaches the browser:
// it lives here as the ELEVENLABS_API_KEY environment variable. Only a signed-in PlayIQ coach may call it.
const FB_KEY = 'AIzaSyA2yViQ8geJc25CHIGGl2iHpzcESZXUxfw';   // public Firebase web key (same one the app ships)
const PROJECT = 'playiq-salem';
const ORIGINS = ['https://icodewithvibes.github.io', 'http://localhost:8765'];
const VOICE = process.env.ELEVENLABS_VOICE_ID || 'JBFqnCBsd6RMkjVDRZzb';   // "George", a warm British stock ElevenLabs voice
const known = new Map();   // idToken -> { uid, until }  (saves two lookups on every sentence)
const hits = new Map();

async function coachUid(idToken) {
  const k = known.get(idToken); if (k && k.until > Date.now()) return k.uid;
  const r = await fetch(`https://identitytoolkit.googleapis.com/v1/accounts:lookup?key=${FB_KEY}`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ idToken }) });
  if (!r.ok) return null;
  const uid = (await r.json()).users?.[0]?.localId; if (!uid) return null;
  const d = await fetch(`https://firestore.googleapis.com/v1/projects/${PROJECT}/databases/(default)/documents/users/${uid}`, { headers: { authorization: `Bearer ${idToken}` } });
  if (!d.ok) return null;
  const ok = (await d.json()).fields?.role?.stringValue === 'coach' ? uid : null;
  if (ok) { if (known.size > 200) known.clear(); known.set(idToken, { uid: ok, until: Date.now() + 10 * 60000 }); }
  return ok;
}

export default async function handler(req, res) {
  const origin = req.headers.origin || '';
  if (ORIGINS.includes(origin)) res.setHeader('Access-Control-Allow-Origin', origin);
  res.setHeader('Vary', 'Origin');
  res.setHeader('Access-Control-Allow-Headers', 'content-type');
  res.setHeader('Access-Control-Allow-Methods', 'POST, OPTIONS');
  if (req.method === 'OPTIONS') return res.status(204).end();
  if (req.method !== 'POST') return res.status(405).json({ error: 'POST only' });

  const { idToken, devKey, text } = req.body || {};
  let uid = null;
  if (devKey && process.env.PLAYIQ_DEV_KEY && devKey === process.env.PLAYIQ_DEV_KEY) uid = 'dev';
  else if (typeof idToken === 'string') uid = await coachUid(idToken).catch(() => null);
  if (!uid) return res.status(403).json({ error: 'Sign in as the coach.' });
  if (!process.env.ELEVENLABS_API_KEY) return res.status(501).json({ error: 'No voice key yet. Add ELEVENLABS_API_KEY in Vercel, then redeploy.' });
  if (typeof text !== 'string' || !text.trim() || text.length > 600) return res.status(400).json({ error: 'Up to 600 characters.' });

  const now = Date.now(), mine = (hits.get(uid) || []).filter(t => now - t < 60000);
  if (mine.length >= 30) return res.status(429).json({ error: 'Slow down a little.' });
  mine.push(now); hits.set(uid, mine);

  const r = await fetch(`https://api.elevenlabs.io/v1/text-to-speech/${VOICE}/stream?output_format=mp3_22050_32&optimize_streaming_latency=3`, {
    method: 'POST', headers: { 'xi-api-key': process.env.ELEVENLABS_API_KEY, 'content-type': 'application/json', accept: 'audio/mpeg' },
    body: JSON.stringify({ text, model_id: process.env.ELEVENLABS_MODEL || 'eleven_turbo_v2_5', voice_settings: { stability: 0.42, similarity_boost: 0.8, style: 0.3, use_speaker_boost: true, speed: 1.05 } }),
  });
  if (!r.ok || !r.body) return res.status(r.status === 401 ? 501 : 502).json({ error: 'The voice service said no (' + r.status + ').' });
  res.setHeader('content-type', 'audio/mpeg'); res.setHeader('cache-control', 'no-store'); res.status(200);
  const reader = r.body.getReader();
  for (;;) { const { done, value } = await reader.read(); if (done) break; res.write(Buffer.from(value)); }
  res.end();
}
