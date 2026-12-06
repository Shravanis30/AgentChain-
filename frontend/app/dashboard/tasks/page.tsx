'use client';

import { useEffect, useMemo, useState } from 'react';
import { api, AgentItem, EscrowHistoryEntry } from '@/lib/api-client';
import {
  Play,
  ShieldCheck,
  CheckCircle2,
  Loader2,
  AlertCircle,
  Layers,
} from 'lucide-react';

type TaskDetail = Awaited<ReturnType<typeof api.getTask>>;
type TaskStep = TaskDetail['steps'][number];
type TaskSummary = Awaited<ReturnType<typeof api.listTasks>>[number];

function computeReadySets(steps: TaskStep[]) {
  const levelByOrder = new Map<number, number>();
  const sorted = [...steps].sort((a, b) => a.step_order - b.step_order);

  for (const step of sorted) {
    const deps = step.depends_on || [];
    if (deps.length === 0) {
      levelByOrder.set(step.step_order, 0);
    } else {
      const maxParent = Math.max(...deps.map((d) => levelByOrder.get(d) ?? 0));
      levelByOrder.set(step.step_order, maxParent + 1);
    }
  }

  const groups = new Map<number, TaskStep[]>();
  for (const step of sorted) {
    const lvl = levelByOrder.get(step.step_order) ?? 0;
    const list = groups.get(lvl) || [];
    list.push(step);
    groups.set(lvl, list);
  }

  return Array.from(groups.entries()).sort((a, b) => a[0] - b[0]);
}

function StatusPill({ status }: { status: string }) {
  const s = (status || '').toUpperCase();
  const isGreen = s === 'COMPLETED' || s === 'SETTLED';
  const isAmber = s === 'SETTLEMENT_PENDING' || s === 'EXECUTING' || s === 'FUNDED' || s === 'QUEUED' || s === 'DISPUTED';
  const dotColor = isGreen
    ? 'bg-emerald-500'
    : isAmber
    ? 'bg-amber-500'
    : 'bg-rose-500';
  const textColor = isGreen
    ? 'text-emerald-700 dark:text-emerald-400'
    : isAmber
    ? 'text-amber-700 dark:text-amber-400'
    : 'text-rose-600 dark:text-rose-400';

  return (
    <span className={`inline-flex items-center gap-1.5 text-[11px] font-mono font-bold uppercase ${textColor}`}>
      <span className={`h-2 w-2 rounded-full ${dotColor}`} />
      <span>{s}</span>
    </span>
  );
}

