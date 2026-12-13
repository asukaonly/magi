/** Only use beside a separate source label. Preserve the full original for assistive technology. */
export function RecordCaption({title, compact}: {title: string; compact?: string | null}) {
  if (!compact || title === compact || !title.trimEnd().endsWith(compact)) return <>{title}</>;
  return <span title={title}>
    <span aria-hidden="true">{compact}</span>
    <span className="sr-only">{title}</span>
  </span>;
}
