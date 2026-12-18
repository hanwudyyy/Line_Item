import { useRef, useState } from 'react';

export function useResearchProgress() {
  const [job, setJob] = useState<{ token: string; started: number } | null>(null);
  const active = useRef(false);
  function begin(track = true) {
    if (active.current) return null;
    const token = crypto.randomUUID();
    active.current = true;
    setJob({ token: track ? token : '', started: Date.now() });
    return token;
  }
  function end() {
    active.current = false;
    setJob(null);
  }
  return { researching: !!job, jobToken: job?.token || '', researchStarted: job?.started ?? null, begin, end };
}
