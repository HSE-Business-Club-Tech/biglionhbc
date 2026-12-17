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
function configSection(text, section) {
  const header = new RegExp(`^${section}:[^\n]*\n`, 'm').exec(text);
  if (!header) return null;
  const start = header.index + header[0].length;
  const rest = text.slice(start);
  const next = /^[A-Za-z_][\w-]*:/m.exec(rest);
  const end = next ? start + next.index : text.length;
  return { start, end, body: text.slice(start, end) };
}

function sectionValue(text, section, key) {
  const part = configSection(text, section);
  const m = part?.body.match(new RegExp(`^[ \t]*${key}:\\s*"(.*)"`, 'm'));
  return m ? m[1].trim() : '';
}

function setSectionValue(text, section, key, line) {
  const part = configSection(text, section);
  if (!part) return text;
  const re = new RegExp(`^[ \t]*${key}:.*$`, 'm');
  const body = re.test(part.body) ? part.body.replace(re, line) : line + '\n' + part.body;
  return text.slice(0, part.start) + body + text.slice(part.end);
}

const CFG_FIELDS = [
  { key: 'telegram_token', re: /^telegram_token:\s*"(.*)"/m },
  { key: 'admins', re: /^admins:\s*\[(.*?)\]/m },
  { key: 'llm_api_key', section: 'llm', field: 'api_key' },
  { key: 'llm_project', section: 'llm', field: 'project' },
  { key: 'speechkit_api_key', section: 'speechkit', field: 'api_key' },
  { key: 'storage_bucket', section: 'object_storage', field: 'bucket' },
  { key: 'storage_access_key_id', section: 'object_storage', field: 'access_key_id' },
  { key: 'storage_secret_access_key', section: 'object_storage', field: 'secret_access_key' },
  { key: 'calendar_id', section: 'caldav', field: 'calendar_id' },
  { key: 'dashboard_url', section: 'dashboard', field: 'url' },
];

async function readConfig() {
  const text = await readFile(CONFIG, 'utf-8').catch(() => '');
  const out = {};
  for (const f of CFG_FIELDS) {
    if (f.section) out[f.key] = sectionValue(text, f.section, f.field);
    else {
      const m = text.match(f.re);
      out[f.key] = m ? m[1].trim() : '';
    }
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
  text = setSectionValue(text, 'llm', 'api_key', `  api_key: ${yamlStr(data.llm_api_key)}`);
  text = setSectionValue(text, 'llm', 'project', `  project: ${yamlStr(data.llm_project)}`);
  const folder = String(data.llm_project || '').trim();
  if (folder) text = setSectionValue(text, 'llm', 'model', `  model: "gpt://${folder}/aliceai-llm-flash"`);

  const speechkitLine = `  api_key: ${yamlStr(data.speechkit_api_key)}`;
  if (configSection(text, 'speechkit')) {
    text = setSectionValue(text, 'speechkit', 'api_key', speechkitLine);
    text = setSectionValue(text, 'speechkit', 'async_url', '  async_url: https://transcribe.api.cloud.yandex.net/speech/stt/v2/longRunningRecognize');
    text = setSectionValue(text, 'speechkit', 'operation_url', '  operation_url: https://operation.api.cloud.yandex.net/operations');
  } else {
    const block = `speechkit:\n${speechkitLine}\n  url: https://stt.api.cloud.yandex.net/speech/v1/stt:recognize\n  async_url: https://transcribe.api.cloud.yandex.net/speech/stt/v2/longRunningRecognize\n  operation_url: https://operation.api.cloud.yandex.net/operations\n  language: ru-RU\n  max_duration_sec: 30\n  max_bytes: 1048576\n  max_long_duration_sec: 14400\n  max_long_bytes: 20971520\n  timeout_sec: 45\n  poll_interval_sec: 5\n  max_wait_sec: 3600\n\n`;
    text = /^caldav:/m.test(text) ? text.replace(/^caldav:/m, block + 'caldav:') : text + '\n' + block;
  }

  const storageValues = [
    ['bucket', 'storage_bucket'],
    ['access_key_id', 'storage_access_key_id'],
    ['secret_access_key', 'storage_secret_access_key'],
  ];
  if (configSection(text, 'object_storage')) {
    for (const [field, key] of storageValues) {
      text = setSectionValue(text, 'object_storage', field, `  ${field}: ${yamlStr(data[key])}`);
    }
  } else {
    const lines = storageValues.map(([field, key]) => `  ${field}: ${yamlStr(data[key])}`).join('\n');
    const block = `object_storage:\n  endpoint: https://storage.yandexcloud.net\n  region: ru-central1\n  prefix: voice\n${lines}\n\n`;
    text = /^caldav:/m.test(text) ? text.replace(/^caldav:/m, block + 'caldav:') : text + '\n' + block;
  }

  text = setSectionValue(text, 'caldav', 'calendar_id', `  calendar_id: ${yamlStr(data.calendar_id)}`);
  text = setSectionValue(text, 'dashboard', 'url', `  url: ${yamlStr(data.dashboard_url)}`);
  await writeFile(CONFIG, text, 'utf-8');
}

let usersApi;
const server = http.createServer(async (req, res) => {
  try {
    const url = new URL(req.url, 'http://localhost');

    if (
      url.pathname === '/api/users' || url.pathname.startsWith('/api/users/') ||
      url.pathname === '/api/tasks' || url.pathname.startsWith('/api/tasks/') ||
      url.pathname === '/api/calendar' || url.pathname.startsWith('/api/calendar/') ||
      url.pathname === '/api/bookings' || url.pathname.startsWith('/api/bookings/') ||
      url.pathname === '/api/knowledge' || url.pathname.startsWith('/api/knowledge/') ||
      url.pathname === '/api/artifacts' || url.pathname.startsWith('/api/artifacts/') ||
      url.pathname === '/api/activities' || url.pathname.startsWith('/api/activities/') ||
      url.pathname === '/api/attachments' || url.pathname.startsWith('/api/attachments/') ||
      url.pathname === '/api/mini' || url.pathname.startsWith('/api/mini/')
    ) {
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
