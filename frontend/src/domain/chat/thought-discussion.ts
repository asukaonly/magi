import type { PersonaThought } from '@/api/modules/personaThoughts';

export function thoughtDiscussionDraft(
  intro: string, thought: Pick<PersonaThought, 'topic' | 'content'>,
): string {
  // Match the line boundaries used by the memory authorship reader.
  let quote = `${thought.topic}\n${thought.content}`.split('\r\n').join('\n');
  for (const separator of '\r\v\f\u001c\u001d\u001e\u0085\u2028\u2029') {
    quote = quote.split(separator).join('\n');
  }
  // A blank line ends the blockquote before the user's own reply.
  return `${intro}\n\n> ${quote.split('\n').join('\n> ')}\n\n`;
}
