'use client';

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { useTheme } from 'next-themes';
import {
  ArrowLeft,
  Bot,
  CheckCircle2,
  Clock,
  Loader2,
  Menu,
  MessageSquarePlus,
  Moon,
  Send,
  ShieldCheck,
  Sparkles,
  Sun,
  User,
  Wallet,
  X,
} from 'lucide-react';
import { fetchAgentProfile, MarketplaceAgentDetail } from '@/lib/api/marketplace';
import { AgentSubscriptionStatus, api } from '@/lib/api-client';
import { useAuth } from '@/hooks/useAuth';

type TaskDetail = Awaited<ReturnType<typeof api.getTask>>;
type TaskListEntry = Awaited<ReturnType<typeof api.listTasks>>[number];

interface ChatTurn {
  id: string;
  title: string;
  prompt: string;
  status: string;
  output?: string | null;
  error?: string | null;
  proofHash?: string | null;
  steps?: TaskDetail['steps'];
  createdAt?: string;
}

function formatCountdown(totalSeconds: number): string {
  const s = Math.max(0, Math.floor(totalSeconds));
  const hrs = Math.floor(s / 3600);
  const mins = Math.floor((s % 3600) / 60);
  const secs = s % 60;
  return `${String(hrs).padStart(2, '0')}h ${String(mins).padStart(2, '0')}m ${String(secs).padStart(2, '0')}s`;
}

function buildStarterPrompts(agent: MarketplaceAgentDetail | null): string[] {
  if (!agent) return [];
  const cat = (agent.category || '').toLowerCase();
  if (cat.includes('security') || agent.system_instructions?.toLowerCase().includes('solidity')) {
    return [
      'Audit an ERC-20 escrow release flow for reentrancy and access-control risks.',
      'Explain how SafeERC20 and ReentrancyGuard protect marketplace payouts.',
      'Summarize the 85% developer / 10% staker / 5% DAO split security guarantees.',
    ];
  }
  if (cat.includes('research')) {
    return [
      'Summarize the main advantages of Kahn topological DAG scheduling in 4 bullets.',
      'Create a concise research brief comparing on-chain escrow vs off-chain payouts.',
      'List key verification checkpoints before deploying an autonomous AI agent.',
    ];
  }
  return [
    `What capabilities does ${agent.name} support?`,
    'Help me break down this objective into clear, actionable steps.',
    'Generate a concise executive summary with key recommendations.',
  ];
}

