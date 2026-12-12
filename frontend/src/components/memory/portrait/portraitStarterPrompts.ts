export const PORTRAIT_STARTERS = [
  { group: 'projects', prompt: 'projects' },
  { group: 'preferences', prompt: 'preferences' },
  { group: 'work_style', prompt: 'workStyle' },
] as const;

export interface PortraitPrefillRequest {
  id: number;
  text?: string;
}
