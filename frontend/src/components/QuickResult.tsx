import type { ComponentProps } from 'react';
import { ResultView } from './results/ResultView';
import { RobustnessPanel } from './RobustnessPanel';
import { ExportPanel } from './ExportPanel';

interface Props {
  view: ComponentProps<typeof ResultView>;
  checks: Omit<ComponentProps<typeof RobustnessPanel>, 'target'>;
  download: ComponentProps<typeof ExportPanel>;
  busy: boolean;
  onDeepen: () => void;
}

export function QuickResult({ view, checks, download, busy, onDeepen }: Props) {
  return <>
    <ResultView {...view} />
    <div className="plan-actions end">
      <button type="button" className="btn btn-ghost btn-sm" disabled={busy} onClick={onDeepen}>
        从这一步继续深入研究
      </button>
    </div>
    <RobustnessPanel target={view.ex} {...checks} />
    <ExportPanel {...download} />
  </>;
}
