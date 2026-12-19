const GROUP_GAP_SECONDS = 45 * 60;

interface PulseDay {
  start: number;
  end: number;
}

// Position ticks and samples on the same elapsed-time axis, including 23/25-hour days.
export function pulseDay(date?: string) {
  const day = date ? new Date(`${date}T00:00:00`) : new Date();
  if (!Number.isFinite(day.getTime())) day.setTime(Date.now());
  const atHour = (hour: number) => new Date(day).setHours(hour, 0, 0, 0) / 1000;
  const start = atHour(0);
  const end = atHour(24);
  const ticks = [0, 4, 8, 12, 16, 20, 24].map(hour => ({
    label: `${String(hour).padStart(2, '0')}:00`,
    position: 100 * (atHour(hour) - start) / (end - start),
  }));
  return { start, end, ticks };
}

export function pulseMarks(timestamps: number[], { start, end }: PulseDay, latest?: number) {
  const withinDay = (at: number) => at >= start && at < end;
  const samples = timestamps.filter(withinDay).sort((a, b) => a - b);
  if (!samples.length && latest != null && withinDay(latest)) samples.push(latest);

  const groups: { first: number; last: number; count: number }[] = [];
  for (const at of samples) {
    const group = groups[groups.length - 1];
    if (group && at - group.last <= GROUP_GAP_SECONDS) {
      group.last = at;
      group.count++;
    } else {
      groups.push({ first: at, last: at, count: 1 });
    }
  }

  return groups.map(({ first, last, count }) => ({
    center: 100 * ((first + last) / 2 - start) / (end - start),
    width: 100 * (last - first) / (end - start),
    count,
  }));
}
