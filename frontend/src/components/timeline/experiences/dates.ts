export function experienceDates(start: number, end: number, language: string) {
  return formatExperienceDates(new Date(start * 1000), new Date(end * 1000), language);
}

export function formatExperienceDates(first: Date, last: Date, language: string) {
  const currentYear = new Date().getFullYear();
  const formatter = new Intl.DateTimeFormat(language, {
    year: first.getFullYear() === currentYear && last.getFullYear() === currentYear ? undefined : 'numeric',
    month: 'short', day: 'numeric',
  });
  const from = formatter.format(first);
  const through = formatter.format(last);
  return from === through ? from : [from, through].join(' – ');
}
