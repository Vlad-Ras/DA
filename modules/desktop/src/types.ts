export type Section = 'orders' | 'files' | 'incoming' | 'journal' | 'settings';
export type Visibility = 'internal' | 'external';
export type MaterialSource = 'local' | 'email' | 'messenger' | 'usb' | 'shared_folder';
export type ParticipantKind = 'employee' | 'client' | 'partner';
export type TransferState = 'queued' | 'uploading' | 'paused' | 'error' | 'done';
export type OrderState = 'draft' | 'active' | 'paused' | 'completed' | 'delivered' | 'cancelled';
export type StageState = 'pending' | 'ready' | 'in_progress' | 'completed' | 'skipped';
export type OrderTransitionAction =
  | 'start'
  | 'pause'
  | 'resume'
  | 'complete'
  | 'deliver'
  | 'cancel'
  | 'reopen'
  | 'block'
  | 'unblock';
export type StageTransitionAction = 'start' | 'complete' | 'skip' | 'rework';

export interface WorkflowStage {
  id: string;
  name: string;
  externalStatus: string;
  position: number;
  required?: boolean;
  readiness?: Array<'manual' | 'materials' | 'approvals'>;
  dependsOnPositions?: number[];
  approvalMode?: 'none' | 'employee' | 'client' | 'both' | null;
}

export interface OrderStage extends WorkflowStage {
  state: StageState;
  assigneeId: string | null;
  accepted: boolean;
  deadline: string | null;
  deadlineDate: string | null;
  overdue: boolean;
  needsReview: boolean;
}

export interface StageInput {
  id?: string;
  name: string;
  externalStatus: string;
  position: number;
  required?: boolean;
  readiness?: Array<'manual' | 'materials' | 'approvals'>;
  dependsOnPositions?: number[];
  approvalMode?: 'none' | 'employee' | 'client' | 'both' | null;
}

export interface Workflow {
  id: string;
  name: string;
  archived: boolean;
  stages: WorkflowStage[];
}

export interface WorkflowVersion {
  id: string;
  workflowId: string;
  version: number;
  draftRevision: number;
  name: string;
  publishedAt: string;
  publishedBy: string;
  stages: WorkflowStage[];
}

export interface Order {
  id: string;
  number: string;
  title: string;
  description?: string;
  clientId: string | null;
  partnerIds: string[];
  assigneeIds: string[];
  source?: string;
  deadline: string | null;
  deadlineDate?: string | null;
  workflowId: string | null;
  workflowVersionId?: string | null;
  createdAt: string;
  updatedAt: string;
  archived: boolean;
  externalStatus: string;
  currentStageId: string | null;
  state: OrderState;
  blocked?: boolean;
  overdue?: boolean;
}

export interface OrderInput {
  title: string;
  clientId?: string | null;
  description?: string;
  deadline?: string | null;
  deadlineDate?: string | null;
  source?: string;
  partnerIds?: string[];
  assigneeIds?: string[];
  confirmRequired?: boolean;
}

export interface OrderPatch {
  title?: string;
  description?: string;
  source?: string;
  deadline?: string | null;
  deadlineDate?: string | null;
  confirmRequired?: boolean;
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
  actorId: string;
  createdAt: string;
  action?: string;
  reason?: string;
  stageId?: string;
  stageName?: string;
  fromStageName?: string | null;
  toExternalStatus?: string;
  stageChanges?: Array<{ stageId: string; stageName: string }>;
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

export type DocumentCategory = 'initial' | 'working' | 'partner' | 'final' | 'other';
export type DocumentApprovalMode = 'none' | 'employee' | 'client' | 'both';
export type DocumentAudience = 'internal' | 'client' | 'partner';

export interface DocumentLink {
  id: string;
  fileId: string;
  versionId: string;
  stageId?: string | null;
  category: DocumentCategory;
  group?: string | null;
  required: boolean;
  audiences?: DocumentAudience[];
  approvalMode: DocumentApprovalMode;
  state: 'pending' | 'active' | 'retired' | 'cancelled';
  name: string | null;
  size: number | null;
  sha256: string | null;
  revision: number;
}

export interface DocumentLinkInput {
  fileId: string;
  versionId: string;
  stageId?: string | null;
  category: DocumentCategory;
  required?: boolean;
  audiences: DocumentAudience[];
  approvalMode?: DocumentApprovalMode;
}

export interface DocumentApproval {
  id: string;
  role: 'employee' | 'client';
  actorId: string;
  decision: 'approved' | 'rejected';
  reason?: string | null;
  createdAt: string;
}

export interface DocumentApprovals {
  satisfied: boolean;
  data: DocumentApproval[];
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
  createKey: string;
  completeKey: string;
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
