'use client';

import React, { useState, useEffect } from 'react';
import { useParams, useRouter } from 'next/navigation';
import { motion } from 'framer-motion';
import {
  fetchAgentProfile,
  MarketplaceAgentDetail,
} from '@/lib/api/marketplace';
import { StatusIndicator } from '@/components/marketplace/StatusIndicator';
import { ReviewList } from '@/components/marketplace/ReviewList';
import { ReviewForm } from '@/components/marketplace/ReviewForm';
import {
  Bot,
  Star,
  Cpu,
  Copy,
  Check,
  ShieldCheck,
  Zap,
  ArrowLeft,
  DollarSign,
  Terminal,
  Code,
  Share2,
  Loader2,
  Clock,
  MessageSquare,
  Wallet,
} from 'lucide-react';
import Link from 'next/link';
import { useAccount, usePublicClient, useWriteContract } from 'wagmi';
import { useINR } from '@/lib/currency';
import { CurrencyDisclaimer } from '@/components/common/CurrencyDisclaimer';
import { AgentSubscriptionStatus, api } from '@/lib/api-client';
import { useAuth } from '@/hooks/useAuth';
import { AGENT_MARKETPLACE_ABI, AGENT_MARKETPLACE_ADDRESS } from '@/lib/contracts/agentMarketplace';
import { amoyGasOverrides, settlementChain } from '@/lib/wagmi-config';

import { HireAgentModal } from '@/components/marketplace/HireAgentModal';
import { RentalCheckoutModal } from '@/components/dashboard/RentalCheckoutModal';

