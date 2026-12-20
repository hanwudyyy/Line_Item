import { useSampleSwitch, useProjectHistory, useRecordUrl } from './lib/useRecords';
import { useResearchProgress } from './lib/useResearchProgress';
import { Brand } from './components/Brand';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ApiError, api } from './api';
import { Composer, type FollowTarget } from './components/Composer';
import { QuickResult } from './components/QuickResult';
import { HelpDrawer } from './components/HelpDrawer';
import { ModelSettingsModal } from './components/ModelSettingsModal';
import { PlanReview } from './components/PlanReview';
import { Q_STATUS } from './components/QuestionLog';
import { ScopeAdvice } from './components/ScopeAdvice';
import { ResearchPending, ResearchView } from './components/ResearchView';
import { followUps } from './components/results/ResultView';
import { Sidebar } from './components/Sidebar';
import { Welcome } from './components/Welcome';
import { Callout, Spinner } from './components/ui';
import { CatalogProvider } from './lib/catalog';
import { setCurrency } from './lib/format';
import { IndustryImport } from './components/IndustryImport';
import type { QuestionLogItem, ScopeAdvice as ScopeAdviceData, AgentRun, Catalog, Execution, ExportResponse, MandatoryBatch, ModelConfigStatus, ParseResponse, ResearchRecord, SampleInfo, Workspace } from './types';

const errMsg = (e: unknown, fallback: string) => (e instanceof Error && e.message ? e.message : fallback);

