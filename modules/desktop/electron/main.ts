import { app, BrowserWindow, dialog, ipcMain, Menu, safeStorage, shell } from 'electron';
import { createHash } from 'node:crypto';
import { createReadStream, existsSync, mkdirSync, readFileSync, statSync, unlinkSync, writeFileSync } from 'node:fs';
import { open } from 'node:fs/promises';
import { basename, join, resolve } from 'node:path';

let win: BrowserWindow | null = null;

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
  if (process.env.VITE_DEV_SERVER_URL) {
    void win.loadURL(process.env.VITE_DEV_SERVER_URL);
  } else {
    void win.loadFile(join(__dirname, '../dist/index.html'));
  }
}

function validateFilePath(filePath: string): string {
  if (typeof filePath !== 'string' || !filePath.trim() || filePath.length > 4096) {
    throw new Error('Некорректный путь к файлу.');
  }
  return resolve(filePath);
}

function sanitizeName(name: string): string {
  return basename(name).replace(/[<>:"/\\|?*\x00-\x1F]/g, '_') || 'file';
}

function sessionFilePath(): string {
  return join(app.getPath('userData'), 'session.bin');
}

ipcMain.handle('da:select-files', async () => {
  const result = await dialog.showOpenDialog({
    properties: ['openFile', 'multiSelections'],
    title: 'Выберите материалы'
  });
  if (result.canceled) return [];
  return result.filePaths.map((filePath) => {
    const stats = statSync(filePath);
    return {
      path: filePath,
      name: basename(filePath),
      size: stats.size,
      mtimeMs: stats.mtimeMs
    };
  });
});

ipcMain.handle('da:hash-file', async (_event, filePath: string) => {
  const resolved = validateFilePath(filePath);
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

ipcMain.handle('da:read-chunk', async (_event, filePath: string, offset: number, length: number) => {
  const resolved = validateFilePath(filePath);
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

ipcMain.handle('da:save-download', async (_event, fileId: string, versionNumber: number, fileName: string, data: Uint8Array) => {
  const safeId = String(fileId).replace(/[^a-zA-Z0-9_-]/g, '');
  const dir = join(app.getPath('userData'), 'downloads', safeId);
  mkdirSync(dir, { recursive: true });
  const target = join(dir, `v${versionNumber}_${sanitizeName(fileName)}`);
  writeFileSync(target, Buffer.from(data));
  return target;
});

ipcMain.handle('da:open-file', async (_event, filePath: string) => {
  const resolved = validateFilePath(filePath);
  const error = await shell.openPath(resolved);
  if (error) throw new Error(error);
  return true;
});

ipcMain.handle('da:reveal-file', async (_event, filePath: string) => {
  const resolved = validateFilePath(filePath);
  shell.showItemInFolder(resolved);
  return true;
});

ipcMain.handle('da:stat-file', async (_event, filePath: string) => {
  const resolved = validateFilePath(filePath);
  const stats = statSync(resolved);
  return { size: stats.size, mtimeMs: stats.mtimeMs };
});

ipcMain.handle('da:session-save', async (_event, token: string) => {
  const target = sessionFilePath();
  if (safeStorage.isEncryptionAvailable()) {
    writeFileSync(target, safeStorage.encryptString(token));
  } else {
    writeFileSync(target, Buffer.from(token, 'utf8'));
  }
  return true;
});

ipcMain.handle('da:session-load', async () => {
  const target = sessionFilePath();
  if (!existsSync(target)) return null;
  const raw = readFileSync(target);
  if (safeStorage.isEncryptionAvailable()) {
    try {
      return safeStorage.decryptString(raw);
    } catch {
      return null;
    }
  }
  return raw.toString('utf8');
});

ipcMain.handle('da:session-clear', async () => {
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
