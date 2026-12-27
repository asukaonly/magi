import { forwardRef, type ComponentPropsWithoutRef, type ReactNode } from 'react';
import { ChevronRight } from 'lucide-react';
import { cn } from '@/lib/utils';

interface HeadingProps {
  title: ReactNode;
  meta?: ReactNode;
  cover?: ReactNode;
}

/** Navigation stays with the caller. Only links can contain a heading. */
export function ExperienceListItem({ title, meta, cover, summary, heading }: HeadingProps & {
  summary?: ReactNode;
  heading?: boolean;
}) {
  const Row = heading ? 'div' : 'span';
  const Title = heading ? 'h2' : 'span';
  return (
    <Row className="flex w-full min-w-0 items-center gap-3 text-left font-normal whitespace-normal sm:gap-4">
      {cover}
      <Row className="min-w-0 flex-1 space-y-1.5">
        <Title className="block font-editorial text-lg font-semibold wrap-anywhere text-foreground">{title}</Title>
        {summary && <Row className="line-clamp-2 text-sm text-balance wrap-anywhere text-muted-foreground">{summary}</Row>}
        {meta && <Row className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">{meta}</Row>}
      </Row>
      <ChevronRight className="size-4 shrink-0 text-muted-foreground" aria-hidden />
    </Row>
  );
}

export function ExperienceReader({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn('mx-auto w-full max-w-[800px]', className)}>{children}</div>;
}

export function ExperienceHeader({ title, cover, meta, children }: HeadingProps & { children?: ReactNode }) {
  return (
    <header className="flex items-start gap-4 sm:items-center sm:gap-6" data-testid="experience-cover-hero">
      <div className="min-w-0 flex-1">
        <h1 className="font-editorial text-2xl leading-tight font-semibold wrap-anywhere sm:text-3xl">{title}</h1>
        {meta && <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted-foreground">{meta}</div>}
        {children}
      </div>
      {cover}
    </header>
  );
}

type ChapterProps = Omit<ComponentPropsWithoutRef<'section'>, 'title'> & {
  title?: ReactNode;
  number?: number;
  meta?: ReactNode;
  actions?: ReactNode;
  summary?: ReactNode;
  photos?: ReactNode;
};

export const ExperienceChapter = forwardRef<HTMLElement, ChapterProps>(function ExperienceChapter({
  title, number, meta, actions, summary, photos, children, className, ...section
}, ref) {
  return (
    <section {...section} ref={ref} className={cn('space-y-2 py-5', className)}>
      {(title || meta || actions) && (
        <header className="flex flex-wrap items-center gap-x-3 gap-y-1">
          {number !== undefined && <span className="text-sm text-primary tabular-nums">{String(number).padStart(2, '0')}</span>}
          {title && <h2 className="font-editorial text-lg font-semibold wrap-anywhere">{title}</h2>}
          {meta && <div className="text-xs text-muted-foreground">{meta}</div>}
          {actions}
        </header>
      )}
      {summary && <p className="text-sm leading-7 whitespace-pre-wrap wrap-anywhere">{summary}</p>}
      {photos}
      {children}
    </section>
  );
});
