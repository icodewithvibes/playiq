// Runs the assistant relay on this computer for testing: http://localhost:8787/api/coach
// The key is asked for here (hidden) and kept only in this window's memory – it is never written to a file.
import http from 'node:http';
import readline from 'node:readline';

async function askKey() {
  if (process.env.ANTHROPIC_API_KEY) return;
  console.log('');
  console.log('=== PlayIQ assistant ===');
  console.log('Paste your Anthropic API key below and press Enter.');
  console.log('(Nothing shows while you paste - that is on purpose, so the key stays hidden.)');
  console.log('');
  const rl = readline.createInterface({ input: process.stdin, output: process.stdout, terminal: true });
  rl._writeToOutput = () => {};
  const key = await new Promise(res => rl.question('', a => { rl.close(); res(a.trim()); }));
  if (!key) { console.log('No key entered – stopping.'); process.exit(1); }
  process.env.ANTHROPIC_API_KEY = key;
}

await askKey();
process.env.PLAYIQ_DEV_KEY ||= 'local';
const { default: handler } = await import('./api/coach.js');

http.createServer((req, res) => {
  let raw = '';
  req.on('data', c => { raw += c; if (raw.length > 200000) req.destroy(); });
  req.on('end', () => {
    try { req.body = raw ? JSON.parse(raw) : {}; } catch { req.body = {}; }
    res.status = c => { res.statusCode = c; return res; };
    res.json = o => { res.setHeader('content-type', 'application/json'); res.end(JSON.stringify(o)); };
    if (!req.url.startsWith('/api/coach')) return res.status(404).json({ error: 'Not found' });
    Promise.resolve(handler(req, res)).catch(e => { console.error(e); if (!res.writableEnded) res.status(500).json({ error: 'Server error' }); });
  });
}).listen(8787, '127.0.0.1', () => console.log('\nPlayIQ assistant is running. Leave this window open and go back to the app.\n'));
