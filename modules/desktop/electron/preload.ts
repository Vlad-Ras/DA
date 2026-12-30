import { contextBridge, ipcRenderer, webUtils } from 'electron';

contextBridge.exposeInMainWorld('daDesktop', {
  apiRequest: (req: {
    requestId: string;
    url: string;
    method: string;
    headers: Record<string, string>;
    bodyText?: string;
    bodyBytes?: Uint8Array;
    timeoutMs?: number;
  }) => ipcRenderer.invoke('da:api-request', req),
  apiAbort: (requestId: string) => ipcRenderer.invoke('da:api-abort', requestId),
  selectFiles: () => ipcRenderer.invoke('da:select-files'),
  registerDroppedFiles: (files: File[]) => {
    const paths: string[] = [];
    for (const f of files) {
      if (f instanceof File) {
        const p = webUtils.getPathForFile(f);
        if (p) paths.push(p);
      }
    }
    return ipcRenderer.invoke('da:register-dropped-files', paths);
  },
  hashFile: (filePath: string) => ipcRenderer.invoke('da:hash-file', filePath),
  readChunk: (filePath: string, offset: number, length: number) => ipcRenderer.invoke('da:read-chunk', filePath, offset, length),
  downloadFile: (req: {
    url: string;
    token: string | null;
    fileId: string;
    versionNumber: number;
    fileName: string;
    expectedSize?: number;
    expectedSha256?: string;
  }) => ipcRenderer.invoke('da:download-file', req),
  clearDownloads: () => ipcRenderer.invoke('da:clear-downloads'),
  openFile: (filePath: string) => ipcRenderer.invoke('da:open-file', filePath),
  revealFile: (filePath: string) => ipcRenderer.invoke('da:reveal-file', filePath),
  statFile: (filePath: string) => ipcRenderer.invoke('da:stat-file', filePath),
  saveSession: (token: string) => ipcRenderer.invoke('da:session-save', token),
  loadSession: () => ipcRenderer.invoke('da:session-load'),
  clearSession: () => ipcRenderer.invoke('da:session-clear')
});
