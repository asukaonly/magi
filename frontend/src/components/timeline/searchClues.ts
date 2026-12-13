/// <reference lib="es2022.intl" />

/** Offer literal excerpts only. Choosing a clue launches a fresh authorized search. */
export function searchClues(text: string, locale: string): string[] {
  const terms = new Set<string>();
  const add = (value: string) => {
    if (value !== text && value.length >= 2 && value.length <= 60) terms.add(value);
  };
  // Keep multiword names together as well as offering individual words.
  for (const phrase of text.matchAll(/[\p{Script=Latin}\d]+(?:[ '-]+[\p{Script=Latin}\d]+)+/gu)) {
    add(phrase[0]);
  }
  for (const segment of new Intl.Segmenter(locale, {granularity:'word'}).segment(text)) {
    if (segment.isWordLike) add(segment.segment);
  }
  return Array.from(terms).slice(0, 10);
}
