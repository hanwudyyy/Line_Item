import type { ComponentProps } from 'react';
import { ResultView } from './results/ResultView';
import { RobustnessPanel } from './RobustnessPanel';
import { ExportPanel } from './ExportPanel';
import { Disclosure } from './ui';

interface Props {
  view: Omit<ComponentProps<typeof ResultView>, 'more'>;
  checks: Omit<ComponentProps<typeof RobustnessPanel>, 'target'>;
  download: ComponentProps<typeof ExportPanel>;
  busy: boolean;
  onDeepen: () => void;
}

export function QuickResult({ view, checks, download, busy, onDeepen }: Props) {
  return (
    <ResultView {...view} more={<>
      <Disclosure key={`c-${checks.runningChecks || checks.runningAgent}`} summary="稳健性检查" defaultOpen={checks.runningChecks || checks.runningAgent || checks.batches.some((b) => b.primary_result_id === view.ex.e1?.result_id)}>
        <RobustnessPanel target={view.ex} {...checks} />
      </Disclosure>
      <Disclosure summary="报告与复算包"><ExportPanel {...download} /></Disclosure>
      <button type="button" className="fold-act" disabled={busy} onClick={onDeepen}>转为深入研究<span aria-hidden>→</span></button>
    </>} />
  );
}