export default function AgentChatWorkspacePage() {
  const params = useParams();
  const agentId = (params?.id as string) || '';
  const { isAuthenticated, isLoading: authLoading, user } = useAuth();
  const { theme, setTheme } = useTheme();
  const [mounted, setMounted] = useState(false);

  const [agent, setAgent] = useState<MarketplaceAgentDetail | null>(null);
  const [subscription, setSubscription] = useState<AgentSubscriptionStatus | null>(null);
  const [remainingSeconds, setRemainingSeconds] = useState<number>(0);

  const [historyTasks, setHistoryTasks] = useState<TaskListEntry[]>([]);
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [selectedHistoryId, setSelectedHistoryId] = useState<string | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);

  const [promptInput, setPromptInput] = useState('');
  const [workflowMode, setWorkflowMode] = useState<'single' | 'sequential' | 'fork_join' | 'parallel'>('single');
  const [activeTaskId, setActiveTaskId] = useState<string | null>(null);
  const [isSending, setIsSending] = useState(false);
  const [releasingId, setReleasingId] = useState<string | null>(null);
  const [statusBanner, setStatusBanner] = useState<string | null>(null);

  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setMounted(true);
  }, []);

  const loadSubscription = useCallback(async () => {
    if (!agentId || !isAuthenticated) return;
    try {
      const sub = await api.getAgentSubscription(agentId);
      setSubscription(sub);
      setRemainingSeconds(sub.remaining_seconds || 0);
    } catch {
      setSubscription(null);
      setRemainingSeconds(0);
    }
  }, [agentId, isAuthenticated]);

  const loadHistory = useCallback(async () => {
    if (!agentId || !isAuthenticated) return;
    try {
      const rows = await api.listTasks(agentId);
      setHistoryTasks(rows);
      // Hydrate latest conversation turns in chronological order
      const hydrated: ChatTurn[] = [...rows]
        .slice(0, 12)
        .reverse()
        .map((t) => ({
          id: t.id,
          title: t.title,
          prompt: t.user_prompt || t.title,
          status: t.status,
          output: t.final_output,
          error: t.error_message,
          proofHash: t.proof_of_task_hash,
          createdAt: t.created_at,
        }));
      setTurns(hydrated);
      const running = hydrated.find((t) =>
        ['QUEUED', 'EXECUTING', 'RUNNING', 'VERIFYING', 'SETTLING'].includes(t.status)
      );
      if (running) {
        setActiveTaskId((prev) => prev || running.id);
      }
    } catch {
      setHistoryTasks([]);
    }
  }, [agentId, isAuthenticated]);

  useEffect(() => {
    if (!agentId) return;
    fetchAgentProfile(agentId).then(setAgent).catch(() => setAgent(null));
  }, [agentId]);

  useEffect(() => {
    if (isAuthenticated) {
      void loadSubscription();
      void loadHistory();
    }
  }, [isAuthenticated, loadSubscription, loadHistory]);

  // Live 1-second subscription countdown timer
  useEffect(() => {
    if (!subscription?.has_active_subscription || !subscription.expires_at) return;
    const expiryMs = new Date(subscription.expires_at).getTime();
    const tick = () => {
      const diff = Math.max(0, Math.floor((expiryMs - Date.now()) / 1000));
      setRemainingSeconds(diff);
    };
    tick();
    const id = setInterval(tick, 1000);
    return () => clearInterval(id);
  }, [subscription?.has_active_subscription, subscription?.expires_at]);

  // Poll active running task
  useEffect(() => {
    if (!activeTaskId) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    let transientErrors = 0;
    const poll = async () => {
      try {
        const detail = await api.getTask(activeTaskId);
        if (!active) return;
        transientErrors = 0;
        setTurns((prev) =>
          prev.map((turn) =>
            turn.id === detail.id
              ? {
                  ...turn,
                  status: detail.status,
                  output: detail.final_output,
                  error: detail.error_message,
                  proofHash: detail.proof_of_task_hash,
                  steps: detail.steps,
                }
              : turn
          )
        );
        if (['COMPLETED', 'FAILED', 'CANCELLED', 'TIMED_OUT'].includes(detail.status)) {
          setIsSending(false);
          setActiveTaskId(null);
          void loadHistory();
          void loadSubscription();
          return;
        }
        timer = setTimeout(poll, 1000);
      } catch (err) {
        if (!active) return;
        transientErrors += 1;
        if (transientErrors < 12) {
          timer = setTimeout(poll, 2000);
          return;
        }
        setIsSending(false);
        setActiveTaskId(null);
        setStatusBanner(err instanceof Error ? err.message : 'Unable to poll task status.');
      }
    };
    void poll();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [activeTaskId, loadHistory, loadSubscription]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [turns.length, isSending]);

  const handleSelectSavedRun = async (task: TaskListEntry) => {
    setSelectedHistoryId(task.id);
    setDrawerOpen(false);
    try {
      const detail = await api.getTask(task.id);
      const turn: ChatTurn = {
        id: detail.id,
        title: detail.title,
        prompt: detail.user_prompt,
        status: detail.status,
        output: detail.final_output,
        error: detail.error_message,
        proofHash: detail.proof_of_task_hash,
        steps: detail.steps,
        createdAt: detail.created_at,
      };
      setTurns([turn]);
    } catch {
      setTurns([
        {
          id: task.id,
          title: task.title,
          prompt: task.user_prompt || task.title,
          status: task.status,
          output: task.final_output,
          error: task.error_message,
          proofHash: task.proof_of_task_hash,
          createdAt: task.created_at,
        },
      ]);
    }
  };

  const handleNewChat = () => {
    setSelectedHistoryId(null);
    setTurns([]);
    setDrawerOpen(false);
  };

  const handleSendMessage = async (e?: React.FormEvent, overridePrompt?: string) => {
    e?.preventDefault();
    const prompt = (overridePrompt ?? promptInput).trim();
    if (!prompt || !agent?.current_version_id || isSending) return;
    if (!isAuthenticated) {
      setStatusBanner('Please sign in first to chat with this agent and save your prompt history.');
      return;
    }

    setPromptInput('');
    setStatusBanner(null);
    setIsSending(true);

    try {
      const res = await api.submitTask({
        title: `${agent.name}: ${prompt.slice(0, 36)}`,
        user_prompt: prompt,
        budget_usdc: Math.max(agent.price_per_call_usdc || 0.05, 0.01),
        agent_version_id: agent.current_version_id,
        workflow_mode: workflowMode,
      });
      const newTurn: ChatTurn = {
        id: res.task_id,
        title: `${agent.name}: ${prompt.slice(0, 36)}`,
        prompt,
        status: res.current_status || 'QUEUED',
        createdAt: new Date().toISOString(),
      };
      setTurns((prev) => [...prev, newTurn]);
      setActiveTaskId(res.task_id);
    } catch (err) {
      setIsSending(false);
      setStatusBanner(err instanceof Error ? err.message : 'Could not send prompt to agent.');
    }
  };

  const handleReleaseLockedEscrow = async (escrowId: string) => {
    setReleasingId(escrowId);
    setStatusBanner(null);
    try {
      const res = await api.releaseEscrow(escrowId);
      setStatusBanner(
        `Locked escrow funds sent to owner (${res.new_status}${res.tx_hash ? ` · Tx ${res.tx_hash.slice(0, 12)}...` : ''}).`
      );
      await loadSubscription();
    } catch (err) {
      setStatusBanner(err instanceof Error ? err.message : 'Unable to send locked money to owner.');
    } finally {
      setReleasingId(null);
    }
  };

  const starterPrompts = useMemo(() => buildStarterPrompts(agent), [agent]);
  const lockedEscrows = subscription?.locked_escrows || [];
  const totalLockedUsdc = lockedEscrows.reduce((sum, item) => sum + (item.amount_usdc || 0), 0);

  const sidebarContent = (
    <div className="flex h-full flex-col justify-between bg-[#0B101D] text-slate-200">
      <div className="p-4 space-y-4 overflow-y-auto flex-1">
        <div className="flex items-center justify-between gap-2">
          <Link href={`/agents/${agentId}`} className="flex items-center gap-2.5 min-h-[44px]">
            <div className="h-9 w-9 rounded-xl bg-indigo-600 text-white flex items-center justify-center font-bold text-xs shadow-md shadow-indigo-600/30 shrink-0">
              <Bot className="w-5 h-5" />
            </div>
            <div className="min-w-0">
              <div className="text-sm font-bold text-white truncate">{agent?.name || 'AI Agent'}</div>
              <div className="text-[10px] font-mono text-slate-400 uppercase truncate">
                {agent?.category || 'AUTONOMOUS AGENT'}
              </div>
            </div>
          </Link>
          <button
            type="button"
            onClick={() => setDrawerOpen(false)}
            className="lg:hidden rounded-lg p-2 text-slate-400 hover:bg-slate-800 hover:text-white min-h-[44px] min-w-[44px] flex items-center justify-center"
            aria-label="Close Chat Sidebar"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <button
          type="button"
          onClick={handleNewChat}
          className="w-full flex items-center justify-center gap-2 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-semibold py-2.5 px-3 shadow-sm transition-colors min-h-[44px]"
        >
          <MessageSquarePlus className="w-4 h-4" />
          <span>New Conversation</span>
        </button>

        <div className="space-y-2 pt-2">
          <div className="px-2 text-[10px] font-mono font-bold uppercase tracking-wider text-slate-500">
            Saved Chat History ({historyTasks.length})
          </div>
          {!isAuthenticated ? (
            <p className="px-2 text-xs text-slate-400">Sign in to view and save conversation history.</p>
          ) : historyTasks.length === 0 ? (
            <p className="px-2 text-xs text-slate-400">No saved conversations with this agent yet.</p>
          ) : (
            <ul className="space-y-1">
              {historyTasks.map((item) => (
                <li key={item.id}>
                  <button
                    type="button"
                    onClick={() => handleSelectSavedRun(item)}
                    className={`w-full text-left px-3 py-2.5 rounded-xl text-xs transition-colors min-h-[44px] ${
                      selectedHistoryId === item.id
                        ? 'bg-slate-800 text-white font-semibold'
                        : 'text-slate-300 hover:bg-slate-800/60'
                    }`}
                  >
                    <div className="truncate font-medium">{item.user_prompt || item.title}</div>
                    <div className="flex items-center justify-between text-[10px] font-mono text-slate-500 mt-0.5">
                      <span>{item.status}</span>
                      <span>{item.created_at ? new Date(item.created_at).toLocaleDateString() : ''}</span>
                    </div>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>

      <div className="p-4 border-t border-slate-800/80 space-y-2 text-xs">
        <Link
          href={`/agents/${agentId}`}
          className="flex items-center gap-2 px-3 py-2 rounded-xl text-slate-300 hover:bg-slate-800 hover:text-white transition-colors"
        >
          <ArrowLeft className="w-4 h-4" />
          <span>Agent Details &amp; Reviews</span>
        </Link>
        <div className="rounded-xl border border-slate-800 bg-[#111827] p-3 flex items-center gap-2.5">
          <div className="h-7 w-7 rounded-full bg-indigo-600 text-white flex items-center justify-center text-xs font-bold shrink-0">
            {(user?.full_name || user?.email || 'U').charAt(0).toUpperCase()}
          </div>
          <div className="min-w-0">
            <div className="truncate text-xs font-semibold text-white">
              {user?.full_name || user?.email || 'Guest Visitor'}
            </div>
            <div className="text-[10px] font-mono text-emerald-400 truncate">
              {isAuthenticated ? 'HISTORY SYNCED' : 'SIGN IN TO SAVE'}
            </div>
          </div>
        </div>
      </div>
    </div>
  );

  return (
    <div className="h-screen flex overflow-hidden bg-[#F8FAFC] dark:bg-slate-950 text-slate-900 dark:text-slate-100">
      {/* Desktop Left Sidebar */}
      <aside className="hidden lg:block w-72 shrink-0 h-full border-r border-slate-800 bg-[#0B101D]">
        {sidebarContent}
      </aside>

      {/* Mobile / Tablet Drawer */}
      {drawerOpen && (
        <div className="lg:hidden fixed inset-0 z-50 flex">
          <div className="fixed inset-0 bg-slate-950/60" onClick={() => setDrawerOpen(false)} aria-hidden="true" />
          <aside className="relative z-10 w-72 max-w-[85vw] h-full border-r border-slate-800 bg-[#0B101D]">
            {sidebarContent}
          </aside>
        </div>
      )}

      {/* Main Chat Area */}
      <div className="flex-1 min-w-0 flex flex-col h-full">
        {/* Top Workspace Header */}
        <header className="h-16 shrink-0 bg-white/95 dark:bg-slate-900/95 border-b border-slate-200 dark:border-slate-800 px-3 sm:px-6 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 sm:gap-3 min-w-0">
            <button
              type="button"
              onClick={() => setDrawerOpen(true)}
              className="lg:hidden rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 p-2 min-h-[44px] min-w-[44px] flex items-center justify-center"
              aria-label="Open Chat History Drawer"
            >
              <Menu className="w-5 h-5" />
            </button>
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <h1 className="text-sm sm:text-base font-bold text-slate-900 dark:text-white truncate">
                  {agent?.name || 'Agent Chat Workspace'}
                </h1>
                <span className="hidden sm:inline-flex px-2 py-0.5 rounded-md bg-indigo-500/10 text-indigo-600 dark:text-indigo-400 text-[10px] font-mono font-bold border border-indigo-500/20">
                  {agent?.model_provider || 'local'} · {agent?.model_name || 'qwen2.5:1.5b'}
                </span>
              </div>
              <p className="text-[11px] font-mono text-slate-500 truncate">
                {agent?.owner_name ? `By ${agent.owner_name} · ` : ''}Separate ChatGPT-style Agent Workspace · Cryptographically Verified Execution
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            {/* Live Subscription Timer Pill */}
            {subscription?.has_active_subscription && (
              <div
                data-testid="subscription-timer"
                className="inline-flex items-center gap-1.5 px-2.5 sm:px-3 py-1.5 rounded-xl bg-emerald-50 dark:bg-emerald-500/10 border border-emerald-200 dark:border-emerald-500/30 text-emerald-700 dark:text-emerald-400 text-[11px] font-mono font-bold"
              >
                <Clock className="w-3.5 h-3.5 shrink-0" />
                <span className="hidden sm:inline">Active:</span>
                <span>{formatCountdown(remainingSeconds)}</span>
              </div>
            )}

            {/* Send Locked Escrow Money to Owner Button */}
            {lockedEscrows.length > 0 && (
              <button
                type="button"
                disabled={releasingId === lockedEscrows[0].id}
                onClick={() => handleReleaseLockedEscrow(lockedEscrows[0].id)}
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold shadow-sm disabled:opacity-50 min-h-[40px]"
              >
                <Wallet className="w-3.5 h-3.5 shrink-0" />
                <span className="hidden md:inline">
                  {releasingId ? 'Sending...' : `Send Locked $${totalLockedUsdc.toFixed(2)} USDC to Owner`}
                </span>
                <span className="md:hidden">Send to Owner</span>
              </button>
            )}

            {mounted && (
              <button
                type="button"
                onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
                className="p-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 min-h-[40px] min-w-[40px] flex items-center justify-center"
                aria-label="Toggle Theme"
              >
                {theme === 'dark' ? <Sun className="w-4 h-4 text-amber-400" /> : <Moon className="w-4 h-4" />}
              </button>
            )}
          </div>
        </header>

        {/* Status Banner */}
        {statusBanner && (
          <div className="px-4 py-2.5 bg-indigo-50 dark:bg-indigo-950/50 border-b border-indigo-200 dark:border-indigo-500/30 text-xs font-mono text-indigo-700 dark:text-indigo-300 flex items-center justify-between gap-2">
            <span>{statusBanner}</span>
            <button type="button" onClick={() => setStatusBanner(null)} className="underline text-[11px]">
              Dismiss
            </button>
          </div>
        )}

        {/* Messages Scroll Area */}
        <div className="flex-1 overflow-y-auto px-3 sm:px-6 py-6">
          <div className="max-w-3xl mx-auto space-y-6">
            {turns.length === 0 ? (
              <div className="py-12 text-center space-y-6">
                <div className="mx-auto w-14 h-14 rounded-2xl bg-indigo-600/10 border border-indigo-500/30 flex items-center justify-center text-indigo-600 dark:text-indigo-400">
                  <Sparkles className="w-7 h-7" />
                </div>
                <div className="space-y-2">
                  <h2 className="text-2xl font-bold text-slate-900 dark:text-white">
                    Chat with {agent?.name || 'Autonomous Agent'}
                  </h2>
                  <p className="text-sm text-slate-500 dark:text-slate-400 max-w-lg mx-auto">
                    {agent?.description || 'Ask a question or paste code, notes, or tasks below. Every prompt and output is persisted to your history with a Keccak-256 execution proof.'}
                  </p>
                </div>

                {!authLoading && !isAuthenticated && (
                  <div>
                    <Link
                      href="/login"
                      className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl bg-indigo-600 text-white text-xs font-semibold hover:bg-indigo-500"
                    >
                      Sign In to Start Chatting
                    </Link>
                  </div>
                )}

                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-left pt-2">
                  {starterPrompts.map((sample) => (
                    <button
                      key={sample}
                      type="button"
                      onClick={() => setPromptInput(sample)}
                      className="p-3.5 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 hover:border-indigo-500/50 text-xs text-slate-700 dark:text-slate-300 shadow-xs transition-all text-left"
                    >
                      {sample}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              turns.map((turn) => (
                <div key={turn.id} className="space-y-4">
                  {/* User Bubble */}
                  <div className="flex justify-end gap-3">
                    <div className="max-w-[85%] rounded-2xl rounded-tr-sm bg-indigo-600 text-white px-4 py-3 text-sm shadow-sm whitespace-pre-wrap break-words">
                      {turn.prompt}
                    </div>
                    <div className="w-8 h-8 rounded-full bg-slate-200 dark:bg-slate-800 flex items-center justify-center shrink-0">
                      <User className="w-4 h-4 text-slate-600 dark:text-slate-300" />
                    </div>
                  </div>

                  {/* Agent Assistant Bubble */}
                  <div className="flex justify-start gap-3">
                    <div className="w-8 h-8 rounded-full bg-indigo-600/15 border border-indigo-500/30 flex items-center justify-center shrink-0 text-indigo-600 dark:text-indigo-400">
                      <Bot className="w-4 h-4" />
                    </div>
                    <div className="flex-1 min-w-0 rounded-2xl rounded-tl-sm bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 p-4 shadow-sm space-y-3">
                      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] font-mono text-slate-500">
                        <span className="flex items-center gap-1.5 font-semibold text-slate-700 dark:text-slate-200">
                          {turn.status === 'COMPLETED' ? (
                            <CheckCircle2 className="w-3.5 h-3.5 text-emerald-500" />
                          ) : turn.status === 'FAILED' ? (
                            <span className="h-2 w-2 rounded-full bg-rose-500" />
                          ) : (
                            <Loader2 className="w-3.5 h-3.5 text-indigo-500 animate-spin" />
                          )}
                          <span>{agent?.name || 'Agent'} · {turn.status}</span>
                        </span>
                        {turn.createdAt && (
                          <span>{new Date(turn.createdAt).toLocaleTimeString()}</span>
                        )}
                      </div>

                      {turn.output ? (
                        <div className="text-sm text-slate-800 dark:text-slate-200 whitespace-pre-wrap break-words leading-relaxed">
                          {turn.output}
                        </div>
                      ) : turn.error ? (
                        <div className="text-xs font-mono text-rose-500">{turn.error}</div>
                      ) : (
                        <div className="text-xs font-mono text-slate-400">Generating response through task worker…</div>
                      )}

                      {turn.steps && turn.steps.length > 0 && (
                        <details className="text-xs font-mono text-slate-500 pt-1">
                          <summary className="cursor-pointer hover:text-indigo-500">
                            View Execution Steps ({turn.steps.length})
                          </summary>
                          <div className="mt-2 space-y-1.5 pl-2 border-l border-slate-200 dark:border-slate-800">
                            {turn.steps.map((s) => (
                              <div key={s.id}>
                                <span className="font-semibold text-slate-700 dark:text-slate-300">
                                  {s.step_order}. {s.title}
                                </span>{' '}
                                · {s.status}
                              </div>
                            ))}
                          </div>
                        </details>
                      )}

                      {turn.proofHash && (
                        <div className="pt-2 border-t border-slate-100 dark:border-slate-800 flex items-center gap-1.5 text-[11px] font-mono text-indigo-600 dark:text-indigo-400 break-all">
                          <ShieldCheck className="w-3.5 h-3.5 shrink-0" />
                          <span>Execution proof {turn.proofHash}</span>
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              ))
            )}
            <div ref={bottomRef} />
          </div>
        </div>

        {/* Sticky Bottom ChatGPT-style Prompt Composer */}
        <footer className="shrink-0 bg-white/95 dark:bg-slate-900/95 border-t border-slate-200 dark:border-slate-800 px-3 sm:px-6 py-3">
          <form onSubmit={handleSendMessage} className="max-w-3xl mx-auto space-y-2">
            <div className="rounded-2xl border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 p-2 sm:p-2.5 flex items-end gap-2 focus-within:ring-2 focus-within:ring-indigo-500/40">
              <textarea
                rows={2}
                value={promptInput}
                onChange={(e) => setPromptInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    void handleSendMessage();
                  }
                }}
                placeholder={`Message ${agent?.name || 'Agent'}... (Enter to send, Shift+Enter for new line)`}
                className="flex-1 bg-transparent px-2 py-1.5 text-sm text-slate-900 dark:text-white placeholder:text-slate-400 focus:outline-none resize-none"
              />
              <button
                type="submit"
                disabled={isSending || !promptInput.trim() || !agent?.current_version_id}
                className="rounded-xl bg-indigo-600 hover:bg-indigo-500 disabled:opacity-40 text-white p-2.5 min-h-[42px] min-w-[42px] flex items-center justify-center transition-colors shrink-0"
                aria-label="Send Message"
              >
                {isSending ? <Loader2 className="w-4 h-4 animate-spin" /> : <Send className="w-4 h-4" />}
              </button>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] font-mono text-slate-500">
              <label className="inline-flex items-center gap-1.5">
                <span>Workflow Mode:</span>
                <select
                  value={workflowMode}
                  onChange={(e) => setWorkflowMode(e.target.value as typeof workflowMode)}
                  disabled={isSending}
                  className="rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 px-2 py-0.5 text-slate-800 dark:text-slate-200"
                >
                  <option value="single">Single step (Fast Chat)</option>
                  <option value="sequential">Sequential DAG</option>
                  <option value="fork_join">Fork &amp; Join DAG</option>
                  <option value="parallel">Parallel Ready-Set</option>
                </select>
              </label>
              <span>History automatically saved to your account</span>
            </div>
          </form>
        </footer>
      </div>
    </div>
  );
}
