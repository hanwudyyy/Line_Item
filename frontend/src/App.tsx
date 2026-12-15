import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ApiError, api } from './api';
import { Composer } from './components/Composer';
import { ExportPanel } from './components/ExportPanel';
import { HelpDrawer } from './components/HelpDrawer';
import { ModelSettingsModal } from './components/ModelSettingsModal';
import { PlanReview } from './components/PlanReview';
import { ResearchPending, ResearchView } from './components/ResearchView';
import { RobustnessPanel } from './components/RobustnessPanel';
import { ResultView, followUps } from './components/results/ResultView';
import { Sidebar } from './components/Sidebar';
import { Welcome } from './components/Welcome';
import { Callout, Spinner } from './components/ui';
import { CatalogProvider } from './lib/catalog';
import { setCurrency } from './lib/format';
import { IndustryImport } from './components/IndustryImport';
import { type HistoryItem, loadHistory, removeHistory, upsertHistory } from './lib/history';
import type { AgentRun, Catalog, Execution, ExportResponse, MandatoryBatch, ModelConfigStatus, ParseResponse, ResearchRecord, ResearchRunItem, SampleInfo, Workspace } from './types';

const errMsg = (e: unknown, fallback: string) => (e instanceof Error && e.message ? e.message : fallback);

function scrollToId(id: string) {
  window.requestAnimationFrame(() => document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' }));
}

export default function App() {
  const [samples, setSamples] = useState<SampleInfo[]>([]);
  const [sample, setSample] = useState('c15');
  const [catalog, setCatalog] = useState<Catalog | null>(null);

  const [studyId, setStudyId] = useState<string | null>(null);
  const [executions, setExecutions] = useState<Execution[]>([]);
  const [batches, setBatches] = useState<MandatoryBatch[]>([]);
  const [agentRun, setAgentRun] = useState<AgentRun | null>(null);
  const [exportSig, setExportSig] = useState<unknown[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const [question, setQuestion] = useState('');
  const [intent, setIntent] = useState<'followup' | 'new'>('followup');
  const [parsedAsNew, setParsedAsNew] = useState(false);
  const [history, setHistory] = useState<HistoryItem[]>(() => loadHistory());
  const [slowBoot, setSlowBoot] = useState(false);
  const [mode, setMode] = useState<'rule' | 'model'>('rule');
  const [depth, setDepth] = useState<'quick' | 'research'>('quick');
  const [autoResearch, setAutoResearch] = useState(false);
  const [research, setResearch] = useState<ResearchRecord | null>(null);
  const [researching, setResearching] = useState(false);
  const [researchRuns, setResearchRuns] = useState<ResearchRunItem[]>([]);
  const [jobToken, setJobToken] = useState('');
  const [researchStarted, setResearchStarted] = useState<number | null>(null);
  const [parsed, setParsed] = useState<ParseResponse | null>(null);
  const [parsedQuestion, setParsedQuestion] = useState('');
  const [stale, setStale] = useState<string | null>(null);
  const [exported, setExported] = useState<ExportResponse | null>(null);

  const [booting, setBooting] = useState(true);
  const [parsing, setParsing] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [runningChecks, setRunningChecks] = useState(false);
  const [runningAgent, setRunningAgent] = useState(false);
  const [agentStatus, setAgentStatus] = useState('');
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [helpOpen, setHelpOpen] = useState(false);
  const [modelOpen, setModelOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [modelConfig, setModelConfig] = useState<ModelConfigStatus | null>(null);

  const composerRef = useRef<HTMLTextAreaElement>(null);
  const pollRef = useRef<number | null>(null);

  const steps = useMemo(() => executions.filter((e) => e.origin !== 'check'), [executions]);
  const selected = steps.find((e) => e.e1?.result_id === selectedId) || steps[steps.length - 1] || null;
  const selectedNo = selected ? steps.indexOf(selected) + 1 : 0;
  const parent = steps[steps.length - 1] || null;
  const checkedIds = useMemo(() => new Set(batches.map((b) => b.primary_result_id)), [batches]);
  const busy = parsing || confirming || runningChecks || runningAgent || exporting || researching;
  const fresh = Boolean(exported) && JSON.stringify(exported?.export_sig) === JSON.stringify(exportSig);

  const applyWorkspace = useCallback((ws: Workspace) => {
    setStudyId(ws.study_id);
    setExecutions(ws.executions || []);
    setBatches(ws.mandatory_checks || []);
    setAgentRun(ws.latest_agent_run || null);
    setExportSig(ws.export_sig || []);
    const userSteps = (ws.executions || []).filter((e) => e.origin !== 'check');
    setSelectedId(userSteps[userSteps.length - 1]?.e1?.result_id || null);
    if (ws.study_id && userSteps.length) {
      setHistory(
        upsertHistory({
          study_id: ws.study_id,
          sample: ws.sample,
          title: userSteps[0].summary_zh || '研究',
          plan: userSteps[0].plan || null,
          steps: userSteps.length,
        }),
      );
    }
    setParsed(null);
    setStale(null);
    setExported(null);
    setIntent('followup');
  }, []);

  const loadSample = useCallback(
    async (next: string, study?: string | null) => {
      const [cat, ws, mcfg] = await Promise.all([
        api.catalog(next),
        api.workspace(next, study).catch(async (e) => {
          if (study && e instanceof ApiError && (e.status === 403 || e.status === 404)) {
            setHistory(removeHistory(study));
            setNotice('链接中的研究不存在，或不属于当前浏览器会话，已为你打开一个新的工作区。');
            return api.workspace(next);
          }
          throw e;
        }),
        api.modelConfig().catch(() => null),
      ]);
      setResearch(null);
      setSample(next);
      setCurrency(cat.coverage?.unit);
      setCatalog(cat);
      if (mcfg) setModelConfig(mcfg);
      applyWorkspace(ws);
    },
    [applyWorkspace],
  );

  // Boot: restore sample and study from the URL.
  useEffect(() => {
    const t = window.setTimeout(() => setSlowBoot(true), 2500);
    return () => window.clearTimeout(t);
  }, []);

  useEffect(() => {
    (async () => {
      try {
        const s = await api.samples();
        setSamples(s.samples);
        const params = new URLSearchParams(window.location.search);
        const urlSample = params.get('sample');
        const initial = s.samples.some((x) => x.key === urlSample) ? (urlSample as string) : s.default_sample;
        await loadSample(initial, params.get('study_id'));
      } catch (e) {
        setError(errMsg(e, '初始化失败'));
      } finally {
        setBooting(false);
      }
    })();
  }, [loadSample]);

  // Keep the URL shareable within this browser session.
  useEffect(() => {
    if (booting) return;
    const url = new URL(window.location.href);
    url.searchParams.set('sample', sample);
    if (studyId) url.searchParams.set('study_id', studyId);
    else url.searchParams.delete('study_id');
    window.history.replaceState({}, '', url.toString());
  }, [sample, studyId, booting]);

  useEffect(() => () => {
    if (pollRef.current) window.clearInterval(pollRef.current);
  }, []);

  const loadResearchRuns = useCallback(async () => {
    try {
      setResearchRuns((await api.researchList(sample)).runs);
    } catch {
      /* 历史列表失败不影响主流程 */
    }
  }, [sample]);
  useEffect(() => {
    if (!booting) void loadResearchRuns();
  }, [booting, loadResearchRuns]);

  const openResearch = async (runId: string) => {
    setError(null);
    try {
      if (researching) return;
      setResearch(await api.researchGet(runId));
      setDepth('research');
      scrollToId('research');
    } catch (e) {
      setError(errMsg(e, '打开研究记录失败'));
    }
  };

  const changeSample = async (next: string) => {
    if (next === sample) return;
    setError(null);
    setNotice(null);
    try {
      await loadSample(next, null);
      setQuestion('');
    } catch (e) {
      setError(errMsg(e, '切换数据集失败'));
    }
  };

  const newStudy = async () => {
    setError(null);
    try {
      setResearch(null);
      applyWorkspace(await api.reset(sample));
      setQuestion('');
      composerRef.current?.focus();
    } catch (e) {
      setError(errMsg(e, '新建研究失败'));
    }
  };

  // ---- G1-D 深入研究 ----
  const startResearch = async (text?: string, engineOverride?: 'auto' | 'rule', parent?: string) => {
    const q = (text ?? question).trim();
    if (!q || researching) return;
    const token = crypto.randomUUID();
    setJobToken(token);
    setResearching(true);
    setResearchStarted(Date.now());
    setError(null);
    setParsed(null);
    const previous = research;
    setResearch(null);
    try {
      const rec = await api.researchStart({ token, parent_run_id: parent, sample, question: q, mode: autoResearch ? 'auto' : 'confirm', engine: engineOverride || (mode === 'model' ? 'auto' : 'rule') });
      setResearch(rec);
      setQuestion('');
      scrollToId('research');
      void loadResearchRuns();
    } catch (e) {
      setResearch(previous);
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setResearching(false);
      setResearchStarted(null);
    }
  };

  const actResearch = async (kind: 'confirm' | 'decline') => {
    if (!research || researching) return;
    const token = crypto.randomUUID();
    setJobToken(token);
    setResearching(true);
    setResearchStarted(Date.now());
    setError(null);
    try {
      const rec =
        kind === 'confirm'
          ? await api.researchConfirm(research.run_id, research.revision, token)
          : await api.researchDecline(research.run_id, research.revision, token);
      setResearch(rec);
      void loadResearchRuns();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      try {
        setResearch(await api.researchGet(research.run_id));
      } catch {
        /* keep current */
      }
    } finally {
      setResearching(false);
      setResearchStarted(null);
    }
  };

  const parse = async (text?: string, opts?: { asNew?: boolean; followup?: boolean; continueNew?: boolean }) => {
    const q = (text ?? question).trim();
    if (!q) return;
    if (text !== undefined) setQuestion(text);
    const continueNew = Boolean(opts?.continueNew);
    const asNew = continueNew || (!opts?.followup && steps.length > 0 && Boolean(opts?.asNew || intent === 'new'));
    setParsing(true);
    setError(null);
    setStale(null);
    try {
      // A new question starts a fresh study; the current one stays reachable via history.
      if (asNew && !continueNew) await api.reset(sample);
      const resp = await api.parse({ sample, question: q, mode, study_id: asNew ? null : studyId });
      setParsed(resp);
      setParsedAsNew(asNew);
      setParsedQuestion(q);
      scrollToId('plan');
    } catch (e) {
      setError(errMsg(e, '解析失败'));
    } finally {
      setParsing(false);
    }
  };

  const confirm = async () => {
    if (!parsed?.candidate_digest || !parsed.operation_id) return;
    setConfirming(true);
    setError(null);
    try {
      const resp = await api.confirm({
        sample,
        study_id: parsedAsNew ? null : (parsed.study_id ?? studyId),
        candidate_digest: parsed.candidate_digest,
        operation_id: parsed.operation_id,
        expected_revision: parsed.expected_revision,
      });
      if (parsedAsNew || resp.study_id !== studyId) {
        setBatches([]);
        setAgentRun(null);
        setExported(null);
      }
      setStudyId(resp.study_id);
      setExecutions(resp.executions || []);
      setExportSig(resp.export_sig || []);
      setSelectedId(resp.execution?.e1?.result_id || null);
      setParsed(null);
      setParsedAsNew(false);
      setIntent('followup');
      setQuestion('');
      const userSteps = (resp.executions || []).filter((e) => e.origin !== 'check');
      setHistory(
        upsertHistory({
          study_id: resp.study_id,
          sample,
          title: userSteps[0]?.summary_zh || '研究',
          plan: userSteps[0]?.plan || null,
          steps: userSteps.length,
        }),
      );
      scrollToId('result');
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        setParsed(null);
        setStale(`${e.message}（研究在解析之后发生了变化，为避免算错对象，需要重新解析。）`);
        try {
          const ws = await api.workspace(sample, studyId);
          setExecutions(ws.executions || []);
          setBatches(ws.mandatory_checks || []);
          setExportSig(ws.export_sig || []);
        } catch {
          /* keep current view */
        }
      } else {
        setError(errMsg(e, '计算失败'));
      }
    } finally {
      setConfirming(false);
    }
  };

  const runChecks = async () => {
    if (!studyId || !selected) return;
    setRunningChecks(true);
    setError(null);
    try {
      const resp = await api.mandatory({ sample, study_id: studyId, target_result_id: selected.e1.result_id });
      setBatches(resp.mandatory_checks || []);
      setExportSig(resp.export_sig || []);
      const ws = await api.workspace(sample, studyId);
      setExecutions(ws.executions || []);
    } catch (e) {
      setError(errMsg(e, '稳健性检查失败'));
    } finally {
      setRunningChecks(false);
    }
  };

  const runAgent = async ({ model, rounds }: { model: boolean; rounds: number }) => {
    if (!studyId || !selected) return;
    setRunningAgent(true);
    setAgentStatus('正在启动研究助手…');
    setError(null);
    pollRef.current = window.setInterval(async () => {
      try {
        const st = await api.agentStatus(studyId);
        if (st.step_message) setAgentStatus(st.step_message);
      } catch {
        /* transient */
      }
    }, 900);
    try {
      const resp = await api.agentRun({
        sample,
        study_id: studyId,
        enable_model_exploration: model,
        max_extra_rounds: rounds,
        target_result_id: selected.e1.result_id,
      });
      setAgentRun(resp.agent_run);
      setBatches(resp.mandatory_checks || []);
      setExportSig(resp.export_sig || []);
      const ws = await api.workspace(sample, studyId);
      setExecutions(ws.executions || []);
    } catch (e) {
      setError(errMsg(e, '研究助手运行失败'));
    } finally {
      if (pollRef.current) window.clearInterval(pollRef.current);
      pollRef.current = null;
      setRunningAgent(false);
    }
  };

  const cancelAgent = async () => {
    if (!studyId) return;
    try {
      await api.agentCancel(studyId);
      setAgentStatus('已请求停止，正在保留已完成的检查…');
    } catch {
      /* ignore */
    }
  };

  const doExport = async () => {
    if (!studyId) return;
    setExporting(true);
    setError(null);
    try {
      const resp = await api.exportStudy({ sample, study_id: studyId });
      setExported(resp);
      setExportSig(resp.export_sig || []);
    } catch (e) {
      setError(errMsg(e, '生成报告失败'));
    } finally {
      setExporting(false);
    }
  };

  const pickExample = (q: string) => {
    setQuestion(q);
    void parse(q);
  };

  const pickFollowUp = (q: string) => {
    setIntent('followup');
    setQuestion(q);
    void parse(q, { followup: true });
  };

  const openHistory = async (h: HistoryItem) => {
    setError(null);
    setNotice(null);
    try {
      await loadSample(h.sample, h.study_id);
      setQuestion('');
      scrollToId('top');
    } catch (e) {
      setError(errMsg(e, '打开历史研究失败'));
    }
  };

  const editQuestion = () => {
    setParsed(null);
    setStale(null);
    if (!question && parsedQuestion) setQuestion(parsedQuestion);
    composerRef.current?.focus();
    composerRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  };

  const fu = selected && catalog
    ? followUps(selected, catalog.coverage.years, catalog.coverage.adjacent_years, catalog.companies, sample)
    : [];

  const activeModelConfigured = Boolean(modelConfig ? modelConfig.configured : catalog?.model.configured);
  const activeModelName = modelConfig ? modelConfig.model : catalog?.model.model;

  const composerEl = (docked: boolean) => (
    <Composer
                  ref={composerRef}
                  value={question}
                  onChange={(v) => {
                    setQuestion(v);
                    if (parsed) setParsed(null);
                  }}
                  onSubmit={() => (depth === 'research' && (intent === 'new' || steps.length === 0) ? startResearch() : parse())}
                  depth={depth}
                  onDepthChange={setDepth}
                  autoResearch={autoResearch}
                  onAutoResearchChange={setAutoResearch}
                  mode={mode}
                  onModeChange={setMode}
                  modelConfigured={activeModelConfigured}
                  modelName={activeModelName}
                  onOpenModelSettings={() => setModelOpen(true)}
                  parsing={parsing || researching}
                  parent={parent}
                  parentStep={steps.length}
                  intent={intent}
                  onIntentChange={setIntent}
                  docked={docked}
                />
  );

  const planEl = (
    <PlanReview
                  parsed={parsed}
                  question={parsedQuestion}
                  stale={stale}
                  confirming={confirming}
                  onConfirm={confirm}
                  onDiscard={() => setParsed(null)}
                  onAnswer={(opt) => {
                    setQuestion(opt);
                    void parse(opt, parsedAsNew ? { continueNew: true } : { followup: true });
                  }}
                  onEdit={editQuestion}
                  onAskAsNew={
                    steps.length > 0 && !parsedAsNew && parsed?.candidate.status !== 'rejected'
                      ? () => {
                          setIntent('new');
                          void parse(parsedQuestion, { asNew: true });
                        }
                      : undefined
                  }
                />
  );

  return (
    <CatalogProvider catalog={catalog}>
      <div className="app" id="top">
        <header className="topbar">
          <div className="brand">
            <span className="logo" aria-hidden>
              財
            </span>
            <div>
              <div className="brand-name">财报研究助手</div>
              <div className="brand-sub">提问 · 核对 · 计算 · 复算</div>
            </div>
          </div>
          <div className="topbar-right">
            {studyId && (
              <span className="study-chip" title="研究编号，刷新页面后仍可在此浏览器中恢复">
                研究 {studyId.replace('ST_', '')}
              </span>
            )}
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => setModelOpen(true)}>
              模型设置
            </button>
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => setHelpOpen(true)}>
              帮助
            </button>
          </div>
        </header>

        <div className="layout">
          <Sidebar
            samples={samples}
            sample={sample}
            catalog={catalog}
            steps={steps}
            selectedId={selected?.e1?.result_id || null}
            checkedIds={checkedIds}
            onSelect={(rid) => {
              setSelectedId(rid);
              scrollToId('result');
            }}
            onSampleChange={changeSample}
            onImportIndustry={() => setImportOpen(true)}
            onNewStudy={newStudy}
            history={history.filter((h) => h.study_id !== studyId)}
            onOpenHistory={openHistory}
            researchRuns={researchRuns.filter((r) => r.run_id !== research?.run_id)}
            onOpenResearch={(id) => void openResearch(id)}
            busy={busy}
          />

          <main className={`main${steps.length === 0 ? ' home' : ''}`}>
            {booting ? (
              <div className="boot">
                <Spinner label="正在加载数据集…" />
                {slowBoot && <p className="muted small">首次启动需要把数据集导入本地数据库，约 10–20 秒，之后会很快。</p>}
              </div>
            ) : (
              <>
                {error && (
                  <Callout
                    tone="error"
                    title="出错了"
                    action={
                      <button type="button" className="btn btn-ghost btn-sm" onClick={() => setError(null)}>
                        知道了
                      </button>
                    }
                  >
                    {error}
                  </Callout>
                )}
                {notice && (
                  <Callout
                    tone="info"
                    action={
                      <button type="button" className="btn btn-ghost btn-sm" onClick={() => setNotice(null)}>
                        知道了
                      </button>
                    }
                  >
                    {notice}
                  </Callout>
                )}

                {researching && (
                  <div id={research ? undefined : "research"}>
                    <ResearchPending key={jobToken} startedAt={researchStarted} token={jobToken} />
                  </div>
                )}
                {research && (
                  <div id="research">
                    <ResearchView
                      record={research}
                      busy={researching}
                      key={research.run_id}
                      onParent={openResearch}
                      onFollow={(q) => void startResearch(q, undefined, research.run_id)}
                      onConfirm={() => void actResearch('confirm')}
                      onDecline={() => void actResearch('decline')}
                      onAnswer={(opt) => void startResearch(opt, undefined, research.run_id)}
                      onClose={() => setResearch(null)}
                      onOpenModelSettings={() => setModelOpen(true)}
                    />
                  </div>
                )}

                {research && steps.length === 0 ? (
                  composerEl(true)
                ) : steps.length === 0 ? (
                  <>
                    <Welcome
                      composer={composerEl(false)}
                      showExamples={!parsed && !stale}
                      onPick={pickExample}
                      modelConfigured={activeModelConfigured}
                      mode={mode}
                      onPickResearch={(q, engine) => {
                        // G2-06：按当前解析方式提交，不替用户切换到模型模式
                        setDepth('research');
                        setQuestion(q);
                        void startResearch(q, engine);
                      }}
                      onHelp={() => setHelpOpen(true)}
                    />
                    {planEl}
                  </>
                ) : null}

                {selected && (
                  <>
                    <ResultView
                      ex={selected}
                      stepNo={selectedNo}
                      steps={steps}
                      isLatest={selected === parent}
                      followUpList={fu}
                      onFollowUp={pickFollowUp}
                    />
                    <RobustnessPanel
                      target={selected}
                      batches={batches}
                      agentRun={agentRun}
                      modelConfigured={activeModelConfigured}
                      onOpenModelSettings={() => setModelOpen(true)}
                      runningChecks={runningChecks}
                      runningAgent={runningAgent}
                      agentStatus={agentStatus}
                      onRunChecks={runChecks}
                      onRunAgent={runAgent}
                      onCancelAgent={cancelAgent}
                    />
                    <ExportPanel exported={exported} fresh={fresh} exporting={exporting} stepCount={steps.length} onExport={doExport} />
                  </>
                )}
                {steps.length > 0 && (
                  <>
                    {planEl}
                    {composerEl(true)}
                  </>
                )}
              </>
            )}
          </main>
        </div>
        <HelpDrawer open={helpOpen} onClose={() => setHelpOpen(false)} modelConfig={modelConfig} />
        <IndustryImport
          open={importOpen}
          onClose={() => setImportOpen(false)}
          currentSample={sample}
          onOpenSample={async (key) => {
            const s = await api.samples();
            setSamples(s.samples);
            setImportOpen(false);
            await changeSample(key);
          }}
          onChanged={async (deletedKey) => {
            const s = await api.samples();
            setSamples(s.samples);
            if (deletedKey && deletedKey === sample) {
              setResearch(null);
              await loadSample(s.default_sample, null);
            }
          }}
        />
        <ModelSettingsModal
          open={modelOpen}
          config={modelConfig}
          onClose={() => setModelOpen(false)}
          onSaved={(next) => {
            setModelConfig(next);
            setCatalog((prev) =>
              prev ? { ...prev, model: { configured: next.configured, model: next.model, source: next.source } } : prev,
            );
            if (!next.configured && mode === 'model') setMode('rule');
          }}
        />
      </div>
    </CatalogProvider>
  );
}
