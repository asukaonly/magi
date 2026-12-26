import type { PreviewTurn, TrialAnswer } from '@/api/modules/chatPreview';
import type { PersonalityConfig } from '@/api/modules/personas';
import type { DraftCheckpoint } from '../authoring/useDraftUndo';

export interface TrialVersion {
  draft: DraftCheckpoint;
  answer: TrialAnswer;
}

export interface TrialRound {
  question: string;
  versions: TrialVersion[];
  selected: number;
}

export function currentReply(turn: TrialRound) {
  return turn.versions[turn.selected];
}

export function matches(left: PersonalityConfig, right: PersonalityConfig) {
  return left === right || JSON.stringify(left) === JSON.stringify(right);
}

export function answerContent(answer: TrialAnswer) {
  return answer.reaction ?? answer.bubbles.join('\n');
}

/** Keep complete pairs and only the chosen reply. A silent turn has no assistant text. */
export function trialHistory(rounds: TrialRound[]): PreviewTurn[] {
  return rounds.slice(-10).flatMap(turn => {
    const user: PreviewTurn = { role: 'user', content: turn.question };
    const content = answerContent(currentReply(turn).answer);
    return content ? [user, { role: 'assistant' as const, content }] : [user];
  });
}

export function appendRound(rounds: TrialRound[], question: string, version: TrialVersion): TrialRound[] {
  // Retain the exact prefix for retrying the latest question plus the question itself.
  return [...rounds.slice(-10).map(turn => ({
    question: turn.question, versions: [currentReply(turn)], selected: 0,
  })), { question, versions: [version], selected: 0 }];
}

export function updateRound(rounds: TrialRound[], version: TrialVersion, compareSaved: boolean): TrialRound[] {
  const last = rounds[rounds.length - 1];
  if (!last) return rounds;
  const versions = compareSaved ? [version, ...last.versions] : [...last.versions, version];
  const selected = compareSaved ? last.selected + 1 : versions.length - 1;
  return [...rounds.slice(0, -1), { ...last, versions, selected }];
}
