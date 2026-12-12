// Локальный предпросмотр дашборда: npm run dev -- --port 7100 --host 0.0.0.0
// Раздаёт статику из dashboard/, плюс страницу настройки /setup (запись в config.yaml).
// Без зависимостей, только Node.js.
import http from 'node:http';
import { readFile, writeFile, stat } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { proxyUsersApi, startUsersApi } from './dev-users-api.mjs';

const BASE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.join(BASE, 'dashboard');
const CONFIG = path.join(BASE, 'config.yaml');

const args = process.argv.slice(2);
function arg(name, fallback) {
  const i = args.indexOf('--' + name);
  if (i !== -1 && args[i + 1]) return args[i + 1];
  const eq = args.find(a => a.startsWith('--' + name + '='));
  if (eq) return eq.split('=')[1];
  return fallback;
}
const port = Number(arg('port', process.env.PORT || 7100));
const host = arg('host', '0.0.0.0');

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.ico': 'image/x-icon',
  '.woff2': 'font/woff2',
  '.txt': 'text/plain; charset=utf-8',
};

function send(res, code, body, type = 'text/plain; charset=utf-8') {
  res.writeHead(code, { 'Content-Type': type, 'Cache-Control': 'no-cache' });
  res.end(body);
}
function sendJson(res, code, obj) {
  send(res, code, JSON.stringify(obj), 'application/json; charset=utf-8');
}

// --- config.yaml: читаем и обновляем только известные поля, комментарии сохраняются ---
function cfgValue(text, re) {
  const m = text.match(re);
  if (!m) return '';
  return m[1].trim().replace(/^"|"$/g, '');
}
const CFG_FIELDS = [
  { key: 'telegram_token', re: /^telegram_token:\s*"(.*)"/m },
  { key: 'admins', re: /^admins:\s*\[(.*?)\]/m },
  { key: 'llm_api_key', re: /^(\s*)api_key:\s*"(.*)"/m, group: 2 },
  { key: 'llm_project', re: /^(\s*)project:\s*"(.*)"/m, group: 2 },
  { key: 'calendar_id', re: /^(\s*)calendar_id:\s*"(.*)"/m, group: 2 },
  { key: 'dashboard_url', re: /^(\s*)url:\s*"(.*)"/m, group: 2 },
];

async function readConfig() {
  const text = await readFile(CONFIG, 'utf-8').catch(() => '');
  const out = {};
  for (const f of CFG_FIELDS) {
    const m = text.match(f.re);
    out[f.key] = m ? m[f.group || 1].trim() : '';
  }
  return out;
}

function yamlStr(v) {
  return JSON.stringify(String(v ?? '')); // двойные кавычки + экранирование — валидный YAML
}

async function writeConfig(data) {
  let text = await readFile(CONFIG, 'utf-8');
  const set = (re, line) => { text = re.test(text) ? text.replace(re, line) : text; };
  set(/^telegram_token:.*$/m, `telegram_token: ${yamlStr(data.telegram_token)}`);
  const admin = String(data.admins || '').replace(/\D/g, '');
  set(/^admins:.*$/m, `admins: ${admin ? '[' + admin + ']' : '[]'}`);
  set(/^(\s*)api_key:.*$/m, `$1api_key: ${yamlStr(data.llm_api_key)}`);
  set(/^(\s*)project:.*$/m, `$1project: ${yamlStr(data.llm_project)}`);
  const folder = String(data.llm_project || '').trim();
  if (folder) set(/^(\s*)model:.*$/m, `$1model: "gpt://${folder}/aliceai-llm-flash"`);
  set(/^(\s*)calendar_id:.*$/m, `$1calendar_id: ${yamlStr(data.calendar_id)}`);
  set(/^(\s*)url:.*$/m, `$1url: ${yamlStr(data.dashboard_url)}`);
  await writeFile(CONFIG, text, 'utf-8');
}

let usersApi;
const server = http.createServer(async (req, res) => {
  try {
    const url = new URL(req.url, 'http://localhost');

    if (url.pathname === '/api/users' || url.pathname.startsWith('/api/users/')) {
      return proxyUsersApi(req, res, url, usersApi.port);
    }
    if (url.pathname === '/setup') {
      const body = await readFile(path.join(BASE, 'setup.html'));
      return send(res, 200, body, 'text/html; charset=utf-8');
    }
    if (url.pathname === '/api/config' && req.method === 'GET') {
      return sendJson(res, 200, await readConfig());
    }
    if (url.pathname === '/api/config' && req.method === 'POST') {
      let raw = '';
      for await (const chunk of req) {
        raw += chunk;
        if (raw.length > 64 * 1024) return sendJson(res, 413, { ok: false, error: 'Слишком большой запрос' });
      }
      const data = JSON.parse(raw || '{}');
      await writeConfig(data);
      return sendJson(res, 200, { ok: true });
    }

    let p = decodeURIComponent(url.pathname);
    if (p.endsWith('/')) p += 'index.html';
    const file = path.normalize(path.join(ROOT, p));
    if (!file.startsWith(ROOT)) return send(res, 403, 'Forbidden');
    const s = await stat(file).catch(() => null);
    const target = s && s.isDirectory() ? path.join(file, 'index.html') : file;
    const body = await readFile(target);
    send(res, 200, body, MIME[path.extname(target).toLowerCase()] || 'application/octet-stream');
  } catch (e) {
    send(res, 404, 'Not found');
  }
});

async function start() {
  usersApi = await startUsersApi(BASE, args);
  server.listen(port, host, () => {
    console.log(`Дашборд Бизнес-клуба ВШЭ: http://localhost:${port}/`);
    console.log(`Настройка «Большого Льва»: http://localhost:${port}/setup`);
  });
}

function shutdown() {
  usersApi?.stop();
  server.closeAllConnections();
  server.close(() => process.exit(0));
  setTimeout(() => process.exit(0), 1000).unref();
}
process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
process.on('exit', () => usersApi?.stop());

start().catch(error => {
  console.error(error);
  usersApi?.stop();
  process.exit(1);
});