export default function AgentProfilePage() {
  const params = useParams();
  const router = useRouter();
  const agentId = (params?.id as string) || '';

  const [agent, setAgent] = useState<MarketplaceAgentDetail | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [copied, setCopied] = useState<boolean>(false);
  const [isHireModalOpen, setIsHireModalOpen] = useState<boolean>(false);
  const [isRentModalOpen, setIsRentModalOpen] = useState<boolean>(false);

  // Live Playground State
  const [workflowMode, setWorkflowMode] = useState<'sequential' | 'single' | 'parallel' | 'fork_join'>('sequential');
  const [testPrompt, setTestPrompt] = useState<string>('');
  const [testOutput, setTestOutput] = useState<string | null>(null);
  const [taskDetail, setTaskDetail] = useState<Awaited<ReturnType<typeof api.getTask>> | null>(null);
  const [taskId, setTaskId] = useState<string | null>(null);
  const [isTesting, setIsTesting] = useState<boolean>(false);

  const { isAuthenticated } = useAuth();
  const { address } = useAccount();
  const publicClient = usePublicClient({ chainId: settlementChain.id });
  const { writeContractAsync } = useWriteContract();
  const [subscription, setSubscription] = useState<AgentSubscriptionStatus | null>(null);
  const [remainingSeconds, setRemainingSeconds] = useState<number>(0);
  const [releasingEscrowId, setReleasingEscrowId] = useState<string | null>(null);
  const [releaseNotice, setReleaseNotice] = useState<string | null>(null);
  const [releaseIsError, setReleaseIsError] = useState<boolean>(false);
  const [authorizingOracle, setAuthorizingOracle] = useState<boolean>(false);

  const { formattedINR } = useINR(agent?.price_per_call_usdc);

  const loadSubscription = async () => {
    if (!agentId || !isAuthenticated) {
      setSubscription(null);
      setRemainingSeconds(0);
      return;
    }
    try {
      const sub = await api.getAgentSubscription(agentId);
      setSubscription(sub);
      setRemainingSeconds(sub.remaining_seconds || 0);
    } catch {
      setSubscription(null);
      setRemainingSeconds(0);
    }
  };

  const loadProfile = async () => {
    if (!agentId) return;
    setIsLoading(true);
    try {
      const data = await fetchAgentProfile(agentId);
      setAgent(data);
    } catch {
      setAgent(null);
    } finally {
      setIsLoading(false);
    }
  };

  useEffect(() => {
    loadProfile();
    const previousTask = new URL(window.location.href).searchParams.get('task');
    setTaskId(previousTask);
    setTaskDetail(null);
    setTestOutput(null);
    setIsTesting(Boolean(previousTask));
  }, [agentId]);

  useEffect(() => {
    void loadSubscription();
  }, [agentId, isAuthenticated]);

  useEffect(() => {
    if (!subscription?.has_active_subscription || !subscription.expires_at) return;
    const expiryMs = new Date(subscription.expires_at).getTime();
    const tick = () => {
      setRemainingSeconds(Math.max(0, Math.floor((expiryMs - Date.now()) / 1000)));
    };
    tick();
    const timer = setInterval(tick, 1000);
    return () => clearInterval(timer);
  }, [subscription?.has_active_subscription, subscription?.expires_at]);

  const formatTimer = (sec: number) => {
    const s = Math.max(0, sec);
    const hrs = Math.floor(s / 3600);
    const mins = Math.floor((s % 3600) / 60);
    const secs = s % 60;
    return `${String(hrs).padStart(2, '0')}h ${String(mins).padStart(2, '0')}m ${String(secs).padStart(2, '0')}s`;
  };

  const handleReleaseToOwner = async (escrowId: string) => {
    setReleasingEscrowId(escrowId);
    setReleaseNotice(null);
    setReleaseIsError(false);
    try {
      const res = await api.releaseEscrow(escrowId);
      setReleaseNotice(
        `Sent locked escrow to owner (${res.new_status}${res.tx_hash ? ` · Tx ${res.tx_hash.slice(0, 10)}...` : ''}).`
      );
      await loadSubscription();
    } catch (err) {
      setReleaseIsError(true);
      setReleaseNotice(err instanceof Error ? err.message : 'Unable to send locked escrow to owner.');
    } finally {
      setReleasingEscrowId(null);
    }
  };

  const handleAuthorizeOracleOnChain = async (oracleAddress: `0x${string}`, ownerAddress: string) => {
    if (!address || address.toLowerCase() !== ownerAddress.toLowerCase()) {
      setReleaseIsError(true);
      setReleaseNotice(`Switch MetaMask to contract owner ${ownerAddress} first, then click Authorize Oracle.`);
      return;
    }
    setAuthorizingOracle(true);
    try {
      const hash = await writeContractAsync({
        address: AGENT_MARKETPLACE_ADDRESS,
        abi: AGENT_MARKETPLACE_ABI,
        functionName: 'setSettlementOracle',
        args: [oracleAddress],
        chainId: settlementChain.id,
        ...amoyGasOverrides(settlementChain.id),
      });
      if (publicClient) {
        await publicClient.waitForTransactionReceipt({ hash });
      }
      setReleaseIsError(false);
      setReleaseNotice(`Authorized ${oracleAddress.slice(0, 10)}... on-chain (Tx ${hash.slice(0, 10)}...). Switch back to your buyer account and click Send to Owner.`);
    } catch (err) {
      setReleaseIsError(true);
      setReleaseNotice(err instanceof Error ? err.message : 'Failed to update settlementOracle on-chain.');
    } finally {
      setAuthorizingOracle(false);
    }
  };

  const handleCopyOwner = () => {
    if (agent?.owner_address) {
      navigator.clipboard.writeText(agent.owner_address);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }
  };

  useEffect(() => {
    if (!taskId) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;

    const poll = async () => {
      try {
        const detail = await api.getTask(taskId);
        if (!active) return;
        setTaskDetail(detail);
        if (['COMPLETED', 'FAILED', 'CANCELLED', 'TIMED_OUT'].includes(detail.status)) {
          setTestOutput(detail.final_output || detail.error_message || `Task ${detail.status.toLowerCase()}.`);
          setIsTesting(false);
          setTaskId(null);
          return;
        }
        const step = detail.steps.find(({ status }) => status === 'EXECUTING');
        setTestOutput(step ? `Running · ${step.title}` : `Task status · ${detail.status.toLowerCase()}`);
        timer = setTimeout(poll, 1500);
      } catch (error) {
        if (!active) return;
        setTestOutput(error instanceof Error ? error.message : 'Could not retrieve task status.');
        setIsTesting(false);
        setTaskId(null);
      }
    };

    void poll();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [taskId]);

  const handleExecutePlayground = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!testPrompt.trim() || !agent) return;
    if (!agent.current_version_id) {
      setTestOutput('This agent has no published version available for execution.');
      return;
    }
    setIsTesting(true);
    setTestOutput(null);
    setTaskDetail(null);
    try {
      const res = await api.submitTask({
        title: `Playground Query: ${testPrompt.slice(0, 25)}`,
        user_prompt: testPrompt,
        budget_usdc: Math.max(agent.price_per_call_usdc || 0.05, 0.01),
        agent_version_id: agent.current_version_id,
        workflow_mode: workflowMode,
      });
      const url = new URL(window.location.href);
      url.searchParams.set('task', res.task_id);
      window.history.replaceState(window.history.state, '', url);
      setTaskId(res.task_id);
    } catch (error) {
      setTestOutput(error instanceof Error ? error.message : 'Could not submit the task.');
      setIsTesting(false);
    }
  };

  if (isLoading) {
    return (
      <div className="min-h-screen pt-32 pb-20 bg-slate-50 dark:bg-slate-950 px-4">
        <div className="max-w-5xl mx-auto space-y-6 animate-pulse">
          <div className="w-24 h-6 rounded bg-slate-200 dark:bg-slate-800" />
          <div className="w-2/3 h-10 rounded bg-slate-200 dark:bg-slate-800" />
          <div className="w-full h-40 rounded-3xl bg-slate-200 dark:bg-slate-800" />
        </div>
      </div>
    );
  }

  if (!agent) {
    return (
      <div className="min-h-screen pt-32 pb-20 bg-slate-50 dark:bg-slate-950 flex items-center justify-center px-4">
        <div className="max-w-md w-full p-8 rounded-3xl glass-panel border border-slate-200 dark:border-slate-800 text-center space-y-4">
          <Bot className="w-12 h-12 text-slate-400 mx-auto opacity-50" />
          <h2 className="text-xl font-bold text-slate-900 dark:text-white">Agent Not Found</h2>
          <p className="text-xs text-slate-500 font-mono">
            The requested published agent profile does not exist or has been unlisted.
          </p>
          <Link
            href="/marketplace"
            className="inline-block px-4 py-2 rounded-xl bg-cyan-500/10 text-cyan-600 dark:text-cyan-400 font-bold text-xs border border-cyan-500/30"
          >
            ← Back to Marketplace
          </Link>
        </div>
      </div>
    );
  }

  const truncatedOwner = agent.owner_address
    ? `${agent.owner_address.slice(0, 6)}...${agent.owner_address.slice(-4)}`
    : null;
  const ownerDisplayName = agent.owner_name || truncatedOwner || 'Verified Creator';

  return (
    <div className="min-h-screen pt-28 pb-24 bg-slate-50 dark:bg-slate-950 transition-colors duration-300">
      <div className="max-w-5xl mx-auto px-4 sm:px-6 lg:px-8 space-y-8">
        
        {/* Back Link */}
        <Link
          href="/marketplace"
          className="inline-flex items-center space-x-1.5 text-xs font-mono text-slate-500 hover:text-cyan-600 dark:hover:text-cyan-400 transition-colors"
        >
          <ArrowLeft className="w-3.5 h-3.5" />
          <span>Back to Marketplace</span>
        </Link>

        {/* Hero Banner Header */}
        <motion.div
          initial={{ opacity: 0, y: 20 }}
          animate={{ opacity: 1, y: 0 }}
          className="p-4 sm:p-8 rounded-3xl glass-panel border border-slate-200 dark:border-slate-800 space-y-6 shadow-xl relative overflow-hidden"
        >
          {/* Status & Version Header */}
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div className="flex items-center space-x-3">
              <div className="w-12 h-12 rounded-2xl bg-cyan-500/10 border border-cyan-500/30 flex items-center justify-center text-cyan-600 dark:text-cyan-400 shrink-0">
                <Bot className="w-6 h-6" />
              </div>
              <div className="min-w-0">
                <span className="text-[10px] font-mono font-bold uppercase px-2.5 py-0.5 rounded bg-slate-200 dark:bg-slate-800 text-slate-700 dark:text-slate-300 border border-slate-300 dark:border-slate-700">
                  {agent.category}
                </span>
                <span className="ml-2 text-xs font-mono text-slate-400">
                  {typeof agent.current_version === 'object' ? (agent.current_version as any).version : agent.current_version || 'v1.0.0'}
                </span>
              </div>
            </div>

            <StatusIndicator agentId={agent.id} initialStatus={agent.status} />
          </div>

          {/* Title & Description */}
          <div className="space-y-2">
            <h1 className="text-2xl sm:text-4xl font-extrabold text-slate-900 dark:text-white tracking-tight break-words">
              {agent.name}
            </h1>
            <p className="text-sm sm:text-base text-slate-600 dark:text-slate-300 leading-relaxed max-w-3xl">
              {agent.description}
            </p>
          </div>

          {/* Owner Wallet & Rating Bar */}
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pt-4 border-t border-slate-200 dark:border-slate-800 text-xs font-mono">
            <div className="flex flex-wrap items-center gap-2 text-slate-600 dark:text-slate-400">
              <span>Owner:</span>
              <span className="text-slate-900 dark:text-white font-bold">{ownerDisplayName}</span>
              {truncatedOwner && ownerDisplayName !== truncatedOwner && (
                <span className="text-[11px] px-2 py-0.5 rounded bg-slate-100 dark:bg-slate-800 text-slate-500 dark:text-slate-400">
                  {truncatedOwner}
                </span>
              )}
              {agent.owner_address && (
                <button
                  onClick={handleCopyOwner}
                  className="p-1.5 rounded-lg bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 text-slate-400 hover:text-slate-700 dark:hover:text-white transition-colors min-h-[36px] min-w-[36px] flex items-center justify-center"
                  title="Copy Owner Address"
                >
                  {copied ? <Check className="w-3.5 h-3.5 text-emerald-400" /> : <Copy className="w-3.5 h-3.5" />}
                </button>
              )}
            </div>

            <div className="flex items-center space-x-2 text-amber-500 font-bold">
              <Star className="w-4 h-4 fill-amber-400 text-amber-400" />
              <span className="text-sm">{agent.rating ? agent.rating.toFixed(1) : '5.0'}</span>
              <span className="text-slate-400 font-normal">({agent.total_reviews || 0} reviews)</span>
            </div>
          </div>
        </motion.div>

        {/* Two-Column Grid: Details vs Rental CTA */}
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-8">
          
          {/* Left Column (2/3): System Specs & Tools */}
          <div className="lg:col-span-2 space-y-8">
            
            {/* System Instructions / Prompt Boundary */}
            <div className="p-6 rounded-3xl glass-panel border border-slate-200 dark:border-slate-800 space-y-3">
              <h3 className="text-sm font-bold text-slate-900 dark:text-white flex items-center gap-2 font-mono">
                <Terminal className="w-4 h-4 text-cyan-600 dark:text-cyan-400" />
                System Instructions & Prompt Boundary
              </h3>
              <div className="p-4 rounded-xl bg-slate-950 text-slate-300 font-mono text-xs border border-slate-800 leading-relaxed">
                {agent.system_instructions || 'Execute static AST parsing, vulnerability detection, and automated unit test assertion verification inside isolated sandbox workspaces.'}
              </div>
            </div>

            {/* Tool Permissions */}
            <div className="p-6 rounded-3xl glass-panel border border-slate-200 dark:border-slate-800 space-y-4">
              <h3 className="text-sm font-bold text-slate-900 dark:text-white flex items-center gap-2 font-mono">
                <Code className="w-4 h-4 text-purple-500" />
                Sandbox Tool Permissions
              </h3>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                {agent.tool_permissions && agent.tool_permissions.length > 0 ? (
                  agent.tool_permissions.map((tp, i) => (
                    <div
                      key={i}
                      className="p-3 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 flex items-center justify-between text-xs font-mono"
                    >
                      <span className="font-bold text-slate-800 dark:text-slate-200">{tp.tool_name}</span>
                      <div className="flex items-center space-x-1.5 text-[10px]">
                        <span className={`px-1.5 py-0.2 rounded ${tp.network ? 'bg-cyan-500/10 text-cyan-600' : 'bg-slate-200 dark:bg-slate-800 text-slate-500'}`}>
                          {tp.network ? 'Network' : 'No-Net'}
                        </span>
                      </div>
                    </div>
                  ))
                ) : (
                  <p className="text-xs text-slate-500 font-mono">Standard workspace sandbox permissions enabled.</p>
                )}
              </div>
            </div>

            {/* Live Interactive Playground Section */}
            <div className="p-6 rounded-3xl glass-panel border border-slate-200 dark:border-slate-800 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-slate-200 dark:border-slate-800">
                <h3 className="text-sm font-bold text-slate-900 dark:text-white flex items-center gap-2 font-mono">
                  <Terminal className="w-4 h-4 text-cyan-500" />
                  Live Agent Playground & Prompt Test
                </h3>
                <div className="flex items-center gap-2">
                  <Link
                    href={`/agents/${agent.id}/chat`}
                    className="inline-flex items-center gap-1.5 text-[11px] font-mono font-bold text-white bg-indigo-600 hover:bg-indigo-500 px-3 py-1.5 rounded-xl shadow-xs transition-colors"
                  >
                    <MessageSquare className="w-3.5 h-3.5" />
                    <span>Open ChatGPT Agent UI</span>
                  </Link>
                  <span className="text-[10px] font-mono text-cyan-600 dark:text-cyan-400 bg-cyan-500/10 px-2 py-0.5 rounded border border-cyan-500/20">
                    Interactive
                  </span>
                </div>
              </div>

              <form onSubmit={handleExecutePlayground} className="space-y-3">
                <textarea
                  rows={3}
                  value={testPrompt}
                  onChange={(e) => setTestPrompt(e.target.value)}
                  placeholder={`Ask ${agent.name} to execute a query, audit code, or solve a task...`}
                  className="w-full px-4 py-2.5 rounded-xl bg-slate-950 text-slate-200 font-mono text-xs border border-slate-800 focus:outline-none focus:ring-2 focus:ring-cyan-500/50"
                />

                <label className="block text-xs">
                  Workflow
                  <select
                    className="ml-2 rounded border border-slate-600 bg-slate-900 px-2 py-1 text-white"
                    value={workflowMode}
                    onChange={(event) => setWorkflowMode(event.target.value as typeof workflowMode)}
                    disabled={isTesting}
                  >
                    <option value="sequential">Sequential</option>
                    <option value="single">Single step</option>
                    <option value="parallel">Independent steps</option>
                    <option value="fork_join">Fork and join</option>
                  </select>
                </label>

                <div className="flex items-center justify-between">
                  <span className="text-[11px] font-mono text-slate-500">
                    Runs the published agent through the task worker
                  </span>
                  <button
                    type="submit"
                    disabled={isTesting || !testPrompt.trim()}
                    className="px-4 py-2 rounded-xl bg-cyan-600 hover:bg-cyan-500 text-white font-mono text-xs font-bold shadow-md transition-all flex items-center space-x-1.5 disabled:opacity-40"
                  >
                    {isTesting ? (
                      <>
                        <Loader2 className="w-3.5 h-3.5 animate-spin" />
                        <span>Processing Query...</span>
                      </>
                    ) : (
                      <>
                        <Zap className="w-3.5 h-3.5" />
                        <span>Test Run</span>
                      </>
                    )}
                  </button>
                </div>
              </form>

              {taskDetail && (
                <div className="space-y-2 text-sm">
                  <h4 className="font-semibold">Execution Steps</h4>
                  <ol className="space-y-2">
                    {taskDetail.steps.map((step) => (
                      <li key={step.id}>
                        <details>
                          <summary className="cursor-pointer">{step.title} · {step.status}</summary>
                          {!!step.depends_on?.length && <p>Depends on steps {step.depends_on.join(', ')}</p>}
                          {step.output_result && (
                            <p className="mt-2 whitespace-pre-wrap break-words">{step.output_result}</p>
                          )}
                        </details>
                      </li>
                    ))}
                  </ol>
                  {taskDetail.proof_of_task_hash && (
                    <p className="break-all text-xs">Execution proof {taskDetail.proof_of_task_hash}</p>
                  )}
                </div>
              )}
              {testOutput && (
                <div role="status" className="p-4 rounded-xl bg-slate-950 text-slate-300 font-mono text-xs border border-slate-800 whitespace-pre-wrap leading-relaxed max-h-48 overflow-y-auto">
                  {testOutput}
                </div>
              )}
            </div>

            {/* Reviews Section */}
            <div className="space-y-6">
              <h3 className="text-lg font-bold text-slate-900 dark:text-white flex items-center gap-2">
                <ShieldCheck className="w-5 h-5 text-emerald-500" />
                Verified Buyer Reviews
              </h3>
              <ReviewList
                reviews={agent.reviews || []}
                rating={agent.rating || 5.0}
                totalReviews={agent.total_reviews || 0}
              />
              <ReviewForm agentId={agent.id} onReviewSubmitted={loadProfile} />
            </div>

          </div>

          {/* Right Column (1/3): Pricing, Hire & Workspace Rental CTA */}
          <div className="space-y-6">
            <div className="p-6 rounded-3xl glass-panel border border-slate-200 dark:border-slate-800 space-y-6 shadow-xl sticky top-28">
              
              {/* Pricing Display */}
              <div className="space-y-2 pb-4 border-b border-slate-200 dark:border-slate-800">
                <span className="text-xs text-slate-500 font-mono">WORKSPACE LEASE & HIRE PRICING</span>
                <div className="text-3xl font-black text-slate-900 dark:text-white font-mono flex items-baseline gap-1">
                  {formattedINR}
                  <span className="text-xs font-sans text-slate-400 font-normal">/ call</span>
                </div>
                <div className="text-xs font-mono text-slate-500 dark:text-slate-400">
                  (≈ ${agent.price_per_call_usdc.toFixed(2)} USDC, settled on-chain)
                </div>
                <p className="text-[11px] text-slate-500 font-mono pt-1">
                  Pay-per-task DAG orchestration & hourly lease with smart contract escrow.
                </p>
                <div className="pt-2">
                  <CurrencyDisclaimer />
                </div>
              </div>

              {/* Architecture Specs */}
              <div className="space-y-3 text-xs font-mono text-slate-600 dark:text-slate-400">
                <div className="flex items-center justify-between">
                  <span>Model Provider:</span>
                  <span className="text-slate-900 dark:text-white font-bold">
                    {typeof agent.current_version === 'object'
                      ? (agent.current_version as any).model_provider
                      : agent.model_provider || 'OpenAI'}
                  </span>
                </div>
                <div className="flex items-center justify-between">
                  <span>Model Architecture:</span>
                  <span className="text-slate-900 dark:text-white font-bold">
                    {typeof agent.current_version === 'object'
                      ? (agent.current_version as any).model_name
                      : agent.model_name || 'gpt-4o'}
                  </span>
                </div>
                <div className="flex items-center justify-between">
                  <span>Settlement Split:</span>
                  <span className="text-emerald-500 font-bold">85% Dev / 10% Stakers / 5% DAO</span>
                </div>
              </div>

              {/* Action Buttons vs Active Subscription Card */}
              {subscription?.has_active_subscription ? (
                <div className="space-y-3 pt-2">
                  <div className="p-4 rounded-2xl bg-emerald-500/10 border border-emerald-500/30 space-y-2">
                    <div className="flex items-center justify-between text-xs font-mono font-bold text-emerald-600 dark:text-emerald-400">
                      <span>ACTIVE SUBSCRIPTION</span>
                      <span className="flex items-center gap-1">
                        <Clock className="w-3.5 h-3.5" />
                        <span data-testid="agent-subscription-timer">{formatTimer(remainingSeconds)}</span>
                      </span>
                    </div>
                    <p className="text-[11px] font-mono text-slate-600 dark:text-slate-300">
                      You have active access to {agent.name}. Use the dedicated ChatGPT-style interface with saved conversation history.
                    </p>
                  </div>

                  <Link
                    href={`/agents/${agent.id}/chat`}
                    className="w-full py-3.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-white font-bold text-sm shadow-lg transition-colors flex items-center justify-center space-x-2 min-h-[44px]"
                  >
                    <MessageSquare className="w-4 h-4" />
                    <span>Open ChatGPT Agent UI</span>
                  </Link>

                  {subscription.locked_escrows && subscription.locked_escrows.length > 0 && (
                    <div className="p-3.5 rounded-2xl bg-amber-500/10 border border-amber-500/30 space-y-2">
                      <div className="text-[11px] font-mono font-bold text-amber-700 dark:text-amber-400">
                        LOCKED ESCROW FUNDS ({subscription.locked_escrows.reduce((s, e) => s + e.amount_usdc, 0).toFixed(2)} USDC)
                      </div>
                      {subscription.locked_escrows.map((esc) => (
                        <div key={esc.id} className="flex items-center justify-between gap-2 text-xs font-mono">
                          <span className="truncate text-slate-700 dark:text-slate-300">
                            ${esc.amount_usdc.toFixed(2)} USDC · {esc.status}
                          </span>
                          <button
                            type="button"
                            disabled={releasingEscrowId === esc.id}
                            onClick={() => handleReleaseToOwner(esc.id)}
                            className="px-2.5 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-[11px] font-bold inline-flex items-center gap-1 shrink-0 disabled:opacity-50"
                          >
                            <Wallet className="w-3 h-3" />
                            <span>{releasingEscrowId === esc.id ? 'Sending...' : 'Send to Owner'}</span>
                          </button>
                        </div>
                      ))}
                    </div>
                  )}

                  {releaseNotice && (
                    <div className="space-y-2">
                      <p className={`text-[11px] font-mono break-words ${releaseIsError ? 'text-rose-500' : 'text-emerald-600 dark:text-emerald-400'}`}>
                        {releaseNotice}
                      </p>
                      {releaseIsError && releaseNotice.includes('not authorized') && (() => {
                        const oracleMatch = releaseNotice.match(/SETTLEMENT_ORACLE_PRIVATE_KEY \((0x[a-fA-F0-9]{40})\)/);
                        const ownerMatch = releaseNotice.match(/owner (0x[a-fA-F0-9]{40})/);
                        if (!oracleMatch || !ownerMatch) return null;
                        if (!address || address.toLowerCase() !== ownerMatch[1].toLowerCase()) return null;
                        return (
                          <button
                            type="button"
                            disabled={authorizingOracle}
                            onClick={() => handleAuthorizeOracleOnChain(oracleMatch[1] as `0x${string}`, ownerMatch[1])}
                            className="w-full px-3 py-2 rounded-lg bg-amber-600 hover:bg-amber-500 text-white text-[11px] font-mono font-bold disabled:opacity-50"
                          >
                            {authorizingOracle
                              ? 'Authorizing Oracle on Polygon Amoy...'
                              : `Authorize Oracle ${oracleMatch[1].slice(0, 8)}...`}
                          </button>
                        );
                      })()}
                    </div>
                  )}
                </div>
              ) : (
                <div className="space-y-3 pt-2">
                  <button
                    type="button"
                    onClick={() => setIsHireModalOpen(true)}
                    className="w-full py-3.5 rounded-xl bg-gradient-to-r from-cyan-600 via-blue-600 to-purple-600 text-white font-bold text-sm shadow-xl shadow-cyan-500/25 hover:opacity-95 transition-opacity flex items-center justify-center space-x-2 min-h-[44px]"
                  >
                    <Bot className="w-4 h-4" />
                    <span>Hire Agent / Submit Task</span>
                  </button>

                  <button
                    type="button"
                    onClick={() => setIsRentModalOpen(true)}
                    className="w-full py-3 rounded-xl bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 text-slate-800 dark:text-slate-200 font-bold text-xs border border-slate-300 dark:border-slate-700 transition-colors flex items-center justify-center space-x-2 min-h-[44px]"
                  >
                    <Zap className="w-4 h-4 text-cyan-500" />
                    <span>Rent Workspace Container</span>
                  </button>

                  <Link
                    href={`/agents/${agent.id}/chat`}
                    className="w-full py-2.5 rounded-xl border border-indigo-500/30 bg-indigo-500/10 hover:bg-indigo-500/20 text-indigo-600 dark:text-indigo-400 font-bold text-xs transition-colors flex items-center justify-center space-x-2 min-h-[40px]"
                  >
                    <MessageSquare className="w-4 h-4" />
                    <span>Open Separate Chat Interface</span>
                  </Link>
                </div>
              )}

              <div className="text-[10px] text-slate-400 font-mono text-center">
                Guaranteed by AgentChain Oracle Proof
              </div>

            </div>
          </div>

        </div>

        {/* Hire Agent Task Modal */}
        <HireAgentModal
          agent={agent}
          isOpen={isHireModalOpen}
          onClose={() => {
            setIsHireModalOpen(false);
            void loadSubscription();
          }}
          onSubscribed={() => {
            void loadSubscription();
          }}
        />

        {/* Workspace Rental Modal */}
        <RentalCheckoutModal
          agent={agent}
          isOpen={isRentModalOpen}
          onClose={() => setIsRentModalOpen(false)}
          onHire={() => {
            setIsRentModalOpen(false);
            setIsHireModalOpen(true);
          }}
        />

      </div>
    </div>
  );
}

