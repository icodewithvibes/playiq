// PlayIQ assistant relay. The browser never sees the Anthropic key: it lives here as the
// ANTHROPIC_API_KEY environment variable. Only a signed-in PlayIQ coach may call it.
import Anthropic from '@anthropic-ai/sdk';
import { SYSTEM, ACTION_SCHEMA } from '../knowledge.js';

let client = null;
const FB_KEY = 'AIzaSyA2yViQ8geJc25CHIGGl2iHpzcESZXUxfw';   // public Firebase web key (same one the app ships)
const PROJECT = 'playiq-salem';
const ORIGINS = ['https://icodewithvibes.github.io', 'http://localhost:8765'];
const hits = new Map();   // uid -> recent request times (best effort, per server instance)

async function coachUid(idToken) {
  const r = await fetch(`https://identitytoolkit.googleapis.com/v1/accounts:lookup?key=${FB_KEY}`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ idToken }) });
  if (!r.ok) return null;
  const uid = (await r.json()).users?.[0]?.localId; if (!uid) return null;
  const d = await fetch(`https://firestore.googleapis.com/v1/projects/${PROJECT}/databases/(default)/documents/users/${uid}`, { headers: { authorization: `Bearer ${idToken}` } });
  if (!d.ok) return null;
  return (await d.json()).fields?.role?.stringValue === 'coach' ? uid : null;
}

export default async function handler(req, res) {
  const origin = req.headers.origin || '';
  if (ORIGINS.includes(origin)) res.setHeader('Access-Control-Allow-Origin', origin);
  res.setHeader('Vary', 'Origin');
  res.setHeader('Access-Control-Allow-Headers', 'content-type');
  res.setHeader('Access-Control-Allow-Methods', 'POST, OPTIONS');
  if (req.method === 'OPTIONS') return res.status(204).end();
  if (req.method !== 'POST') return res.status(405).json({ error: 'POST only' });

  const { idToken, devKey, text, state, history, fast, images } = req.body || {};
  let uid = null;
  if (devKey && process.env.PLAYIQ_DEV_KEY && devKey === process.env.PLAYIQ_DEV_KEY) uid = 'dev';
  else if (typeof idToken === 'string') uid = await coachUid(idToken).catch(() => null);
  if (!uid) return res.status(403).json({ error: 'Sign in as the coach to use the assistant.' });
  if (!process.env.ANTHROPIC_API_KEY) return res.status(500).json({ error: 'The assistant has no API key yet. Add ANTHROPIC_API_KEY in Vercel, then redeploy.' });

  const now = Date.now(), mine = (hits.get(uid) || []).filter(t => now - t < 60000);
  if (mine.length >= 20) return res.status(429).json({ error: 'Slow down a little – try again in a minute.' });
  mine.push(now); hits.set(uid, mine);

  if (typeof text !== 'string' || !text.trim() || text.length > 2000) return res.status(400).json({ error: 'Say or type what you want (up to 2,000 characters).' });
  const stateStr = JSON.stringify(state || {});
  if (stateStr.length > 60000) return res.status(400).json({ error: 'Play is too large.' });
  const past = (Array.isArray(history) ? history : []).slice(-8).filter(m => (m.role === 'user' || m.role === 'assistant') && typeof m.content === 'string').map(m => ({ role: m.role, content: m.content.slice(0, 3000) }));
  while (past.length && past[0].role !== 'user') past.shift();
  // pictures of a play (a diagram, a whiteboard, frames of a video): JPEG, base64, at most 8
  const pics = (Array.isArray(images) ? images : []).filter(d => typeof d === 'string' && d.length > 200 && d.length < 900000 && /^[A-Za-z0-9+/=]+$/.test(d)).slice(0, 8);
  if (pics.reduce((n, d) => n + d.length, 0) > 3600000) return res.status(400).json({ error: 'Those pictures are too large – use fewer or smaller ones.' });

  try {
    client = client || new Anthropic();
    const system = [{ type: 'text', text: SYSTEM, cache_control: { type: 'ephemeral' } }];
    const ask = `APP STATE:\n${stateStr}\n\nCOACH SAID:\n${text.trim()}`;
    const messages = [...past, { role: 'user', content: pics.length ? [...pics.map(data => ({ type: 'image', source: { type: 'base64', media_type: 'image/jpeg', data } })), { type: 'text', text: ask }] : ask }];
    const format = { type: 'json_schema', schema: ACTION_SCHEMA };
    let response = null;
    if (fast === true && !pics.length) {   // a short spoken command: answer with the quickest model, fall through to the big one if it can't
      try {
        const quick = await client.messages.create({ model: 'claude-haiku-5-5', max_tokens: 3000, system, messages, output_config: { format } });
        const t = quick.content.find(b => b.type === 'text');
        if (quick.stop_reason === 'end_turn' && t) { JSON.parse(t.text); response = quick; }
      } catch (e) { response = null; }
    }
    response = response || await client.beta.messages.create({
      model: 'claude-opus-5-5',
      max_tokens: pics.length ? 14000 : 8000,
      betas: ['server-side-fallback-2026-07-01'],
      fallbacks: 'default',
      system,
      output_config: { effort: pics.length ? 'high' : text.length > 160 ? 'medium' : 'low', format },
      messages,
    });
    if (response.stop_reason === 'refusal') return res.status(200).json({ say: 'I can’t help with that one.', actions: [] });
    const out = response.content.find(b => b.type === 'text');
    let parsed; try { parsed = JSON.parse(out?.text || ''); } catch { parsed = null; }
    if (!parsed) return res.status(502).json({ error: 'The assistant gave an answer I couldn’t read. Try again.' });
    return res.status(200).json(parsed);
  } catch (e) {
    if (e instanceof Anthropic.RateLimitError) return res.status(429).json({ error: 'The assistant is busy – try again in a moment.' });
    if (e instanceof Anthropic.AuthenticationError) return res.status(500).json({ error: 'The API key on the server is missing or wrong.' });
    if (e instanceof Anthropic.APIError) return res.status(502).json({ error: `Assistant error (${e.status || 'network'}).` });
    return res.status(500).json({ error: 'Something went wrong on the server.' });
  }
}