function scrollToId(id: string) {
  window.requestAnimationFrame(() => document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' }));
}

/** 方案卡片出现后，确保“确认方案”按钮不被吸底输入框挡住。 */
function revealPlanActions() {
  window.setTimeout(() => {
    const actions = document.querySelector('#plan .plan-actions');
    if (!actions) return;
    const docked = document.querySelector('.composer.docked');
    const limit = window.innerHeight - (docked?.getBoundingClientRect().height || 0) - 12;
    const r = actions.getBoundingClientRect();
    if (r.bottom > limit) window.scrollBy({ top: r.bottom - limit, behavior: 'smooth' });
  }, 450);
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
  const [slowBoot, setSlowBoot] = useState(false);
  // 默认用 AI 模型理解问题（未配置时自动退回内置规则）；用户的选择记在浏览器里
  const [mode, setModeState] = useState<'rule' | 'model'>(() =>
    (typeof localStorage !== 'undefined' && localStorage.getItem('fl_parse_mode') === 'rule' ? 'rule' : 'model'),
  );
  const setMode = (m: 'rule' | 'model') => {
    setModeState(m);
    try {
      localStorage.setItem('fl_parse_mode', m);
    } catch {
      /* storage may be unavailable */
    }
  };
  const [depth, setDepth] = useState<'quick' | 'research'>('quick');
  const [research, setResearch] = useState<ResearchRecord | null>(null);
  const {researching, jobToken, researchStarted, begin, end} = useResearchProgress();
  const [updating, setUpdating] = useState(false);
  // G5-1 B2：深入研究模型调用预算；初始 5 次，选定后自动记住（localStorage 只存数字）。
  const [modelBudget, setModelBudget] = useState<number>(() => {
    const saved = Number(localStorage.getItem('fl_model_budget'));
    return Number.isInteger(saved) && saved >= 1 ? saved : 5;
  });
  const [parsed, setParsed] = useState<ParseResponse | null>(null);
  const [parsedQuestion, setParsedQuestion] = useState('');
  const [stale, setStale] = useState<string | null>(null);
  const [exported, setExported] = useState<ExportResponse | null>(null);

  const [booting, setBooting] = useState(true);
  const [parsing, setParsing] = useState(false);
  // 窄屏（≤960px）下侧栏是抽屉，默认收起
  const [sideOpen, setSideOpen] = useState(false);
  // 同一时间只允许一次解析/研究请求：录屏里连点澄清选项会产生十几条重复记录
  const parseInFlight = useRef(false);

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
  const [companyHint, setCompanyHint] = useState<{ name: string; sample: string; title: string } | null>(null);
  const { projects, total: projectsTotal, loaded: projectsLoaded, query: projectQuery, setQuery: setProjectQuery,
    archived: showArchived, setArchived: setShowArchived, loadProjects, loadMore } = useProjectHistory(booting);
  const [activeProjectId, setActiveProjectId] = useState<string | null>(null);
  const [activeEntryId, setActiveEntryId] = useState<string | null>(null);
  const [revisit, setRevisit] = useState<{ item: QuestionLogItem; advice: ScopeAdviceData | null } | null>(null);
  const [modelConfig, setModelConfig] = useState<ModelConfigStatus | null>(null);

  const composerRef = useRef<HTMLTextAreaElement>(null);
  const pollRef = useRef<number | null>(null);

  const steps = useMemo(() => executions.filter((e) => e.origin !== 'check'), [executions]);
  const selected = steps.find((e) => e.e1?.result_id === selectedId) || steps[steps.length - 1] || null;
  const selectedNo = selected ? steps.indexOf(selected) + 1 : 0;
  const parent = steps[steps.length - 1] || null;
  const checkedIds = useMemo(() => new Set(batches.map((b) => b.primary_result_id)), [batches]);
  useEffect(() => {
    if (!sideOpen) return;
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setSideOpen(false);
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [sideOpen]);
  const busy = parsing || confirming || runningChecks || runningAgent || exporting || researching || updating;
  const fresh = Boolean(exported) && JSON.stringify(exported?.export_sig) === JSON.stringify(exportSig);

  const applyWorkspace = useCallback((ws: Workspace) => {
    setStudyId(ws.study_id);
    setExecutions(ws.executions || []);
    setBatches(ws.mandatory_checks || []);
    setAgentRun(ws.latest_agent_run || null);
    setExportSig(ws.export_sig || []);
    const userSteps = (ws.executions || []).filter((e) => e.origin !== 'check');
    setSelectedId(userSteps[userSteps.length - 1]?.e1?.result_id || null);
    setParsed(null);
    setStale(null);
    setExported(null);
    setIntent('followup');
  }, []);

  const sampleReady = useCallback((next: string, cat: Catalog, ws: Workspace, model: ModelConfigStatus | null, missing?: string) => {
    if (missing) {
      setNotice('该研究不存在或不属于当前会话，已打开当前样本。');
    }
    setResearch(null);
    setSample(next);
    setCurrency(cat.coverage?.unit);
    setCatalog(cat);
    if (model) setModelConfig(model);
    applyWorkspace(ws);
  }, [applyWorkspace]);
  const {switching, switchId, loadSample} = useSampleSwitch(sampleReady);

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
        const runId = params.get('run_id');
        const run = runId ? await api.researchGet(runId).catch(() => {
          setNotice('这条深入研究不可用，请检查当前会话。');
          return null;
        }) : null;
        const key = params.get('result_id') || params.get('study_id');
        const source = !run && key && (!params.get('sample') || !params.get('study_id'))
          ? await api.record(key).catch(() => null) : null;
        const requested = run?.sample || source?.sample || params.get('sample');
        const hit = s.samples.find(x => x.key === requested);
        const study = run?.source_quick?.study_id || source?.study_id || params.get('study_id');
        const initial = hit && (!hit.retired || study || run) ? hit.key : s.default_sample;
        const loaded = await loadSample(initial, study);
        if (!loaded && !run) return;
        const result = run?.source_quick?.result_id || params.get('result_id');
        if (loaded && result && study) setSelectedId(result);
        if (run && run.sample === initial) {
          setResearch(run);
          setDepth('research');
          setIntent('followup');
        }
      } catch (e) {
        setError(errMsg(e, '初始化失败'));
      } finally {
        setBooting(false);
      }
    })();
  }, [loadSample]);

  useRecordUrl(booting, sample, studyId, selected?.e1?.result_id ?? null, research?.run_id);

  useEffect(() => () => {
    if (pollRef.current) window.clearInterval(pollRef.current);
  }, []);

  /** 提交后由目录服务保留草稿和状态，前端不再伪造一条提问消息。 */
  const markSubmitted = (_q: string, _mode: 'quick' | 'research' | 'followup') => {
    setRevisit(null);
  };
  const settleSubmitted = async () => {
    await loadProjects();
  };


  const opening = useRef(0);
  const openResearch = async (runId: string) => {
    setError(null);
    try {
      if (researching) return;
      const epoch = switchId.current;
      const ticket = ++opening.current;
      const run = await api.researchGet(runId);
      if (epoch !== switchId.current || ticket !== opening.current) return;
      if (!samples.some(x => x.key === run.sample)) throw new Error('原研究使用的数据集暂不可用。');
      if (run.sample !== sample || switching || (run.source_quick && studyId !== run.source_quick.study_id)) {
        if (!await loadSample(run.sample, run.source_quick?.study_id)) return;
        if (ticket !== opening.current) return;
      }
      if (run.source_quick) setSelectedId(run.source_quick.result_id);
      setParsed(null);
      setResearch(run);
      setActiveProjectId(run.project_id || null);
      setActiveEntryId(run.entry_id || null);
      setDepth('research');
      setIntent('followup');
      scrollToId('research');
    } catch (e) {
      setError(errMsg(e, '打开研究记录失败'));
    }
  };

  const openProject = async (projectId: string, entryId?: string | null) => {
    setError(null);
    try {
      const detail = await api.researchProject(projectId, entryId);
      const selectedEntry = detail.entries.find(x => x.entry_id === detail.selected_entry_id) || detail.entries[0];
      if (!selectedEntry) {
        setNotice('这项研究还没有可展示的成果，请在下方继续提问。');
        setActiveProjectId(projectId);
        setActiveEntryId(null);
        setResearch(null);
        setParsed(null);
        setIntent('new');
        return;
      }
      const q: QuestionLogItem = {
        question_id: selectedEntry.question_id || selectedEntry.entry_id,
        created_at: selectedEntry.created_at, updated_at: selectedEntry.created_at,
        mode: selectedEntry.run_id ? 'research' : 'quick', engine: null, sample: detail.project.sample,
        sample_title: null, question: selectedEntry.question || detail.project.title,
        status: selectedEntry.status as QuestionLogItem['status'], detail: selectedEntry.summary,
        study_id: selectedEntry.study_id, result_id: selectedEntry.result_id, run_id: selectedEntry.run_id, operation_id: null,
      };
      await openQuestion(q);
      setActiveProjectId(projectId);
      setActiveEntryId(selectedEntry.entry_id);
    } catch (e) {
      setError(errMsg(e, '打开研究失败'));
    }
  };

  const deepen = async () => {
    const id = selected?.e1?.result_id;
    if (!id || busy || !begin(false)) return;
    const epoch = switchId.current;
    try {
      const record = await api.fromQuick(id);
      if (epoch !== switchId.current) return;
      setResearch(record);
      setActiveProjectId(record.project_id || null);
      setActiveEntryId(record.entry_id || null);
      setIntent('followup');
      setDepth('research');
      scrollToId('research');
    } catch (e) {
      if (epoch === switchId.current) setError(errMsg(e, '无法继续研究'));
    } finally {
      end();
      void loadProjects();
    }
  };

  const changeSample = async (next: string, company?: string, keepQuestion = false) => {
    if (next === sample && !switching) {
      if (company) setNotice(`「${company}」就在当前数据集里，可以直接提问。`);
      return;
    }
    setError(null);
    setNotice(null);
    setParsed(null);
    setRevisit(null);
    try {
      if (!(await loadSample(next, null))) return;
      setActiveProjectId(null);
      setActiveEntryId(null);
      if (!keepQuestion) setQuestion('');
      if (company) {
        const t = samples.find((x) => x.key === next)?.title.replace(/（.*$/, '') || next;
        setNotice(`已切换到「${t}」，${company}在这个数据集里，可以直接提问。`);
        window.requestAnimationFrame(() => composerRef.current?.focus());
      }
    } catch (e) {
      setError(errMsg(e, '切换数据集失败'));
    }
  };

  // 输入时发现问题里的公司在别的数据集：提交前就提示，并可一键切换（保留已输入的问题）
  useEffect(() => {
    const text = question.trim();
    setCompanyHint(null);
    if (text.length < 2 || booting || switching) return;
    const t = window.setTimeout(async () => {
      try {
        const adv = await api.scopeAdvice(sample, text);
        const issue = adv.issues.find((i) => i.kind === 'company_elsewhere');
        const act = adv.actions.find((a) => a.type === 'switch_sample' && a.sample);
        if (issue && act?.sample) {
          const name = String((issue as { companies?: Array<{ name?: string }> }).companies?.[0]?.name || '这家公司');
          setCompanyHint({ name, sample: act.sample, title: act.label.replace(/^切换到/, '') });
        }
      } catch {
        /* 提示失败不影响提问 */
      }
    }, 700);
    return () => window.clearTimeout(t);
  }, [question, sample, booting, switching]);

  const newStudy = async () => {
    setError(null);
    setNotice(null);
    setCompanyHint(null);
    try {
      setResearch(null);
      setActiveProjectId(null);
      setActiveEntryId(null);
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
    const token = begin();
    if (!token) return;
    const epoch = switchId.current;
    setError(null);
    setParsed(null);
    const previous = research;
    setResearch(null);
    markSubmitted(q, parent ? 'followup' : 'research');
    try {
      const rec = await api.researchStart({ token, parent_run_id: parent,
        project_id: parent ? activeProjectId : null, parent_entry_id: parent ? activeEntryId : null,
        sample, question: q, mode: 'confirm', engine: engineOverride || (effectiveMode === 'model' ? 'auto' : 'rule'),
        budget: { model_calls: modelBudget } });
      if (epoch !== switchId.current) return;
      setResearch(rec);
      setIntent('followup');
      setQuestion('');
      scrollToId('research');
    } catch (e) {
      if (epoch !== switchId.current) return;
      setResearch(previous);
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      end();
      void settleSubmitted();
    }
  };

  const actResearch = async (kind: 'confirm' | 'decline', auto = false) => {
    if (!research || researching) return;
    const token = begin();
    if (!token) return;
    const epoch = switchId.current;
    setError(null);
    try {
      const rec =
        kind === 'confirm'
          ? await api.researchConfirm(research.run_id, research.revision, token, auto)
          : await api.researchDecline(research.run_id, research.revision, token);
      if (epoch !== switchId.current) return;
      setResearch(rec);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      try {
        const restored = await api.researchGet(research.run_id);
        if (epoch === switchId.current) setResearch(restored);
      } catch {
        /* keep current */
      }
    } finally {
      end();
      void loadProjects();
    }
  };

  const extendBudget = async () => {
    if (!research || researching) return;
    const token = begin();
    if (!token) return;
    const epoch = switchId.current;
    setError(null);
    try {
      // G5-1 B4：追加 5 次 = 原总额 +5，用量不重置；确认后继续审视，已完成步骤不重跑。
      const ext = await api.extendBudget({ run_id: research.run_id, additional_calls: 5,
        expected_revision: research.revision, token: crypto.randomUUID() });
      if (epoch !== switchId.current) return;
      setResearch(ext);
      const rec = await api.researchConfirm(ext.run_id, ext.revision, token, false);
      if (epoch !== switchId.current) return;
      setResearch(rec);
    } catch (e) {
      if (epoch === switchId.current) setError(e instanceof Error ? e.message : String(e));
    } finally {
      end();
      void loadProjects();
    }
  };

  const updateResearch = async () => {
    if (!research || researching || updating) return;
    const epoch = switchId.current;
    const ticket = ++opening.current;
    setUpdating(true);
    setError(null);
    try {
      const rec = await api.researchUpdate(research.run_id, research.revision);
      if (epoch !== switchId.current || ticket !== opening.current) return;
      setResearch(rec);
      setActiveProjectId(rec.project_id || activeProjectId);
      setActiveEntryId(rec.entry_id || null);
      setIntent('followup');
      scrollToId('research');
    } catch (e) {
      if (epoch === switchId.current && ticket === opening.current) setError(errMsg(e, '更新研究失败，原结果仍可查看'));
    } finally {
      setUpdating(false);
      void loadProjects();
    }
  };

  const parse = async (text?: string, opts?: { asNew?: boolean; followup?: boolean; continueNew?: boolean }) => {
    const q = (text ?? question).trim();
    if (!q || parseInFlight.current) return;
    const epoch = switchId.current;
    parseInFlight.current = true;
    if (text !== undefined) setQuestion(text);
    const continueNew = Boolean(opts?.continueNew);
    const asNew = continueNew || (!opts?.followup && steps.length > 0 && Boolean(opts?.asNew || intent === 'new'));
    setParsing(true);
    setError(null);
    setStale(null);
    markSubmitted(q, 'quick');
    try {
      // A new question starts a fresh study; the current one stays reachable via history.
      if (asNew && !continueNew) await api.reset(sample);
      if (epoch !== switchId.current) return;
      const resp = await api.parse({ sample, question: q, mode: effectiveMode, study_id: asNew ? null : studyId,
        project_id: !asNew && intent === 'followup' ? activeProjectId : null,
        parent_entry_id: !asNew && intent === 'followup' ? activeEntryId : null });
      if (epoch !== switchId.current) return;
      if (resp.project_id) setActiveProjectId(resp.project_id);
      if (resp.entry_id) setActiveEntryId(resp.entry_id);
      setParsed(resp);
      setParsedAsNew(asNew);
      setParsedQuestion(q);
      scrollToId('plan');
      revealPlanActions();
    } catch (e) {
      if (epoch === switchId.current) setError(errMsg(e, '解析失败'));
    } finally {
      parseInFlight.current = false;
      setParsing(false);
      void settleSubmitted();
    }
  };

  const confirm = async () => {
    if (!parsed?.candidate_digest || !parsed.operation_id) return;
    if (confirming) return;  // G4-4：双击确认只生成一次结果（按钮 disabled + 入口防重）
    const epoch = switchId.current;
    setConfirming(true);
    setError(null);
    try {
      const resp = await api.confirm({
        sample,
        study_id: parsedAsNew ? null : (parsed.study_id ?? studyId),
        candidate_digest: parsed.candidate_digest,
        operation_id: parsed.operation_id,
        expected_revision: parsed.expected_revision,
        project_id: activeProjectId,
        parent_entry_id: activeEntryId,
      });
      if (epoch !== switchId.current) return;
      if (parsedAsNew || resp.study_id !== studyId) {
        setBatches([]);
        setAgentRun(null);
        setExported(null);
      }
      setStudyId(resp.study_id);
      setExecutions(resp.executions || []);
      setExportSig(resp.export_sig || []);
      setSelectedId(resp.execution?.e1?.result_id || null);
      if (resp.project_id) setActiveProjectId(resp.project_id);
      if (resp.entry_id) setActiveEntryId(resp.entry_id);
      setParsed(null);
      setParsedAsNew(false);
      setIntent('followup');
      setQuestion('');
      scrollToId('result');
    } catch (e) {
      if (epoch !== switchId.current) return;
      if (e instanceof ApiError && e.status === 409) {
        setParsed(null);
        setStale(`${e.message}（生成方案之后研究又有了变化，为避免算错对象，请重新生成方案。）`);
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
      void loadProjects();
    }
  };

  const runChecks = async () => {
    if (!studyId || !selected) return;
    const epoch = switchId.current;
    setRunningChecks(true);
    setError(null);
    try {
      const resp = await api.mandatory({ sample, study_id: studyId, target_result_id: selected.e1.result_id });
      if (epoch !== switchId.current) return;  // G4-4：切样本后旧研究的响应不覆盖新视图
      setBatches(resp.mandatory_checks || []);
      setExportSig(resp.export_sig || []);
      const ws = await api.workspace(sample, studyId);
      if (epoch !== switchId.current) return;
      setExecutions(ws.executions || []);
    } catch (e) {
      if (epoch === switchId.current) setError(errMsg(e, '稳健性检查失败'));
    } finally {
      setRunningChecks(false);
    }
  };

  const runAgent = async ({ model, rounds }: { model: boolean; rounds: number }) => {
    if (!studyId || !selected) return;
    const epoch = switchId.current;
    setRunningAgent(true);
    setAgentStatus('正在启动研究助手…');
    setError(null);
    pollRef.current = window.setInterval(async () => {
      if (document.hidden) return;  // G4-4：后台标签降频，恢复可见时下一轮即拉取最新状态
      if (epoch !== switchId.current) return;
      try {
        const st = await api.agentStatus(studyId);
        if (epoch !== switchId.current) return;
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
      if (epoch !== switchId.current) return;
      setAgentRun(resp.agent_run);
      setBatches(resp.mandatory_checks || []);
      setExportSig(resp.export_sig || []);
      const ws = await api.workspace(sample, studyId);
      if (epoch !== switchId.current) return;
      setExecutions(ws.executions || []);
    } catch (e) {
      if (epoch === switchId.current) setError(errMsg(e, '研究助手运行失败'));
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
    const epoch = switchId.current;
    try {
      const resp = await api.exportStudy({ sample, study_id: studyId });
      if (epoch !== switchId.current) return;  // G4-4：过期导出不覆盖当前研究
      setExported(resp);
      setExportSig(resp.export_sig || []);
    } catch (e) {
      if (epoch === switchId.current) setError(errMsg(e, '生成报告失败'));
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

  const editQuestion = () => {
    setParsed(null);
    setStale(null);
    if (!question && parsedQuestion) setQuestion(parsedQuestion);
    composerRef.current?.focus();
    composerRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  };

  /** 切到建议的数据集，把问题填回输入框，让用户确认后再提交。 */
  const switchAndPrefill = async (next: string, q: string) => {
    setParsed(null);
    setResearch(null);
    await changeSample(next);
    // 换了数据集再提问，按新问题处理，不接到该数据集上次的研究后面
    setIntent('new');
    setQuestion(q);
    const title = samples.find((x) => x.key === next)?.title.replace(/（.*$/, '') || next;
    setNotice(`已切换到「${title}」，问题已填回输入框，确认无误后提交即可。`);
    window.requestAnimationFrame(() => {
      composerRef.current?.focus();
      composerRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    });
  };

  /** 打开一条提问：有研究就打开研究，有结果就打开结果，没算出来就把问题和原因、建议摆出来。 */
  const openQuestion = async (q: QuestionLogItem) => {
    setError(null);
    setNotice(null);
    try {
      const otherSample = Boolean(q.sample && q.sample !== sample && samples.some((x) => x.key === q.sample));
      if (q.run_id) {
        setRevisit(null);
        await openResearch(q.run_id);
        return;
      }
      opening.current++;
      if (q.study_id && q.sample && q.result_id) {
        if (!(await loadSample(q.sample, q.study_id))) return;
        setRevisit(null);
        setDepth('quick');
        setSelectedId(q.result_id);
        scrollToId('result');
        return;
      }
      if (otherSample && !(await loadSample(q.sample as string, null))) return;
      setParsed(null);
      setResearch(null);
      setDepth(q.mode === 'quick' ? 'quick' : 'research');
      setIntent('new');
      setQuestion(q.question);
      const advice = ['out_of_scope', 'needs_clarification', 'failed', 'needs_model'].includes(q.status)
        ? await api.scopeAdvice(q.sample || sample, q.question).catch(() => null)
        : null;
      setRevisit({ item: q, advice });
      scrollToId('top');
    } catch (e) {
      setError(errMsg(e, '打开记录失败'));
    }
  };

  const fu = selected && catalog
    ? followUps(selected, catalog.coverage.years, catalog.coverage.adjacent_years, catalog.companies, sample)
    : [];

  const activeModelConfigured = Boolean(modelConfig ? modelConfig.configured : catalog?.model.configured);
  const activeModelName = modelConfig ? modelConfig.model : catalog?.model.model;
  const effectiveMode: 'rule' | 'model' = mode === 'model' && activeModelConfigured ? 'model' : 'rule';

  // 可追问的对象：打开着的深入研究优先（且研究已走到可追问的状态），否则是快速回答的最新一步
  const researchFollowable = Boolean(
    research &&
      !research.scope_advice?.issues?.length &&
      (['done', 'budget_exhausted', 'needs_clarification', 'rejected'].includes(research.status) ||
        (research.status === 'cancelled' && research.results.length > 0)),
  );
  const follow: FollowTarget | null = research
    ? researchFollowable
      ? { kind: 'research', label: research.question.length > 28 ? `${research.question.slice(0, 28)}…` : research.question, full: research.question }
      : null
    : parent
      ? { kind: 'quick', label: '', plan: parent.plan, summary: parent.summary_zh, step: steps.length, viewing: selected ? steps.indexOf(selected) + 1 : undefined }
      : null;

  const submitQuestion = () => {
    // 只决定入口（季度问题走深入研究的统一计划与执行器），不决定操作；配置了模型时由模型规划（B4-R4）
    const quarterly = /季度|单季|财季|季报|季末|[一二三四五六七八九十两\d]个?季|Q[1-4]|TTM|滚动四季|滚动十二个月/i.test(question);
    if (follow && intent === 'followup') {
      if (follow.kind === 'research' && research) void startResearch(question, undefined, research.run_id);
      else if (quarterly) void startResearch(question);
      else void parse();
      return;
    }
    if (depth === 'research' || quarterly) {
      void startResearch();
      return;
    }
    // 新的快速回答：关掉正在看的研究，让方案卡片出现在主区
    if (research) setResearch(null);
    void parse(undefined, steps.length > 0 ? { asNew: true } : undefined);
  };

  const composerEl = (docked: boolean) => (
    <Composer
                  ref={composerRef}
                  value={question}
                  onChange={(v) => {
                    setQuestion(v);
                    if (parsed) setParsed(null);
                  }}
                  onSubmit={submitQuestion}
                  scopeValue={sample}
                  scopeOptions={samples}
                  onScopeChange={(next) => void changeSample(next, undefined, true)}
                  depth={depth}
                  onDepthChange={setDepth}
                  mode={effectiveMode}
                  onModeChange={setMode}
                  modelConfigured={activeModelConfigured}
                  modelName={activeModelName}
                  onOpenModelSettings={() => setModelOpen(true)}
                  parsing={parsing || researching}
                  follow={follow}
                  intent={intent}
                  onIntentChange={setIntent}
                  docked={docked}
                  hint={
                    companyHint
                      ? {
                          text: `${companyHint.name.replace(/（.*$/, '')}不在当前数据集，它在${companyHint.title}`,
                          action: '切换过去',
                          onAction: () => {
                            const h = companyHint;
                            setCompanyHint(null);
                            void changeSample(h.sample, undefined, true);
                          },
                        }
                      : null
                  }
                  modelBudget={modelBudget}
                  onModelBudgetChange={(n) => { setModelBudget(n); localStorage.setItem('fl_model_budget', String(n)); }}
                />
  );

  const planEl = (
    <PlanReview
                  parsed={parsed}
                  question={parsedQuestion}
                  stale={stale}
                  confirming={confirming}
                  busy={parsing}
                  onConfirm={confirm}
                  onDiscard={() => setParsed(null)}
                  onAnswer={(opt) => {
                    setQuestion(opt);
                    void parse(opt, parsedAsNew ? { continueNew: true } : { followup: true });
                  }}
                  onEdit={editQuestion}
                  onSwitchSample={(k, q) => void switchAndPrefill(k, q)}
                  onAsk={(q) => {
                    setQuestion(q);
                    void parse(q, parsedAsNew ? { continueNew: true } : steps.length > 0 ? { asNew: true } : undefined);
                  }}
                  onImport={() => setImportOpen(true)}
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

  const currentProject = projects.find(p => p.project_id === activeProjectId) || null;
  const renameCurrentProject = async (title: string) => {
    if (!currentProject) return;
    try {
      await api.renameResearchProject(currentProject.project_id, title, currentProject.revision);
      await loadProjects();
    } catch (e) {
      setError(errMsg(e, '重命名失败'));
    }
  };
  const archiveCurrentProject = async () => {
    if (!currentProject) return;
    try {
      const restore = currentProject.archived;
      await api.archiveResearchProject(currentProject.project_id, !restore, currentProject.revision);
      if (!restore) {
        setResearch(null);
        setActiveProjectId(null);
        setActiveEntryId(null);
      }
      setShowArchived(!restore);
      setNotice(restore ? '研究已恢复到正常目录。' : '研究已归档，可在“已归档”中恢复；原始计算记录未删除。');
      await loadProjects();
    } catch (e) {
      setError(errMsg(e, '归档状态更新失败'));
    }
  };
  const saveCurrentAs = async () => {
    if (!currentProject) return;
    const entryId = activeEntryId || research?.entry_id || currentProject.head_entry_id;
    if (!entryId) return;
    try {
      const copied = await api.saveResearchAs(currentProject.project_id, entryId);
      await loadProjects();
      await openProject(copied.project.project_id, copied.selected_entry_id);
    } catch (e) {
      setError(errMsg(e, '另存失败'));
    }
  };

  return (
    <CatalogProvider catalog={catalog}>
      <div className="app" id="top">
        <div className={`layout${sideOpen ? ' side-open' : ''}`}>
          {sideOpen && <div className="side-scrim" aria-hidden onClick={() => setSideOpen(false)} />}
          <Sidebar
            projects={projects}
            total={projectsTotal}
            projectsLoaded={projectsLoaded}
            samples={samples}
            activeProjectId={activeProjectId}
            query={projectQuery}
            onQuery={setProjectQuery}
            archived={showArchived}
            onArchived={setShowArchived}
            onOpenProject={(id) => {
              setSideOpen(false);
              void openProject(id);
            }}
            onMore={() => void loadMore()}
            onNewStudy={() => {
              setSideOpen(false);
              void newStudy();
            }}
            busy={busy}
          />

          <div className="main-col">
          <header className="topbar">
            <div className="topbar-left">
              <button
                type="button"
                className="side-toggle icon-btn"
                aria-label={sideOpen ? '收起侧栏' : '打开研究目录'}
                aria-expanded={sideOpen}
                onClick={() => setSideOpen((v) => !v)}
              >
                <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden>
                  <path d="M3 5h12M3 9h12M3 13h12" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                </svg>
              </button>
              <span className="topbar-brand" aria-hidden>
                <Brand variant="symbol" />
              </span>
            </div>
            <div className="topbar-right">
              <button type="button" className="btn btn-ghost btn-sm" onClick={() => setImportOpen(true)}>
                数据
              </button>
              <button type="button" className="btn btn-ghost btn-sm" onClick={() => setHelpOpen(true)}>
                帮助
              </button>
            </div>
          </header>
          <main className={`main${steps.length === 0 && !research && !researching ? ' home' : ''}`}>
            {switching && !booting ? (
              <div className="boot switching-view">
                <Spinner label={`正在切换到「${samples.find((x) => x.key === switching)?.title.replace(/（.*$/, '') || switching}」…`} />
                <p className="muted small">第一次打开某个数据集需要把它导入本地数据库，之后会很快。</p>
              </div>
            ) : booting ? (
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

                {revisit && (
                  <section className="card revisit" aria-label="之前的提问">
                    <header className="card-head">
                      <div>
                        <div className="eyebrow">之前的提问 · {Q_STATUS[revisit.item.status]?.text || revisit.item.status}</div>
                        <h2 className="card-title">
                          {revisit.item.status === 'awaiting_confirmation'
                            ? '这个问题还没有确认计算'
                            : revisit.item.status === 'submitted'
                              ? '这个问题还没有处理完'
                              : '这个问题上次没有算出结果'}
                        </h2>
                        <p className="card-desc question-echo">“{revisit.item.question}”</p>
                      </div>
                    </header>
                    {revisit.advice && revisit.advice.issues.length > 0 ? (
                      <ScopeAdvice
                        advice={revisit.advice}
                        onSwitch={(k, q) => void switchAndPrefill(k, q)}
                        onAsk={(q) => {
                          setRevisit(null);
                          setQuestion(q);
                          void (revisit.item.mode === 'quick' ? parse(q, steps.length > 0 ? { asNew: true } : undefined) : startResearch(q));
                        }}
                        onImport={() => setImportOpen(true)}
                      />
                    ) : (
                      revisit.item.detail &&
                      revisit.item.status !== 'awaiting_confirmation' && <p className="muted">原因：{revisit.item.detail}</p>
                    )}
                    <p className="muted small">问题已填回下方输入框，可以修改后重新提交。</p>
                    <div className="plan-actions end">
                      <button type="button" className="btn btn-ghost btn-sm" onClick={() => setRevisit(null)}>
                        关闭
                      </button>
                    </div>
                  </section>
                )}
                {researching && !jobToken && <Spinner label="正在打开已核验的结果…" />}
                {researching && jobToken && (
                  <div id={research ? undefined : "research"}>
                    <ResearchPending key={jobToken} startedAt={researchStarted} token={jobToken} budget={research?.budget?.model_calls ?? modelBudget} />
                  </div>
                )}
                {research && (
                  <div id="research">
                    <ResearchView
                      record={research}
                      busy={researching || updating}
                      key={research.run_id}
                      onParent={openResearch}
                      onUpdate={() => void updateResearch()}
                      project={currentProject}
                      onOpenEntry={currentProject ? (entryId) => void openProject(currentProject.project_id, entryId) : undefined}
                      onSaveAs={currentProject ? () => void saveCurrentAs() : undefined}
                      onArchive={currentProject ? () => void archiveCurrentProject() : undefined}
                      onRename={currentProject ? renameCurrentProject : undefined}
                      onFollow={(q) => void startResearch(q, undefined, research.run_id)}
                      onConfirm={() => void actResearch('confirm')}
                      onConfirmAll={() => void actResearch('confirm', true)}
                      onDecline={() => void actResearch('decline')}
                      onAnswer={(opt) => void startResearch(opt, undefined, research.run_id)}
                      onClose={() => { setResearch(null); setDepth('quick'); }}
                      onOpenModelSettings={() => setModelOpen(true)}
                      onOfflineRetry={() => void startResearch(research.question, 'rule', research.parent_run_id || undefined)}
                      onSwitchSample={(k, q) => void switchAndPrefill(k, q)}
                      onAsk={(q) => {
                        setQuestion(q);
                        void startResearch(q);
                      }}
                      onImport={() => setImportOpen(true)}
                      onExtendBudget={() => void extendBudget()}
                      sampleTitle={samples.find((x) => x.key === research.sample)?.title}
                    />
                  </div>
                )}

                {research && steps.length === 0 ? (
                  composerEl(true)
                ) : steps.length === 0 ? (
                  <>
                    <Welcome
                      composer={composerEl(false)}
                      showExamples={!parsed && !stale && !revisit && projectsLoaded && projectsTotal === 0}
                      onPick={pickExample}
                      modelConfigured={activeModelConfigured}
                      mode={effectiveMode}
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

                {selected && !research && !researching && (
                  <QuickResult
                    busy={busy}
                    onDeepen={deepen}
                    view={{ ex: selected, stepNo: selectedNo, steps, isLatest: selected === parent,
                            followUpList: fu, onFollowUp: pickFollowUp }}
                    checks={{ batches, agentRun, modelConfigured: activeModelConfigured,
                              onOpenModelSettings: () => setModelOpen(true), runningChecks, runningAgent,
                              agentStatus, onRunChecks: runChecks, onRunAgent: runAgent, onCancelAgent: cancelAgent }}
                    download={{ exported, fresh, exporting, stepCount: steps.length, onExport: doExport }}
                  />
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
          }}
        />
      </div>
    </CatalogProvider>
  );
}
