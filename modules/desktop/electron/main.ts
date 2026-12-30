import { app, BrowserWindow, dialog, ipcMain, Menu, safeStorage, session, shell, type IpcMainInvokeEvent } from 'electron';
import {
  existsSync,
  lstatSync,
  mkdirSync,
  readFileSync,
  realpathSync,
  rmSync,
  statSync,
  unlinkSync,
  writeFileSync
} from 'node:fs';
import { open } from 'node:fs/promises';
import { basename, extname, isAbsolute, join, relative, resolve, sep } from 'node:path';
import {
  DEFAULT_DOWNLOAD_IDLE_TIMEOUT_MS,
  DEFAULT_DOWNLOAD_MAX_RETRIES,
  DEFAULT_MAX_DOWNLOAD_BYTES,
  downloadFileWithVerify,
  hashFileStream
} from './download';

const MAX_DOWNLOAD_BYTES = DEFAULT_MAX_DOWNLOAD_BYTES;
const DOWNLOAD_IDLE_TIMEOUT_MS = DEFAULT_DOWNLOAD_IDLE_TIMEOUT_MS;
const DOWNLOAD_MAX_RETRIES = DEFAULT_DOWNLOAD_MAX_RETRIES;
const ALLOWED_METHODS = new Set(['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD']);
const ALLOWED_API_PREFIXES = [
  '/api/v1/auth',
  '/api/v1/orders',
  '/api/v1/workflows',
  '/api/v1/uploads',
  '/api/v1/files',
  '/api/v1/intake',
  '/api/v1/audit'
];
const BLOCKED_DEBUG_FLAGS = ['--inspect', '--inspect-brk', '--remote-debugging-port', '--remote-debugging-pipe'];
const BLOCKED_OPEN_EXTS = new Set([
  '.exe',
  '.bat',
  '.cmd',
  '.com',
  '.msi',
  '.ps1',
  '.vbs',
  '.vbe',
  '.js',
  '.jse',
  '.wsf',
  '.wsh',
  '.scr',
  '.pif',
  '.hta',
  '.cpl',
  '.lnk',
  '.reg',
  '.dll'
]);

if (
  app.isPackaged &&
  process.argv.some((arg) => BLOCKED_DEBUG_FLAGS.some((flag) => arg === flag || arg.startsWith(`${flag}=`)))
) {
  app.exit(1);
}

let win: BrowserWindow | null = null;
let reloadAttempts = 0;
const allowedReadPaths = new Set<string>();
const allowedOpenPaths = new Set<string>();
const activeApiRequests = new Map<string, AbortController>();

function downloadsRoot(): string {
  const dir = resolve(join(app.getPath('userData'), 'downloads'));
  mkdirSync(dir, { recursive: true });
  return realpathSync(dir);
}

function isInsideDir(baseDir: string, targetPath: string): boolean {
  const rel = relative(baseDir, targetPath);
  return Boolean(rel) && !rel.startsWith('..') && !isAbsolute(rel);
}

function hasHiddenPathSegment(filePath: string): boolean {
  return filePath.split(sep).some((part) => part.startsWith('.') && part.length > 1);
}

function isLocalHostname(hostname: string): boolean {
  const host = hostname.toLowerCase();
  if (host === 'localhost' || host === '127.0.0.1' || host === '::1' || host === '[::1]' || host.endsWith('.local')) {
    return true;
  }
  if (/^10\.\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(host)) return true;
  if (/^192\.168\.\d{1,3}\.\d{1,3}$/.test(host)) return true;
  const m172 = host.match(/^172\.(\d{1,2})\.\d{1,3}\.\d{1,3}$/);
  if (m172) {
    const second = Number(m172[1]);
    if (second >= 16 && second <= 31) return true;
  }
  return false;
}

function validateRemoteUrl(rawUrl: string): string {
  let parsed: URL;
  try {
    parsed = new URL(rawUrl);
  } catch {
    throw new Error('Некорректный адрес сервера.');
  }
  const allowedScheme = parsed.protocol === 'https:' || (parsed.protocol === 'http:' && isLocalHostname(parsed.hostname));
  if (!allowedScheme) {
    throw new Error('Для удалённого сервера требуется защищённое соединение HTTPS.');
  }
  const decodedPath = decodeURIComponent(parsed.pathname);
  if (decodedPath.includes('..') || /\/\.env|\/\.git|\/admin|\/internal\//i.test(decodedPath)) {
    throw new Error('Доступ к указанному маршруту запрещён политикой безопасности.');
  }
  const isHealth = decodedPath === '/health';
  const isAllowedApi = ALLOWED_API_PREFIXES.some(
    (prefix) => decodedPath === prefix || decodedPath.startsWith(`${prefix}/`)
  );
  if (!isHealth && !isAllowedApi) {
    throw new Error('Запрос к неразрешённому маршруту API заблокирован.');
  }
  return parsed.toString();
}

