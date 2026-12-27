import { demoAvatar } from '@/runtime/demo/companion';

// A quiet desktop vignette. Keep the portrait identical to the conversation.
export function FirstEvening() {
  return <svg viewBox="0 0 448 212" fill="none" aria-hidden="true"
    className="mx-auto w-[min(26rem,76vw,70vh)] text-foreground/85" stroke="currentColor"
    strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <ellipse cx="224" cy="187" rx="202" ry="8" className="fill-foreground/5" stroke="none" />
    <path d="M9 182.5 Q205 181 438 182.5M29 189h43m318 0h22" strokeWidth="1.5" />
    <g>
      <path d="M111 54 68 18q-6-5-10 3L26 83l44 92h8L35 82l29-55 40 34Z" className="fill-background" />
      <path d="M52 182q1-10 13-10h18q10 0 12 10Z" className="fill-muted" />
      <circle cx="30" cy="83" r="6" className="fill-accent" /><circle cx="63" cy="22" r="4" className="fill-accent" />
      <path d="m135 49 34 8 145 125H78L99 85Z" stroke="none" className="fill-primary/[0.055]" />
      <circle cx="135" cy="64" r="12" className="fill-primary/35" strokeWidth="1.5" />
      <path d="M103 44q13-16 31-9l27 15-53 34-10-24q-2-10 5-16Z" className="fill-accent" />
      <path d="m117 89 3-5m32-17 7 5m-25 12 2 7" className="text-primary/70" />
    </g>
    <g>
      <path d="M151 171V79q0-8 9-8h141q8 0 8 8v92" className="fill-muted" strokeWidth="2.5" />
      <rect x="158" y="78" width="144" height="86" rx="3" className="fill-background" strokeWidth="1.35" />
      <image x="198" y="87" height="64" width="64" href={demoAvatar} stroke="none" />
      <path d="M132 171h196q-2 11-15 11H147q-13 0-15-11Z" className="fill-background" strokeWidth="2.5" />
      <path d="M215 171q1 4 5 4h20q5 0 5-4" strokeWidth="1.4" />
    </g>
    <g>
      <path d="M350 146v-8h55q6 0 6 9t-6 9h-60q-5 0-5 5t5 5h73q-2 8 0 16h-74q-12 0-12-13t12-13h6" className="fill-accent" />
      <path d="M410 156h6q-3 6 0 10h-71q-5 0-5-5t5-5ZM406 172h-65m-2 4h37" className="fill-background" strokeWidth="1.3" />
      <path d="M389 112q20-7 17 6-2 9-18 10m-31-20h34l-3 23q-1 7-7 7h-14q-6 0-7-7Z" className="fill-background" />
      <ellipse cx="374" cy="108" rx="17" ry="3" className="fill-primary/35" />
      <path d="M368 99c5-5-7-11 0-17m10 16c7-7-5-11 0-21" className="text-muted-foreground/60" strokeWidth="1.6" />
    </g>
  </svg>;
}
