interface LocalFileInfo {
  path: string;
  name: string;
  size: number;
  mtimeMs: number;
}

interface DaDesktopBridge {
  selectFiles(): Promise<LocalFileInfo[]>;
  hashFile(filePath: string): Promise<{ sha256: string; size: number }>;
  readChunk(filePath: string, offset: number, length: number): Promise<Uint8Array>;
  saveDownload(fileId: string, versionNumber: number, fileName: string, data: Uint8Array): Promise<string>;
  openFile(filePath: string): Promise<boolean>;
  revealFile(filePath: string): Promise<boolean>;
  statFile(filePath: string): Promise<{ size: number; mtimeMs: number }>;
  saveSession(token: string): Promise<boolean>;
  loadSession(): Promise<string | null>;
  clearSession(): Promise<boolean>;
}

interface Window {
  daDesktop?: DaDesktopBridge;
}