function getTrustedDevUrl(): string | null {
  if (app.isPackaged) return null;
  const devUrl = process.env.VITE_DEV_SERVER_URL;
  if (!devUrl) return null;
  try {
    const parsed = new URL(devUrl);
    if (parsed.protocol === 'http:' && (parsed.hostname === 'localhost' || parsed.hostname === '127.0.0.1')) {
      return parsed.toString();
    }
  } catch {}
  return null;
}

function assertTrustedSender(event: IpcMainInvokeEvent): void {
  if (!win || event.senderFrame !== win.webContents.mainFrame) {
    throw new Error('Недоверенный источник IPC-запроса.');
  }
}

function canonicalExistingFile(filePath: string): string {
  if (typeof filePath !== 'string' || !filePath.trim() || filePath.length > 4096) {
    throw new Error('Некорректный путь к файлу.');
  }
  const resolved = resolve(filePath);
  if (!existsSync(resolved)) {
    throw new Error('Файл не найден на диске.');
  }
  const lstat = lstatSync(resolved);
  if (lstat.isSymbolicLink() || !lstat.isFile()) {
    throw new Error('Доступ к символическим ссылкам и каталогам запрещён.');
  }
  return realpathSync(resolved);
}

function validateAllowedReadPath(filePath: string): string {
  const real = canonicalExistingFile(filePath);
  if (!allowedReadPaths.has(real)) {
    throw new Error('Доступ к указанному файлу не разрешён.');
  }
  return real;
}

function validateAllowedOpenPath(filePath: string): string {
  const real = canonicalExistingFile(filePath);
  if (!allowedOpenPaths.has(real) || !isInsideDir(downloadsRoot(), real)) {
    throw new Error('Открытие файла вне каталога загрузок запрещено.');
  }
  return real;
}

function sanitizeName(name: string): string {
  return basename(name).replace(/[<>:"/\\|?*\x00-\x1F]/g, '_').replace(/^\.+/, '') || 'file';
}

function sessionFilePath(): string {
  return resolve(join(app.getPath('userData'), 'session.bin'));
}

function isAllowedNavigation(targetUrl: string): boolean {
  const devUrl = getTrustedDevUrl();
  if (devUrl) {
    try {
      return new URL(targetUrl).origin === new URL(devUrl).origin;
    } catch {
      return false;
    }
  }
  const expectedFile = resolve(join(__dirname, '../dist/index.html'));
  try {
    const parsed = new URL(targetUrl);
    if (parsed.protocol !== 'file:') return false;
    const decoded = decodeURIComponent(parsed.pathname).replace(/^\/([a-zA-Z]:)/, '$1');
    return resolve(decoded) === expectedFile;
  } catch {
    return false;
  }
}

function loadAppEntry(target: BrowserWindow) {
  const devUrl = getTrustedDevUrl();
  if (devUrl) {
    void target.loadURL(devUrl);
  } else {
    void target.loadFile(join(__dirname, '../dist/index.html'));
  }
}

function createWindow() {
  Menu.setApplicationMenu(null);
  session.defaultSession.setPermissionRequestHandler((_webContents, _permission, callback) => {
    callback(false);
  });
  win = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 1024,
    minHeight: 720,
    backgroundColor: '#F5F6F8',
    autoHideMenuBar: true,
    show: false,
    webPreferences: {
      preload: join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      devTools: false,
      webviewTag: false
    }
  });
  win.removeMenu();
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  win.webContents.on('will-attach-webview', (event) => {
    event.preventDefault();
  });
  win.webContents.on('will-navigate', (event, targetUrl) => {
    if (!isAllowedNavigation(targetUrl)) {
      event.preventDefault();
    }
  });
  win.webContents.on('context-menu', (event, params) => {
    if (!params.isEditable && !params.selectionText) {
      event.preventDefault();
    }
  });
  win.webContents.on('render-process-gone', (_event, details) => {
    if (details.reason === 'clean-exit' || !win || reloadAttempts >= 3) return;
    reloadAttempts += 1;
    setTimeout(() => {
      if (win && !win.isDestroyed()) loadAppEntry(win);
    }, 500 * reloadAttempts);
  });
  win.webContents.on('did-finish-load', () => {
    reloadAttempts = 0;
  });
  win.webContents.on('before-input-event', (event, input) => {
    const key = input.key.toLowerCase();
    const ctrlOrMeta = input.control || input.meta;
    const isDevToolsShortcut =
      key === 'f12' ||
      (ctrlOrMeta && input.shift && (key === 'i' || key === 'j' || key === 'c' || key === 'k')) ||
      (ctrlOrMeta && input.alt && key === 'i') ||
      (ctrlOrMeta && key === 'u');
    if (isDevToolsShortcut) {
      event.preventDefault();
    }
  });
  win.webContents.on('devtools-opened', () => {
    win?.webContents.closeDevTools();
  });
  win.once('ready-to-show', () => win?.show());
  loadAppEntry(win);
}

