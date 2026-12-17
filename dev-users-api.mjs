// Локальный запуск Python API пользователей и проксирование без сторонних зависимостей.
import http from 'node:http';
import net from 'node:net';
import path from 'node:path';
import { spawn } from 'node:child_process';

function argValue(args, name, fallback = '') {
  const index = args.indexOf('--' + name);
  if (index !== -1 && args[index + 1]) return args[index + 1];
  const equal = args.find(item => item.startsWith('--' + name + '='));
  return equal ? equal.slice(name.length + 3) : fallback;
}

async function freePort() {
  return await new Promise((resolve, reject) => {
    const socket = net.createServer();
    socket.unref();
    socket.on('error', reject);
    socket.listen(0, '127.0.0.1', () => {
      const { port } = socket.address();
      socket.close(() => resolve(port));
    });
  });
}

async function waitUntilReady(port, child) {
  for (let attempt = 0; attempt < 60; attempt++) {
    if (child.exitCode !== null) throw new Error(`Python API завершился с кодом ${child.exitCode}`);
    try {
      const response = await fetch(`http://127.0.0.1:${port}/api/health`);
      if (response.ok) return;
    } catch {
      // Процесс ещё запускается.
    }
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  throw new Error('Python API пользователей не запустился за 6 секунд');
}

export async function startUsersApi(base, args) {
  const port = Number(argValue(args, 'api-port', process.env.DASHBOARD_API_PORT || await freePort()));
  const python = process.env.DASHBOARD_PYTHON || (process.platform === 'win32'
    ? path.join(base, '.venv', 'Scripts', 'python.exe')
    : path.join(base, '.venv', 'bin', 'python'));
  const pythonArgs = ['-m', 'bot.dashboard_api', '--host', '127.0.0.1', '--port', String(port)];
  const dbPath = argValue(args, 'db-path', process.env.DASHBOARD_DB_PATH);
  if (dbPath) pythonArgs.push('--db-path', dbPath);
  const attachmentRoot = argValue(args, 'attachment-root', process.env.DASHBOARD_ATTACHMENT_ROOT);
  if (attachmentRoot) pythonArgs.push('--attachment-root', attachmentRoot);
  if (args.includes('--no-network')) pythonArgs.push('--no-network');

  const child = spawn(python, pythonArgs, { cwd: base, stdio: ['ignore', 'pipe', 'pipe'] });
  child.stdout.on('data', chunk => process.stdout.write(`[users-api] ${chunk}`));
  child.stderr.on('data', chunk => process.stderr.write(`[users-api] ${chunk}`));
  try {
    await waitUntilReady(port, child);
  } catch (error) {
    child.kill();
    throw error;
  }
  return {
    port,
    stop() {
      if (child.exitCode === null) child.kill();
    },
  };
}

export function proxyUsersApi(req, res, url, port) {
  const upstream = http.request({
    hostname: '127.0.0.1',
    port,
    path: url.pathname + url.search,
    method: req.method,
    headers: { ...req.headers, host: req.headers.host || `localhost:${port}` },
  }, response => {
    res.writeHead(response.statusCode || 502, response.headers);
    response.pipe(res);
  });
  upstream.on('error', () => {
    if (!res.headersSent) res.writeHead(502, { 'Content-Type': 'application/json; charset=utf-8' });
    res.end(JSON.stringify({ error: 'API пользователей недоступно. Перезапустите предпросмотр.' }));
  });
  req.pipe(upstream);
}
