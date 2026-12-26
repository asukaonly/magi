import { cast } from '../../../../demo-content/cheng/manifest.json';
export { default as demoAvatar } from '../../../../backend/personalities/avatar/seven.svg';

// Available before a visit starts, and after its private service has stopped.
export const demoCast = cast;

export function isDemoCompanion(slug: string): boolean {
  return slug === cast.zh.seed;
}