ipcMain.handle(
  'da:api-request',
  async (
    event,
    req: {
      requestId: string;
      url: string;
      method: string;
      headers: Record<string, string>;
      bodyText?: string;
      bodyBytes?: Uint8Array;
      timeoutMs?: number;
    }
  ) => {
    assertTrustedSender(event);
    const safeUrl = validateRemoteUrl(req.url);
    const method = String(req.method || 'GET').toUpperCase();
    if (!ALLOWED_METHODS.has(method)) {
      throw new Error('Недопустимый HTTP-метод.');
    }
    const controller = new AbortController();
    const reqId = typeof req.requestId === 'string' && req.requestId ? req.requestId : `${Date.now()}`;
    activeApiRequests.set(reqId, controller);
    const timeoutMs =
      typeof req.timeoutMs === 'number' && Number.isFinite(req.timeoutMs) && req.timeoutMs > 0
        ? Math.min(req.timeoutMs, 300000)
        : 30000;
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, timeoutMs);

    try {
      const headers: Record<string, string> = {};
      if (req.headers && typeof req.headers === 'object') {
        for (const [k, v] of Object.entries(req.headers)) {
          if (typeof v === 'string') headers[k] = v;
        }
      }
      const body =
        req.bodyBytes instanceof Uint8Array
          ? Buffer.from(req.bodyBytes)
          : typeof req.bodyText === 'string'
            ? req.bodyText
            : undefined;
      const response = await fetch(safeUrl, {
        method,
        headers,
        body,
        redirect: 'error',
        signal: controller.signal
      });
      const outHeaders: Record<string, string> = {};
      response.headers.forEach((value, key) => {
        outHeaders[key.toLowerCase()] = value;
      });
      const bodyText = response.status === 204 ? '' : await response.text();
      return { status: response.status, headers: outHeaders, bodyText };
    } catch (error) {
      if (timedOut) {
        const err = new Error('Превышено время ожидания ответа сервера.');
        err.name = 'TimeoutError';
        throw err;
      }
      if (controller.signal.aborted) {
        const err = new Error('Передача приостановлена или отменена.');
        err.name = 'AbortError';
        throw err;
      }
      throw error;
    } finally {
      clearTimeout(timer);
      activeApiRequests.delete(reqId);
    }
  }
);

ipcMain.handle('da:api-abort', async (event, requestId: string) => {
  assertTrustedSender(event);
  const ctrl = activeApiRequests.get(requestId);
  if (ctrl) {
    ctrl.abort();
    activeApiRequests.delete(requestId);
  }
  return true;
});

ipcMain.handle('da:select-files', async (event) => {
  assertTrustedSender(event);
  const result = await dialog.showOpenDialog({
    properties: ['openFile', 'multiSelections'],
    title: 'Выберите материалы'
  });
  if (result.canceled) return [];
  const items: Array<{ path: string; name: string; size: number; mtimeMs: number }> = [];
  for (const filePath of result.filePaths) {
    try {
      const real = canonicalExistingFile(filePath);
      allowedReadPaths.add(real);
      const stats = statSync(real);
      items.push({ path: real, name: basename(real), size: stats.size, mtimeMs: stats.mtimeMs });
    } catch {}
  }
  return items;
});

ipcMain.handle('da:register-dropped-files', async (event, filePaths: string[]) => {
  assertTrustedSender(event);
  if (!Array.isArray(filePaths)) return [];
  const userDataDir = realpathSync(resolve(app.getPath('userData')));
  const dlDir = downloadsRoot();
  const items: Array<{ path: string; name: string; size: number; mtimeMs: number }> = [];
  for (const rawPath of filePaths) {
    try {
      const real = canonicalExistingFile(rawPath);
      if (isInsideDir(userDataDir, real) && !isInsideDir(dlDir, real)) continue;
      if (real === sessionFilePath() || hasHiddenPathSegment(real)) continue;
      allowedReadPaths.add(real);
      const stats = statSync(real);
      items.push({ path: real, name: basename(real), size: stats.size, mtimeMs: stats.mtimeMs });
    } catch {}
  }
  return items;
});

ipcMain.handle('da:hash-file', async (event, filePath: string) => {
  assertTrustedSender(event);
  const resolved = validateAllowedReadPath(filePath);
  const stats = statSync(resolved);
  const sha256 = await hashFileStream(resolved);
  return { sha256, size: stats.size };
});

