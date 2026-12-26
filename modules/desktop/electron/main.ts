import { app, BrowserWindow, dialog, ipcMain, Menu, safeStorage, shell, type IpcMainInvokeEvent } from 'electron';
import { createHash } from 'node:crypto';
import {
  createReadStream,
  createWriteStream,
  existsSync,
  lstatSync,
  mkdirSync,
  readFileSync,
  realpathSync,
  renameSync,
  rmSync,
  statSync,
  unlinkSync,
  writeFileSync
} from 'node:fs';
import { open } from 'node:fs/promises';
import { basename, extname, isAbsolute, join, relative, resolve, sep } from 'node:path';
import { Readable, Transform } from 'node:stream';
import { pipeline } from 'node:stream/promises';

const MAX_DOWNLOAD_BYTES = 5 * 1024 * 1024 * 1024;
let win: BrowserWindow | null = null;
let reloadAttempts = 0;
const allowedReadPaths = new Set<string>();
const allowedOpenPaths = new Set<string>();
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

function validateDownloadUrl(rawUrl: string): string {
  let parsed: URL;
  try {
    parsed = new URL(rawUrl);
  } catch {
    throw new Error('Некорректный адрес загрузки файла.');
  }
  if (parsed.protocol === 'https:') return parsed.toString();
  if (parsed.protocol === 'http:' && isLocalHostname(parsed.hostname)) return parsed.toString();
  throw new Error('Для удалённого сервера требуется защищённое соединение HTTPS.');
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
  return basename(name).replace(/[<>:"/\\|?*\x00-\x1F]/g, '_') || 'file';
}

function sessionFilePath(): string {
  return resolve(join(app.getPath('userData'), 'session.bin'));
}

function isAllowedNavigation(targetUrl: string): boolean {
  const devUrl = process.env.VITE_DEV_SERVER_URL;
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
  if (process.env.VITE_DEV_SERVER_URL) {
    void target.loadURL(process.env.VITE_DEV_SERVER_URL);
  } else {
    void target.loadFile(join(__dirname, '../dist/index.html'));
  }
}

function createWindow() {
  Menu.setApplicationMenu(null);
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
      devTools: false
    }
  });
  win.removeMenu();
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  win.webContents.on('will-navigate', (event, targetUrl) => {
    if (!isAllowedNavigation(targetUrl)) {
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
      (ctrlOrMeta && input.shift && (key === 'i' || key === 'j' || key === 'c')) ||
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
  const sha256 = await new Promise<string>((res, rej) => {
    const hash = createHash('sha256');
    const stream = createReadStream(resolved);
    stream.on('data', (chunk) => hash.update(chunk));
    stream.on('end', () => res(hash.digest('hex')));
    stream.on('error', rej);
  });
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
      expectedSha256?: string;
    }
  ) => {
    assertTrustedSender(event);
    const safeUrl = validateDownloadUrl(req.url);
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
    const tempTarget = `${target}.${Date.now()}.part`;

    const headers: Record<string, string> = { Accept: 'application/octet-stream' };
    if (req.token) headers.Authorization = `Bearer ${req.token}`;
    const response = await fetch(safeUrl, {
      headers,
      redirect: 'error',
      signal: AbortSignal.timeout(30000)
    });
    if (!response.ok || !response.body) {
      throw new Error(`Не удалось скачать файл: HTTP ${response.status}`);
    }

    const hash = createHash('sha256');
    let downloadedBytes = 0;
    const limiterAndHash = new Transform({
      transform(chunk, _encoding, callback) {
        downloadedBytes += chunk.length;
        if (downloadedBytes > MAX_DOWNLOAD_BYTES) {
          callback(new Error('Превышен максимальный допустимый размер скачиваемого файла (5 ГБ).'));
          return;
        }
        hash.update(chunk);
        callback(null, chunk);
      }
    });

    const nodeStream = Readable.fromWeb(response.body as unknown as import('node:stream/web').ReadableStream);
    const outStream = createWriteStream(tempTarget, { mode: 0o600 });
    try {
      await pipeline(nodeStream, limiterAndHash, outStream);
      const actualSha256 = hash.digest('hex');
      if (req.expectedSha256 && actualSha256 !== req.expectedSha256.toLowerCase()) {
        throw new Error('Контрольная сумма SHA-256 скачанного файла не совпадает. Файл повреждён.');
      }
      try {
        renameSync(tempTarget, target);
      } catch (renameErr) {
        const code = (renameErr as NodeJS.ErrnoException)?.code;
        if (code === 'EBUSY' || code === 'EPERM' || code === 'EACCES') {
          throw new Error('Файл открыт в другой программе. Закройте его в редакторе и повторите скачивание.');
        }
        throw renameErr;
      }
    } catch (error) {
      if (existsSync(tempTarget)) {
        try {
          unlinkSync(tempTarget);
        } catch {}
      }
      throw error;
    }

    const realTarget = realpathSync(target);
    const stats = statSync(realTarget);
    allowedReadPaths.add(realTarget);
    allowedOpenPaths.add(realTarget);
    return { path: realTarget, size: stats.size };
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
