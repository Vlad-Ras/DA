export type Section = 'orders' | 'files' | 'incoming' | 'journal' | 'settings';
export type Visibility = 'internal' | 'external';
export type MaterialSource = 'local' | 'email' | 'messenger' | 'usb' | 'shared_folder';
export type ParticipantKind = 'employee' | 'client' | 'partner';
export type TransferState = 'queued' | 'uploading' | 'paused' | 'error' | 'done';

export interface WorkflowStage {
  id: string;
  name: string;
  externalStatus: string;
  position: number;
}

export interface StageInput {
  id?: string;
  name: string;
  externalStatus: string;
  position: number;
}

export interface Workflow {
  id: string;
  name: string;
  archived: boolean;
  stages: WorkflowStage[];
}

export interface Order {
  id: string;
  number: string;
  title: string;
  description?: string;
  clientId: string;
  partnerIds: string[];
  assigneeIds: string[];
  source?: string;
  deadline: string | null;
  workflowId: string;
  createdAt: string;
  updatedAt: string;
  archived: boolean;
  externalStatus: string;
  currentStageId: string | null;
}

export interface OrderInput {
  number?: string;
  title: string;
  clientId: string;
  workflowId: string;
  description?: string;
  deadline?: string | null;
  source?: string;
  partnerIds?: string[];
  assigneeIds?: string[];
}

export interface OrderPatch {
  number?: string;
  title?: string;
  description?: string;
  clientId?: string;
  partnerIds?: string[];
  assigneeIds?: string[];
  source?: string;
  deadline?: string | null;
  workflowId?: string;
}

export interface CommentItem {
  id: string;
  text: string;
  visibility: Visibility;
  authorId: string;
  createdAt: string;
}

export interface HistoryItem {
  id: string;
  fromStageId: string | null;
  toStageId: string;
  actorId: string;
  createdAt: string;
  stageName: string;
  fromStageName: string | null;
  fromExternalStatus: string | null;
  toExternalStatus: string;
}

export interface Participant {
  userId: string;
  kind: ParticipantKind;
}

export interface Page<T> {
  data: T[];
  totalItems: number;
  page: number;
  pageSize: number;
}

export interface ApiUser {
  id: string;
  login: string;
  displayName: string;
  roleIds: string[];
  enabled: boolean;
  kind: string;
}

export interface Session {
  accessToken: string;
  expiresAt: string;
  user: ApiUser;
  permissions: string[];
}

export interface FileVersion {
  id: string;
  fileId: string;
  number: number;
  name: string;
  mediaType: string | null;
  size: number;
  sha256: string;
  authorId: string | null;
  createdAt: string;
  source: MaterialSource;
  visibility: Visibility;
}

export interface ApiFile {
  id: string;
  orderId: string | null;
  deleted: boolean;
  currentVersion: FileVersion;
}

export interface UploadSession {
  id: string;
  offset: number;
  size: number;
  state: 'pending' | 'complete' | 'cancelled' | 'failed';
  fileId: string | null;
  versionId: string | null;
  maxChunkSize: number;
  expiresAt: string;
}

export interface IntakeItem {
  id: string;
  fileId: string;
  source: MaterialSource;
  receivedAt: string;
  orderId: string | null;
}

export interface AuditItem {
  id: string;
  createdAt: string;
  objectType: string;
  objectId: string | null;
  action: string;
  result: string;
  service: string;
  actorId: string | null;
  eventId: string;
}

export interface ResourceWithMeta<T> {
  data: T;
  etag: string | null;
}

export interface TransferItem {
  id: string;
  uploadId: string | null;
  name: string;
  size: number;
  uploaded: number;
  state: TransferState;
  error?: string;
  orderId: string | null;
  fileId: string | null;
  visibility: Visibility;
  source: MaterialSource;
  localPath?: string;
  browserFile?: File;
}

export interface LocalOpenedFile {
  fileId: string;
  versionId: string;
  versionNumber: number;
  name: string;
  localPath: string;
  orderId: string | null;
  visibility: Visibility;
  initialMtimeMs: number;
}
