import { contextBridge, ipcRenderer } from 'electron';

contextBridge.exposeInMainWorld('daDesktop', {
  selectFiles: () => ipcRenderer.invoke('da:select-files'),
  hashFile: (filePath: string) => ipcRenderer.invoke('da:hash-file', filePath),
  readChunk: (filePath: string, offset: number, length: number) => ipcRenderer.invoke('da:read-chunk', filePath, offset, length),
  saveDownload: (fileId: string, versionNumber: number, fileName: string, data: Uint8Array) =>
    ipcRenderer.invoke('da:save-download', fileId, versionNumber, fileName, data),
  openFile: (filePath: string) => ipcRenderer.invoke('da:open-file', filePath),
  revealFile: (filePath: string) => ipcRenderer.invoke('da:reveal-file', filePath),
  statFile: (filePath: string) => ipcRenderer.invoke('da:stat-file', filePath),
  saveSession: (token: string) => ipcRenderer.invoke('da:session-save', token),
  loadSession: () => ipcRenderer.invoke('da:session-load'),
  clearSession: () => ipcRenderer.invoke('da:session-clear')
});
