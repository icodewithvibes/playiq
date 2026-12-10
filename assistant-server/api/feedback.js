// PlayIQ feedback box. Coaches type or dictate what is broken or what they want changed; it is kept in one JSON
// file in a Vercel Blob store. The file name (FEEDBACK_PATH) is the only thing that lets anyone read it back.
import { put, list } from '@vercel/blob';

const ORIGINS = ['https://icodewithvibes.github.io', 'http://localhost:8765'];
const PATH = process.env.FEEDBACK_PATH || '';
const hits = new Map();
const str = (v, n) => String(v == null ? '' : v).replace(/[\u0000-\u0008\u000b-\u001f]/g, ' ').slice(0, n);

const DIR = PATH.replace(/[.]json$/, '') + '/';
// every batch of notes is its own small file, so two coaches sending at once can never overwrite each other
async function readAll() {
  const out = []; let cursor;
  do {
    const page = await list({ prefix: DIR, limit: 1000, cursor });
    const got = await Promise.all(page.blobs.map(b => fetch(b.url).then(r => r.ok ? r.json() : []).catch(() => [])));
    for (const g of got) if (Array.isArray(g)) out.push(...g);
    cursor = page.hasMore ? page.cursor : null;
  } while (cursor);
  const seen = new Set();
  return out.filter(f => f && f.id && !seen.has(f.id) && seen.add(f.id)).sort((x, y) => String(x.got).localeCompare(String(y.got)));
}

export default async function handler(req, res) {
  const origin = req.headers.origin || '';
  if (ORIGINS.includes(origin)) res.setHeader('Access-Control-Allow-Origin', origin);
  res.setHeader('Vary', 'Origin');
  res.setHeader('Access-Control-Allow-Headers', 'content-type');
  res.setHeader('Access-Control-Allow-Methods', 'GET, POST, OPTIONS');
  res.setHeader('Cache-Control', 'no-store');
  if (req.method === 'OPTIONS') return res.status(204).end();
  if (!PATH || !process.env.BLOB_READ_WRITE_TOKEN) return res.status(501).json({ error: 'Feedback storage is not set up yet.' });

  try {
    if (req.method === 'GET') {   // reading it back needs the file name
      if ((req.query?.k || '') !== PATH) return res.status(404).json({ error: 'Not found' });
      return res.status(200).json({ items: await readAll() });
    }
    if (req.method !== 'POST') return res.status(405).json({ error: 'POST only' });

    const ip = str(String(req.headers['x-forwarded-for'] || '').split(',')[0], 60) || 'x';
    const now = Date.now(), mine = (hits.get(ip) || []).filter(t => now - t < 60000);
    if (mine.length >= 6) return res.status(429).json({ error: 'Slow down a little.' });
    mine.push(now); hits.set(ip, mine);

    const inc = (Array.isArray(req.body?.items) ? req.body.items : []).slice(0, 10)
      .map(f => ({ id: str(f?.id, 40), at: str(f?.at, 30), who: str(f?.who, 60), build: str(f?.build, 20), where: str(f?.where, 40), play: str(f?.play, 60), text: str(f?.text, 1500).trim(), got: new Date().toISOString() }))
      .filter(f => f.id && f.text.length >= 4);
    if (!inc.length) return res.status(400).json({ error: 'Nothing to save.' });

    await put(DIR + Date.now() + '-' + Math.random().toString(36).slice(2, 8) + '.json', JSON.stringify(inc), { access: 'public', addRandomSuffix: false, contentType: 'application/json' });
    return res.status(200).json({ ok: true, saved: inc.map(f => f.id) });
  } catch (e) {
    return res.status(500).json({ error: 'Could not save feedback.' });
  }
}