ipcMain.handle('da:read-chunk', async (event, filePath: string, offset: number, length: number) => {
  assertTrustedSender(event);
  const resolved = validateAllowedReadPath(filePath);
  if (!Number.isInteger(offset) || offset < 0 || !Number.isInteger(length) || length <= 0 || length > 8388608) {
    throw new Error('Некорректные параметры блока чтения.');
  }
  const handle = await open(resolved, 'r');
  try {
    const buffer = Buffer.allocUnsafe(length);
    const { bytesRead } = await handle.read(buffer, 0, length, offset);
    return new Uint8Array(buffer.buffer, buffer.byteOffset, bytesRead);
  } finally {
    await handle.close();
  }
});

ipcMain.handle(
  'da:download-file',
  async (
    event,
    req: {
      url: string;
      token: string | null;
      fileId: string;
      versionNumber: number;
      fileName: string;
      expectedSize?: number;
      expectedSha256?: string;
    }
  ) => {
    assertTrustedSender(event);
    const safeUrl = validateRemoteUrl(req.url);
    const safeId = String(req.fileId).replace(/[^a-zA-Z0-9_-]/g, '');
    if (!safeId) throw new Error('Некорректный идентификатор файла.');
    if (!Number.isInteger(req.versionNumber) || req.versionNumber < 1) {
      throw new Error('Некорректный номер версии файла.');
    }
    const rootDir = downloadsRoot();
    const dir = resolve(join(rootDir, safeId));
    if (!isInsideDir(rootDir, dir)) throw new Error('Недопустимый каталог загрузки.');
    mkdirSync(dir, { recursive: true });
    const target = resolve(join(dir, `v${req.versionNumber}_${sanitizeName(req.fileName)}`));
    if (!isInsideDir(dir, target)) throw new Error('Недопустимый путь сохранения файла.');

    const result = await downloadFileWithVerify({
      url: safeUrl,
      token: req.token,
      target,
      expectedSize: req.expectedSize,
      expectedSha256: req.expectedSha256,
      maxDownloadBytes: MAX_DOWNLOAD_BYTES,
      idleTimeoutMs: DOWNLOAD_IDLE_TIMEOUT_MS,
      maxRetries: DOWNLOAD_MAX_RETRIES
    });
    allowedReadPaths.add(result.path);
    allowedOpenPaths.add(result.path);
    return result;
  }
);

ipcMain.handle('da:clear-downloads', async (event) => {
  assertTrustedSender(event);
  const rootDir = downloadsRoot();
  for (const p of Array.from(allowedOpenPaths)) {
    allowedOpenPaths.delete(p);
    allowedReadPaths.delete(p);
  }
  try {
    rmSync(rootDir, { recursive: true, force: true });
    mkdirSync(rootDir, { recursive: true });
  } catch {}
  return true;
});

ipcMain.handle('da:open-file', async (event, filePath: string) => {
  assertTrustedSender(event);
  const resolved = validateAllowedOpenPath(filePath);
  if (BLOCKED_OPEN_EXTS.has(extname(resolved).toLowerCase())) {
    throw new Error('Запуск исполняемых файлов из приложения запрещён.');
  }
  const error = await shell.openPath(resolved);
  if (error) throw new Error(error);
  return true;
});

ipcMain.handle('da:reveal-file', async (event, filePath: string) => {
  assertTrustedSender(event);
  const resolved = validateAllowedOpenPath(filePath);
  shell.showItemInFolder(resolved);
  return true;
});

ipcMain.handle('da:stat-file', async (event, filePath: string) => {
  assertTrustedSender(event);
  const resolved = validateAllowedReadPath(filePath);
  const stats = statSync(resolved);
  return { size: stats.size, mtimeMs: stats.mtimeMs };
});

ipcMain.handle('da:session-save', async (event, token: string) => {
  assertTrustedSender(event);
  if (typeof token !== 'string' || !token) throw new Error('Некорректный токен сессии.');
  const target = sessionFilePath();
  if (!safeStorage.isEncryptionAvailable()) {
    if (existsSync(target)) unlinkSync(target);
    return false;
  }
  writeFileSync(target, safeStorage.encryptString(token), { mode: 0o600 });
  return true;
});

ipcMain.handle('da:session-load', async (event) => {
  assertTrustedSender(event);
  const target = sessionFilePath();
  if (!safeStorage.isEncryptionAvailable() || !existsSync(target)) return null;
  try {
    return safeStorage.decryptString(readFileSync(target));
  } catch {
    return null;
  }
});

ipcMain.handle('da:session-clear', async (event) => {
  assertTrustedSender(event);
  const target = sessionFilePath();
  if (existsSync(target)) unlinkSync(target);
  return true;
});

app.whenReady().then(() => {
  createWindow();
  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});