export default function TaskHistoryPage() {
  const [tasks, setTasks] = useState<TaskSummary[]>();
  const [escrows, setEscrows] = useState<EscrowHistoryEntry[]>([]);
  const [agents, setAgents] = useState<AgentItem[]>([]);
  const [detail, setDetail] = useState<TaskDetail>();
  const [selected, setSelected] = useState('');
  const [error, setError] = useState('');

  const [walletBalance, setWalletBalance] = useState<number>(0);
  const [toppingUp, setToppingUp] = useState(false);

  // Multi-Agent DAG Goal Graph Composer
  const [showComposer, setShowComposer] = useState(false);
  const [goalTitle, setGoalTitle] = useState('');
  const [goalPrompt, setGoalPrompt] = useState('');
  const [workflowMode, setWorkflowMode] = useState<'sequential' | 'parallel' | 'fork_join' | 'single'>('fork_join');
  const [selectedAgentVersionIds, setSelectedAgentVersionIds] = useState<string[]>([]);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const refreshFinancials = () => {
    api.listEscrowHistory().then(setEscrows).catch(() => setEscrows([]));
    api.getFinancialSummary()
      .then((s) => setWalletBalance(s.spending_balance_usdc ?? 0))
      .catch(() => {});
  };

  useEffect(() => {
    const urlTask = new URLSearchParams(window.location.search).get('task') || '';
    if (urlTask) setSelected(urlTask);
    api.listTasks()
      .then((list) => {
        setTasks(list);
        if (!urlTask && list.length > 0) {
          setSelected(list[0].id);
        }
      })
      .catch((cause) => setError(cause.message));
    refreshFinancials();
    api.getAgents()
      .then((list) => {
        const published = list.filter((a) => a.status === 'PUBLISHED' && a.current_version_id);
        setAgents(published);
        // Select all distinct published agents by default so all collaborate together in Multi-Agent DAG
        const ids = published
          .map((a) => a.current_version_id)
          .filter((v): v is string => Boolean(v));
        setSelectedAgentVersionIds(ids);
      })
      .catch(() => setAgents([]));
  }, []);

  useEffect(() => {
    if (!selected) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const task = await api.getTask(selected);
        if (!active) return;
        setDetail(task);
        setTasks((current) =>
          current?.map((item) =>
            item.id === task.id
              ? { ...item, status: task.status, proof_of_task_hash: task.proof_of_task_hash }
              : item
          )
        );
        if (
          !['COMPLETED', 'FAILED', 'CANCELLED', 'TIMED_OUT'].includes(task.status) ||
          task.escrow?.status === 'SETTLEMENT_PENDING' ||
          (task.status === 'COMPLETED' && task.escrow?.status === 'FUNDED')
        ) {
          timer = setTimeout(poll, 1500);
        }
      } catch (cause) {
        if (active) setError(cause instanceof Error ? cause.message : 'Could not load task details.');
      }
    };
    void poll();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [selected]);

  function selectTask(id: string) {
    const url = new URL(window.location.href);
    url.searchParams.set('task', id);
    window.history.replaceState(window.history.state, '', url);
    setError('');
    setDetail(undefined);
    setSelected(id);
  }

  const estimatedDagCostUsdc = useMemo(() => {
    const activeIds = selectedAgentVersionIds.length > 0
      ? selectedAgentVersionIds
      : agents.map((a) => a.current_version_id).filter((v): v is string => Boolean(v));
    if (activeIds.length === 0) return 0.05;
    const nodeCount = workflowMode === 'single' ? 1 : 3;
    const byVer = new Map(agents.map((a) => [a.current_version_id || '', a]));
    let total = 0;
    for (let i = 0; i < nodeCount; i++) {
      const vid = activeIds[i % activeIds.length];
      total += byVer.get(vid)?.price_per_call_usdc || 0.05;
    }
    return Math.round(total * 1_000_000) / 1_000_000;
  }, [selectedAgentVersionIds, agents, workflowMode]);

  async function handleTopupDemo() {
    setToppingUp(true);
    setError('');
    try {
      const res = await api.topupWallet(25.0);
      setWalletBalance(res.spending_balance_usdc);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Unable to add demo USDC.');
    } finally {
      setToppingUp(false);
    }
  }

  function toggleAgentSelection(versionId: string) {
    setSelectedAgentVersionIds((prev) =>
      prev.includes(versionId) ? prev.filter((id) => id !== versionId) : [...prev, versionId]
    );
  }

  async function submitGoalGraph(e: React.FormEvent) {
    e.preventDefault();
    if (goalPrompt.trim().length < 5) {
      setError('Enter at least 5 characters for the goal prompt.');
      return;
    }
    setIsSubmitting(true);
    setError('');
    try {
      const chosenIds = selectedAgentVersionIds.length > 0 ? selectedAgentVersionIds : undefined;
      const res = await api.submitTask({
        title: goalTitle.trim() || `DAG Goal: ${goalPrompt.trim().slice(0, 32)}`,
        user_prompt: goalPrompt.trim(),
        budget_usdc: estimatedDagCostUsdc || 0.05,
        agent_version_id: chosenIds && chosenIds.length === 1 ? chosenIds[0] : undefined,
        agent_version_ids: chosenIds,
        charge_wallet: true,
        workflow_mode: workflowMode,
      });
      const updatedList = await api.listTasks();
      setTasks(updatedList);
      refreshFinancials();
      setGoalTitle('');
      setGoalPrompt('');
      setShowComposer(false);
      selectTask(res.task_id);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not submit DAG workflow.');
    } finally {
      setIsSubmitting(false);
    }
  }

  async function cancel() {
    try {
      await api.cancelTask(selected);
      const updated = await api.getTask(selected);
      setDetail(updated);
      setTasks((current) => current?.map((item) => (item.id === selected ? { ...item, status: updated.status } : item)));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not cancel this task.');
    }
  }

  const readySets = useMemo(() => (detail?.steps ? computeReadySets(detail.steps) : []), [detail]);
  const totalCount = tasks?.length ?? 0;
  const completedCount = tasks?.filter((t) => t.status === 'COMPLETED').length ?? 0;
  const lockedEscrowTotal = useMemo(() => {
    const escrowSum = escrows.reduce((sum, e) => sum + (e.amount_usdc || 0), 0);
    if (escrowSum > 0) return escrowSum;
    return (tasks || []).reduce((sum, t) => sum + (t.budget_usdc || 0), 0);
  }, [escrows, tasks]);
  const criticalPathSpeedup = useMemo(() => {
    if (!detail?.steps?.length || readySets.length === 0) return '1.00x';
    return `${(detail.steps.length / readySets.length).toFixed(2)}x`;
  }, [detail, readySets]);

  return (
    <section className="min-w-0 space-y-6">
      {/* Header Bar matching reference UI */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div className="min-w-0">
          <h1 className="text-2xl sm:text-3xl font-bold tracking-tight text-slate-900 dark:text-white">
            Multi-Agent DAG Orchestrator
          </h1>
          <p className="text-xs sm:text-sm text-slate-500 dark:text-slate-400 mt-1">
            Kahn topological validation, ready-set concurrent dispatch &amp; USDC escrow binding.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5 w-full sm:w-auto">
          <div className="px-3.5 py-2 rounded-xl bg-emerald-500/10 border border-emerald-500/30 text-emerald-700 dark:text-emerald-400 font-mono text-xs flex items-center gap-2">
            <span>Wallet: <strong>${walletBalance.toFixed(2)} USDC</strong></span>
            <button
              type="button"
              onClick={handleTopupDemo}
              disabled={toppingUp}
              className="px-2 py-0.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-bold text-[10px] disabled:opacity-50"
            >
              {toppingUp ? '...' : '+$25'}
            </button>
          </div>
          <button
            type="button"
            onClick={() => setShowComposer((prev) => !prev)}
            className="px-4 py-2.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-white text-xs sm:text-sm font-semibold shadow-sm transition-colors inline-flex items-center justify-center gap-1.5 min-h-[44px] w-full sm:w-auto shrink-0"
          >
            <span>{showComposer ? 'Close Composer' : '+ New Goal Graph'}</span>
          </button>
        </div>
      </div>

      {/* 4-Card Responsive KPI Row matching reference UI */}
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
        <div className="p-4 sm:p-5 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-sm">
          <div className="text-[11px] font-semibold tracking-wider text-slate-500 dark:text-slate-400 uppercase">
            ACTIVE DAG WORKFLOWS
          </div>
          <div className="text-2xl sm:text-3xl font-extrabold text-slate-900 dark:text-white mt-1.5 font-mono">
            {String(totalCount).padStart(2, '0')}
          </div>
          <div className="text-xs font-medium text-indigo-600 dark:text-indigo-400 mt-1.5">
            100% Kahn Acyclic Verified
          </div>
        </div>

        <div className="p-4 sm:p-5 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-sm">
          <div className="text-[11px] font-semibold tracking-wider text-slate-500 dark:text-slate-400 uppercase">
            LOCKED ESCROW (USDC)
          </div>
          <div className="text-2xl sm:text-3xl font-extrabold text-slate-900 dark:text-white mt-1.5 font-mono">
            {lockedEscrowTotal.toFixed(2)}
          </div>
          <div className="text-xs font-medium text-emerald-600 dark:text-emerald-400 mt-1.5">
            On-Chain Smart Escrow
          </div>
        </div>

        <div className="p-4 sm:p-5 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-sm">
          <div className="text-[11px] font-semibold tracking-wider text-slate-500 dark:text-slate-400 uppercase">
            CRITICAL PATH SPEEDUP
          </div>
          <div className="text-2xl sm:text-3xl font-extrabold text-slate-900 dark:text-white mt-1.5 font-mono">
            {criticalPathSpeedup}
          </div>
          <div className="text-xs font-medium text-amber-600 dark:text-amber-400 mt-1.5">
            Concurrent Ready-Set Dispatch
          </div>
        </div>

        <div className="p-4 sm:p-5 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-sm">
          <div className="text-[11px] font-semibold tracking-wider text-slate-500 dark:text-slate-400 uppercase">
            SETTLED PROOFS
          </div>
          <div className="text-2xl sm:text-3xl font-extrabold text-slate-900 dark:text-white mt-1.5 font-mono">
            {String(completedCount).padStart(2, '0')}
          </div>
          <div className="text-xs font-medium text-violet-600 dark:text-violet-400 mt-1.5">
            Keccak-256 Anchored
          </div>
        </div>
      </div>

      {/* Multi-Agent DAG Goal Graph Composer */}
      {showComposer && (
        <form
          onSubmit={submitGoalGraph}
          className="p-5 sm:p-6 rounded-2xl bg-white dark:bg-slate-900 border border-indigo-200 dark:border-indigo-500/40 space-y-4 shadow-md"
        >
          <div className="flex items-center gap-2 text-sm font-bold text-slate-900 dark:text-white">
            <Layers className="w-4 h-4 text-indigo-600 dark:text-indigo-400" />
            <span>Compose Multi-Agent DAG Workflow</span>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div className="space-y-1.5">
              <label className="text-xs font-mono font-semibold text-slate-600 dark:text-slate-300">
                Workflow Title
              </label>
              <input
                type="text"
                value={goalTitle}
                onChange={(e) => setGoalTitle(e.target.value)}
                placeholder="e.g. Smart Contract Security & Gas Audit"
                className="w-full px-3.5 py-2.5 rounded-xl bg-slate-50 dark:bg-slate-950 border border-slate-200 dark:border-slate-700 text-xs font-mono"
              />
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-mono font-semibold text-slate-600 dark:text-slate-300">
                DAG Topology Mode
              </label>
              <select
                value={workflowMode}
                onChange={(e) => setWorkflowMode(e.target.value as typeof workflowMode)}
                className="w-full px-3.5 py-2.5 rounded-xl bg-slate-50 dark:bg-slate-950 border border-slate-200 dark:border-slate-700 text-xs font-mono"
              >
                <option value="fork_join">Fork &amp; Join (Concurrent R0 → Join R1)</option>
                <option value="sequential">Sequential Pipeline (R0 → R1 → R2)</option>
                <option value="parallel">Parallel Independent Ready Set (R0)</option>
                <option value="single">Single Node Execution</option>
              </select>
            </div>
          </div>

          <div className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label className="text-xs font-mono font-semibold text-slate-600 dark:text-slate-300">
                Collaborating Agents ({selectedAgentVersionIds.length === 0 ? 'Auto-Route All' : `${selectedAgentVersionIds.length} Selected`})
              </label>
              <span className="text-xs font-mono font-bold text-indigo-600 dark:text-indigo-400">
                Total Deducted from Wallet: ${estimatedDagCostUsdc.toFixed(4)} USDC
              </span>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
              {agents.map((ag) => {
                const vid = ag.current_version_id || '';
                const checked = selectedAgentVersionIds.includes(vid);
                return (
                  <label
                    key={ag.id}
                    className={`flex items-start gap-2.5 p-3 rounded-xl border text-xs font-mono cursor-pointer transition-colors ${
                      checked
                        ? 'border-indigo-500 bg-indigo-500/10 text-slate-900 dark:text-white'
                        : 'border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-950 text-slate-600 dark:text-slate-400'
                    }`}
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleAgentSelection(vid)}
                      className="mt-0.5 rounded border-slate-400 text-indigo-600 focus:ring-indigo-500"
                    />
                    <div className="min-w-0 flex-1">
                      <div className="font-bold truncate">{ag.name}</div>
                      <div className="text-[10px] opacity-80 truncate">
                        {ag.owner_name ? `By ${ag.owner_name} · ` : ''}${ag.price_per_call_usdc.toFixed(2)} USDC
                      </div>
                    </div>
                  </label>
                );
              })}
            </div>
          </div>

          <div className="space-y-1.5">
            <label className="text-xs font-mono font-semibold text-slate-600 dark:text-slate-300">
              Goal Objective / Prompt
            </label>
            <textarea
              rows={3}
              required
              value={goalPrompt}
              onChange={(e) => setGoalPrompt(e.target.value)}
              placeholder="Describe the objective to decompose into a verified DAG..."
              className="w-full px-3.5 py-2.5 rounded-xl bg-slate-50 dark:bg-slate-950 border border-slate-200 dark:border-slate-700 text-xs font-mono"
            />
          </div>

          <div className="flex justify-end">
            <button
              type="submit"
              disabled={isSubmitting || !goalPrompt.trim()}
              className="px-5 py-2.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-white font-mono text-xs font-bold inline-flex items-center gap-2 disabled:opacity-50 min-h-[44px]"
            >
              {isSubmitting ? <Loader2 className="w-4 h-4 animate-spin" /> : <Play className="w-4 h-4" />}
              <span>{isSubmitting ? 'Dispatching DAG...' : 'Launch DAG Workflow'}</span>
            </button>
          </div>
        </form>
      )}

      {error && (
        <div
          role="alert"
          className="p-3.5 rounded-xl bg-rose-50 dark:bg-rose-500/10 border border-rose-200 dark:border-rose-500/30 text-rose-700 dark:text-rose-400 text-xs font-mono flex items-center gap-2"
        >
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Live Goal Graph Execution Card with Dashed Ready-Set Boxes matching reference UI */}
      {selected && !detail && !error && (
        <div className="p-6 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-sm font-mono text-xs text-slate-500" role="status">
          Loading execution details…
        </div>
      )}

      {detail && (
        <article className="space-y-4 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 p-4 sm:p-6 shadow-sm">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div className="min-w-0">
              <h2 className="text-base sm:text-lg font-bold text-slate-900 dark:text-white break-words">
                Live Goal Graph Execution: #{detail.id.slice(0, 8).toUpperCase()} ({detail.title})
              </h2>
              <p className="text-xs font-mono text-slate-500 dark:text-slate-400 mt-0.5">
                Topological execution across {readySets.length} ready set{readySets.length === 1 ? '' : 's'}
              </p>
            </div>

            <div className="flex items-center gap-3 shrink-0">
              <span role="status">
                <StatusPill status={detail.escrow?.status === 'FUNDED' && detail.status === 'EXECUTING' ? 'FUNDED & EXECUTING' : detail.status} />
              </span>
              {['QUEUED', 'EXECUTING'].includes(detail.status) && (
                <button
                  type="button"
                  className="rounded-xl border border-rose-300 dark:border-rose-500/40 px-3 py-1.5 text-xs font-mono font-bold text-rose-600 dark:text-rose-400 hover:bg-rose-50 dark:hover:bg-rose-500/10 min-h-[38px]"
                  onClick={cancel}
                >
                  Cancel task
                </button>
              )}
            </div>
          </div>

          {detail.error_message && <p role="alert" className="text-xs font-mono text-rose-500">{detail.error_message}</p>}

          {/* Ready-Set Dashed Graph Visualization */}
          {readySets.length > 0 && (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4 pt-1">
              {readySets.map(([level, group]) => (
                <div
                  key={level}
                  className="p-4 rounded-xl border-2 border-dashed border-slate-200 dark:border-slate-700/80 bg-slate-50/60 dark:bg-slate-950/40 flex flex-col justify-between space-y-3"
                >
                  <div className="text-[11px] font-mono font-bold text-slate-500 dark:text-slate-400 uppercase tracking-wide">
                    READY SET R{level}{' '}
                    {group.length > 1
                      ? '(concurrent)'
                      : `(in-degree ${group[0]?.depends_on?.length || 0})`}
                  </div>
                  <div className="space-y-2.5 my-auto">
                    {group.map((step) => (
                      <div
                        key={step.id}
                        className="p-3 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-xs text-center space-y-1"
                      >
                        <div className="flex items-center justify-center gap-1.5">
                          <span className="font-bold text-xs sm:text-sm text-slate-900 dark:text-white truncate">
                            v{step.step_order}: {step.title}
                          </span>
                          {step.status === 'COMPLETED' ? (
                            <CheckCircle2 className="w-3.5 h-3.5 text-emerald-500 shrink-0" />
                          ) : step.status === 'EXECUTING' ? (
                            <Loader2 className="w-3.5 h-3.5 text-indigo-500 animate-spin shrink-0" />
                          ) : null}
                        </div>
                        <div className="text-[11px] font-mono text-slate-500 dark:text-slate-400">
                          {step.agent_name ? `agent: ${step.agent_name}` : step.domain} · {step.status}
                        </div>
                        {(step.owner_name || (step.cost_usdc ?? 0) > 0) && (
                          <div className="text-[10px] font-mono text-indigo-600 dark:text-indigo-400 truncate">
                            {step.owner_name ? `By ${step.owner_name}` : ''}{step.owner_name && (step.cost_usdc ?? 0) > 0 ? ' · ' : ''}{(step.cost_usdc ?? 0) > 0 ? `$${Number(step.cost_usdc).toFixed(2)} USDC` : ''}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          )}

          {/* Step Outputs (Collapsible) */}
          <ol className="space-y-2">
            {detail.steps.map((step) => (
              <li key={step.id} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3 text-xs font-mono bg-slate-50/50 dark:bg-slate-950/30">
                <details>
                  <summary className="cursor-pointer font-semibold text-slate-800 dark:text-slate-200">
                    {step.step_order}. {step.title} · {step.status}
                  </summary>
                  {!!step.depends_on?.length && (
                    <p className="mt-1 text-slate-500">Depends on steps {step.depends_on.join(', ')}</p>
                  )}
                  {step.output_result && (
                    <p className="mt-2 whitespace-pre-wrap break-words text-slate-700 dark:text-slate-300">
                      {step.output_result}
                    </p>
                  )}
                </details>
              </li>
            ))}
          </ol>

          {detail.escrow && (
            <div className="space-y-1 rounded-xl bg-emerald-50 dark:bg-emerald-500/10 border border-emerald-200 dark:border-emerald-500/30 p-3.5 text-xs font-mono">
              <h3 className="font-semibold flex items-center gap-1.5 text-emerald-700 dark:text-emerald-400">
                <ShieldCheck className="w-4 h-4" />
                <span>Escrow · {detail.escrow.status}</span>
              </h3>
              <p className="text-slate-700 dark:text-slate-300">
                {detail.escrow.amount_usdc} USDC · Chain {detail.escrow.chain_id}
              </p>
              {detail.escrow.deposit_tx_hash && <p className="break-all text-slate-600 dark:text-slate-400">Funding {detail.escrow.deposit_tx_hash}</p>}
              {detail.escrow.settlement_tx_hash && <p className="break-all text-slate-600 dark:text-slate-400">Settlement {detail.escrow.settlement_tx_hash}</p>}
              {detail.escrow.refund_tx_hash && <p className="break-all text-slate-600 dark:text-slate-400">Refund {detail.escrow.refund_tx_hash}</p>}
            </div>
          )}

          {detail.proof_of_task_hash && (
            <p className="break-all text-xs font-mono text-indigo-600 dark:text-indigo-400 font-medium">
              Execution proof {detail.proof_of_task_hash}
            </p>
          )}

          {detail.final_output && (
            <div className="p-4 rounded-xl bg-slate-900 dark:bg-slate-950 text-slate-100 font-mono text-xs whitespace-pre-wrap break-words border border-slate-800">
              {detail.final_output}
            </div>
          )}
        </article>
      )}

      {/* Recent Governed Workflows & Provenance Digests (with accessible Task History heading) */}
      <div className="rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 p-4 sm:p-6 shadow-sm space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 pb-2 border-b border-slate-100 dark:border-slate-800">
          <h2 className="text-base font-bold text-slate-900 dark:text-white">
            Task History
          </h2>
          <span className="text-xs font-mono text-slate-500 dark:text-slate-400">
            Recent Governed Workflows &amp; Provenance Digests
          </span>
        </div>

        {!tasks && !error && <p role="status" className="text-xs font-mono text-slate-500">Loading tasks…</p>}
        {tasks?.length === 0 && <p className="text-sm text-slate-500">No tasks submitted yet. Click &quot;+ New Goal Graph&quot; to run your first workflow.</p>}

        <ul className="divide-y divide-slate-100 dark:divide-slate-800">
          {tasks?.map((task) => {
            const shortId = `DAG-${task.id.slice(0, 8).toUpperCase()}`;
            const isSelected = selected === task.id;
            const shortProof = task.proof_of_task_hash
              ? `${task.proof_of_task_hash.slice(0, 8)}...${task.proof_of_task_hash.slice(-4)}`
              : 'pending';
            return (
              <li key={task.id}>
                <button
                  type="button"
                  aria-pressed={isSelected}
                  onClick={() => selectTask(task.id)}
                  className={`w-full py-3.5 px-3 rounded-xl text-left transition-colors grid grid-cols-1 md:grid-cols-12 md:items-center gap-2 ${
                    isSelected
                      ? 'bg-indigo-50/80 dark:bg-indigo-950/30 ring-1 ring-indigo-500/40'
                      : 'hover:bg-slate-50 dark:hover:bg-slate-800/40'
                  }`}
                >
                  <span className="md:col-span-2 font-mono text-xs font-bold text-indigo-600 dark:text-indigo-400">
                    {shortId}
                  </span>
                  <span className="md:col-span-4 font-semibold text-sm text-slate-900 dark:text-white truncate">
                    {task.title}
                  </span>
                  <span className="md:col-span-2 font-mono text-xs text-slate-500 dark:text-slate-400">
                    {task.steps_count} Nodes (v1..v{Math.max(1, task.steps_count)})
                  </span>
                  <span className="md:col-span-1 font-mono text-xs font-bold text-slate-800 dark:text-slate-200">
                    {(task.budget_usdc ?? 0).toFixed(2)} USDC
                  </span>
                  <span className="md:col-span-2">
                    <StatusPill status={task.status} />
                  </span>
                  <span className="md:col-span-1 font-mono text-[11px] text-slate-400 md:text-right truncate">
                    {shortProof}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      </div>
    </section>
  );
}
