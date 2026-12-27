import { Children, type ReactNode } from 'react';

/** Let the rendered buttons determine the size, even when a sibling loses access. */
export function ExperiencePhotoGroup({ children, more }: { children: ReactNode; more?: ReactNode }) {
  if (!more && !Children.count(children)) return null;
  return (
    <div className="space-y-1">
      <div className="flex max-w-full items-start gap-2 py-1 empty:hidden [&>button]:min-w-0 [&>button]:max-w-[208px] [&>button:only-child]:max-w-[240px] [&>button:only-child_img]:max-h-[180px]">
        {children}
      </div>
      {more}
    </div>
  );
}
