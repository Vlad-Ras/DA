interface LocalFileInfo {
  path: string;
  name: string;
  size: number;
  mtimeMs: number;
}

interface DownloadFileRequest {
  url: string;
  token: string | null;
  fileId: string;
  versionNumber: number;
  fileName: string;
  expectedSha256?: string;
}

interface DaDesktopBridge {
  selectFiles(): Promise<LocalFileInfo[]>;
  registerDroppedFiles(files: File[]): Promise<LocalFileInfo[]>;
  hashFile(filePath: string): Promise<{ sha256: string; size: number }>;
  readChunk(filePath: string, offset: number, length: number): Promise<Uint8Array>;
  downloadFile(req: DownloadFileRequest): Promise<{ path: string; size: number }>;
  clearDownloads(): Promise<boolean>;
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
