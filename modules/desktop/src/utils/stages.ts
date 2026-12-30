import type { StageInput, WorkflowStage } from '../types';

export type ReadinessKind = 'manual' | 'materials' | 'approvals';
export type ApprovalMode = 'none' | 'employee' | 'client' | 'both' | null;

export interface EditableStage {
  key: string;
  id?: string;
  name: string;
  externalStatus: string;
  required: boolean;
  readiness: ReadinessKind[];
  approvalMode: ApprovalMode;
  depKeys: string[];
}

export function toEditableStages(stages: WorkflowStage[]): EditableStage[] {
  const sorted = [...stages].sort((a, b) => a.position - b.position);
  const posToKey = new Map<number, string>();
  const keys = sorted.map((st, idx) => {
    const key = st.id || `stage-${idx}-${st.position}`;
    posToKey.set(st.position, key);
    return key;
  });
  return sorted.map((st, idx) => {
    const depKeys = Array.isArray(st.dependsOnPositions)
      ? st.dependsOnPositions
          .map((pos) => posToKey.get(pos))
          .filter((k): k is string => Boolean(k) && k !== keys[idx])
      : [];
    const readiness: ReadinessKind[] =
      Array.isArray(st.readiness) && st.readiness.length ? [...st.readiness] : ['manual'];
    return {
      key: keys[idx],
      id: st.id,
      name: st.name,
      externalStatus: st.externalStatus,
      required: st.required !== undefined ? st.required : true,
      readiness,
      approvalMode: st.approvalMode !== undefined ? st.approvalMode : 'none',
      depKeys: Array.from(new Set(depKeys))
    };
  });
}

export function createEmptyEditableStage(): EditableStage {
  return {
    key: crypto.randomUUID(),
    name: '',
    externalStatus: 'В работе',
    required: true,
    readiness: ['manual'],
    approvalMode: 'none',
    depKeys: []
  };
}

export function toStageInputs(stages: EditableStage[]): StageInput[] {
  const kept = stages.filter((s) => s.name.trim() && s.externalStatus.trim());
  const keyToPos = new Map<string, number>();
  kept.forEach((st, idx) => keyToPos.set(st.key, idx));
  return kept.map((st, idx) => {
    const dependsOnPositions = Array.from(
      new Set(
        st.depKeys
          .map((k) => keyToPos.get(k))
          .filter((pos): pos is number => pos !== undefined && pos !== idx)
      )
    ).sort((a, b) => a - b);
    const readiness: ReadinessKind[] = st.readiness.length ? Array.from(new Set(st.readiness)) : ['manual'];
    return {
      ...(st.id ? { id: st.id } : {}),
      name: st.name.trim(),
      externalStatus: st.externalStatus.trim(),
      position: idx,
      required: st.required,
      readiness,
      dependsOnPositions,
      ...(st.approvalMode !== undefined ? { approvalMode: st.approvalMode } : {})
    };
  });
}
