import { cast } from '../../../../demo-content/cheng/manifest.json';
import chineseAvatar from '../../../../backend/personalities/avatar/seven.svg';
import englishAvatar from '../../../../backend/personalities/avatar/jinx.svg';

// Available before a visit starts, and after its private service has stopped.
export const demoCast = cast;

export function isDemoCompanion(slug: string): boolean {
  return slug === cast.zh.seed || slug === cast.en.seed;
}

export function demoAvatar(language: string): string {
  return language.startsWith('zh') ? chineseAvatar : englishAvatar;
}
