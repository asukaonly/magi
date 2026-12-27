import { useId, useState, type ReactNode } from 'react';
import { ChevronDown } from 'lucide-react';
import { Button } from '@/components/ui/button';
import type { ReadingPosition } from './useReadingPosition';

/** Restore a disclosure along with the reading position when returning from a record. */
export function DemoDisclosure({ name, label, position, children }: {
  name: string;
  label: string;
  position?: ReadingPosition;
  children: ReactNode;
}) {
  const id = useId();
  const [expanded, setExpanded] = useState(() => !!position?.expandedDetails?.[name]);
  return (
    <div>
      <Button size="xs" variant="ghost" className="-ml-2 text-muted-foreground"
        data-reader-anchor={`toggle-${name}`} aria-expanded={expanded} aria-controls={id}
        onClick={() => {
          if (position) position.expandedDetails = { ...position.expandedDetails, [name]: !expanded };
          setExpanded(!expanded);
        }}>
        {label}
        <ChevronDown className={expanded ? 'size-3.5 rotate-180' : 'size-3.5'} aria-hidden />
      </Button>
      <div id={id} hidden={!expanded}>{expanded && children}</div>
    </div>
  );
}
