'use client';

import React, { useState, useEffect } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { motion } from 'framer-motion';
import {
  Bot,
  ArrowLeft,
  ShieldCheck,
  Zap,
  CheckCircle2,
  ExternalLink,
  Server,
  ShoppingBag,
  Loader2,
  Cpu,
  Terminal,
  Pencil,
  Check,
  X,
} from 'lucide-react';
import { api } from '@/lib/api-client';
import { ValidatorResult } from '@/components/agents/ValidatorResult';
import { OnChainPublishButton } from '@/components/agents/OnChainPublishButton';
import { useINR } from '@/lib/currency';
import { CurrencyDisclaimer } from '@/components/common/CurrencyDisclaimer';

export default function PublishAgentPage() {
  const { formatAsINR, toUSDC, rate } = useINR();
  const params = useParams();
  const agentId = params.id as string;

  const [agent, setAgent] = useState<any>(null);
  const [buildData, setBuildData] = useState<any>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [isValidated, setIsValidated] = useState<boolean>(false);
  const [isPublished, setIsPublished] = useState<boolean>(false);
  const [txHash, setTxHash] = useState<string | null>(null);
  const [isSubmittingReview, setIsSubmittingReview] = useState<boolean>(false);
  const [reviewMessage, setReviewMessage] = useState<string | null>(null);
  const [hasDeployedWorkspace, setHasDeployedWorkspace] = useState<boolean>(false);
  const [isEditingPrice, setIsEditingPrice] = useState<boolean>(false);
  const [priceInputINR, setPriceInputINR] = useState<string>('');
  const [isSavingPrice, setIsSavingPrice] = useState<boolean>(false);
  const [priceError, setPriceError] = useState<string | null>(null);

  useEffect(() => {
    if (agentId) {
      fetchAgentDetails();
    }
  }, [agentId]);

  const fetchAgentDetails = async () => {
    setIsLoading(true);
    try {
      const data = await api.getAgentDetail(agentId);
      setAgent(data);
      if (data?.price_per_call_usdc && rate > 0) {
        setPriceInputINR(String(Math.max(1, Math.round(data.price_per_call_usdc * rate))));
      }
      if (data?.status === 'VALIDATED' || data?.status === 'PENDING_REVIEW' || data?.status === 'APPROVED' || data?.status === 'PUBLISHED') {
        setIsValidated(true);
      }
      if (data?.status === 'PUBLISHED') {
        setIsPublished(true);
        setTxHash(data?.current_version?.onchain_tx_hash || null);
      }

      const versionId = data?.current_version_id || data?.current_version?.id;
      if (versionId) {
        try {
          const b = await api.getBuildStatus(agentId, versionId);
          setBuildData(b);
        } catch {
          setBuildData({ status: 'PROMPT_ONLY' });
        }
      }
      try {
        const myWorkspaces = await api.getMyWorkspaces();
        if (Array.isArray(myWorkspaces)) {
          setHasDeployedWorkspace(
            myWorkspaces.some((ws: any) => ws.agent_id === agentId && ws.status !== 'ERROR')
          );
        }
      } catch {
        // Ignore workspace fetch failures for public/non-authenticated reads
      }
    } catch (err) {
      console.warn('Failed to fetch agent detail:', err);
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <div className="space-y-6 max-w-4xl mx-auto">
      {/* Top Header */}
      <div>
        <Link
          href="/dashboard"
          className="inline-flex items-center space-x-2 text-xs font-mono text-cyan-600 dark:text-cyan-400 hover:underline mb-2"
        >
          <ArrowLeft className="w-3.5 h-3.5" />
          <span>Back to My Agents</span>
        </Link>

        <div className="flex items-center justify-between">
          <div className="flex items-center space-x-3">
            <div className="w-10 h-10 rounded-xl bg-purple-500/10 border border-purple-500/30 flex items-center justify-center text-purple-600 dark:text-purple-400">
              <Zap className="w-6 h-6" />
            </div>
            <div>
              <h1 className="text-2xl font-bold text-slate-900 dark:text-white flex items-center gap-2">
                <span>Publish Agent Version</span>
              </h1>
              <p className="text-xs text-slate-500 font-mono">
                Validate security assertions & broadcast on-chain marketplace registration
              </p>
            </div>
          </div>

          {agent && (
            <span
              className={`px-3 py-1 rounded-full text-xs font-mono font-bold ${
                isPublished
                  ? 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border border-emerald-500/30'
                  : isValidated
                  ? 'bg-cyan-500/10 text-cyan-600 dark:text-cyan-400 border border-cyan-500/30'
                  : 'bg-amber-500/10 text-amber-600 dark:text-amber-400 border border-amber-500/30'
              }`}
            >
              {agent.status || 'DRAFT'}
            </span>
          )}
        </div>
      </div>

      {isLoading ? (
        <div className="p-12 rounded-3xl glass-panel border border-slate-200 dark:border-slate-800 text-center space-y-3 font-mono">
          <Loader2 className="w-8 h-8 text-cyan-500 animate-spin mx-auto" />
          <p className="text-xs text-slate-500">Loading agent configuration...</p>
        </div>
      ) : agent ? (
        <div className="space-y-6">
          {/* Agent Summary Card */}
          <div className="p-6 rounded-3xl glass-panel border border-slate-200 dark:border-slate-800 space-y-4 shadow-xl">
            <div className="flex items-center justify-between pb-3 border-b border-slate-200 dark:border-slate-800">
              <div className="flex items-center space-x-3">
                <Bot className="w-5 h-5 text-cyan-500" />
                <div>
                  <h2 className="text-base font-bold text-slate-900 dark:text-white">{agent.name}</h2>
                  <span className="text-[10px] font-mono text-slate-500 uppercase">{agent.category}</span>
                </div>
              </div>
              <div className="text-right space-y-1">
                {isEditingPrice ? (
                  <div className="flex flex-col items-end gap-1.5">
                    <div className="flex items-center gap-1.5">
                      <span className="text-xs font-mono text-slate-400">₹</span>
                      <input
                        type="number"
                        min="1"
                        step="1"
                        value={priceInputINR}
                        onChange={(e) => {
                          setPriceInputINR(e.target.value);
                          setPriceError(null);
                        }}
                        className="w-24 px-2.5 py-1 rounded-lg bg-slate-50 dark:bg-slate-900 border border-cyan-500/50 text-xs font-mono text-slate-900 dark:text-white focus:outline-none"
                      />
                      <button
                        type="button"
                        disabled={isSavingPrice}
                        onClick={async () => {
                          const parsedInr = parseFloat(priceInputINR);
                          if (!parsedInr || parsedInr < 1) {
                            setPriceError('Enter at least ₹1');
                            return;
                          }
                          const newUsdc = Number(toUSDC(parsedInr).toFixed(6));
                          setIsSavingPrice(true);
                          setPriceError(null);
                          try {
                            const updated = await api.updateAgent(agentId, { price_per_call_usdc: newUsdc });
                            setAgent((prev: any) => ({ ...prev, price_per_call_usdc: updated.price_per_call_usdc }));
                            setIsEditingPrice(false);
                          } catch (err: any) {
                            setPriceError(err?.message || 'Failed to update price');
                          } finally {
                            setIsSavingPrice(false);
                          }
                        }}
                        className="p-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50"
                        title="Save price"
                      >
                        {isSavingPrice ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Check className="w-3.5 h-3.5" />}
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setIsEditingPrice(false);
                          setPriceError(null);
                        }}
                        className="p-1.5 rounded-lg bg-slate-200 dark:bg-slate-800 text-slate-600 dark:text-slate-300 hover:bg-slate-300 dark:hover:bg-slate-700"
                        title="Cancel"
                      >
                        <X className="w-3.5 h-3.5" />
                      </button>
                    </div>
                    <div className="text-[10px] font-mono text-slate-400">
                      ≈ {toUSDC(parseFloat(priceInputINR) || 0).toFixed(4)} USDC / call
                    </div>
                    {priceError && <div className="text-[10px] font-mono text-rose-500">{priceError}</div>}
                  </div>
                ) : (
                  <>
                    <div className="flex items-center justify-end gap-2">
                      <div className="text-xs font-mono font-bold text-slate-900 dark:text-white">
                        {formatAsINR(agent.price_per_call_usdc || 0.05)} / call
                      </div>
                      <button
                        type="button"
                        onClick={() => {
                          setPriceInputINR(String(Math.max(1, Math.round((agent.price_per_call_usdc || 0.05) * rate))));
                          setPriceError(null);
                          setIsEditingPrice(true);
                        }}
                        className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-cyan-500/10 hover:bg-cyan-500/20 text-cyan-600 dark:text-cyan-400 text-[10px] font-mono font-bold border border-cyan-500/30 transition-colors"
                      >
                        <Pencil className="w-2.5 h-2.5" />
                        <span>Edit</span>
                      </button>
                    </div>
                    <div className="text-[10px] font-mono text-slate-400">
                      (≈ ${(agent.price_per_call_usdc || 0.05).toFixed(2)} USDC)
                    </div>
                  </>
                )}
              </div>
            </div>

            <div className="pt-1">
              <CurrencyDisclaimer short />
            </div>

            <p className="text-xs text-slate-600 dark:text-slate-400 leading-relaxed">
              {agent.description}
            </p>

            <div className="flex flex-col sm:flex-row sm:items-center justify-between font-mono text-xs text-slate-500 pt-2 gap-2">
              <div className="flex items-center space-x-1.5">
                <Cpu className="w-3.5 h-3.5 text-purple-500" />
                <span>
                  {agent.current_version?.model_provider || 'openai'} ({agent.current_version?.model_name || 'gpt-4o'})
                </span>
              </div>

              <div className="flex items-center space-x-3">
                <span>Version: {agent.current_version?.version || 'v1.0.0'}</span>

                {buildData && (
                  <span
                    className={`px-2.5 py-0.5 rounded text-[10px] font-mono font-bold ${
                      buildData.status === 'SUCCEEDED'
                        ? 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border border-emerald-500/30'
                        : buildData.status === 'BUILDING'
                        ? 'bg-cyan-500/10 text-cyan-600 dark:text-cyan-400 border border-cyan-500/30 animate-pulse'
                        : buildData.status === 'FAILED' || buildData.status === 'BLOCKED_SECRET'
                        ? 'bg-rose-500/10 text-rose-600 dark:text-rose-400 border border-rose-500/30'
                        : 'bg-slate-500/10 text-slate-400 border border-slate-500/30'
                    }`}
                  >
                    Container Build: {buildData.status}
                  </span>
                )}

                {(agent.current_version_id || agent.current_version?.id) && (
                  <Link
                    href={`/dashboard/agents/${agent.id}/versions/${agent.current_version_id || agent.current_version?.id}/build`}
                    className="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 text-cyan-300 font-mono text-[11px] font-bold border border-cyan-500/30 transition-colors inline-flex items-center space-x-1"
                  >
                    <Terminal className="w-3 h-3 text-cyan-400" />
                    <span>View Build Console</span>
                  </Link>
                )}
              </div>
            </div>
          </div>

          {/* Flow Stepper Indicator */}
          <div className="grid grid-cols-2 gap-4 font-mono text-xs">
            <div
              className={`p-4 rounded-2xl border flex items-center space-x-3 ${
                isValidated
                  ? 'bg-cyan-500/10 border-cyan-500/40 text-cyan-600 dark:text-cyan-400 font-bold'
                  : 'bg-slate-100 dark:bg-slate-900 border-slate-200 dark:border-slate-800 text-slate-400'
              }`}
            >
              <div className="w-7 h-7 rounded-full bg-cyan-500/20 flex items-center justify-center font-bold">1</div>
              <div>
                <p>Stage 1: Static Validator</p>
                <p className="text-[10px] opacity-70">{isValidated ? 'PASSED' : 'Pending Run'}</p>
              </div>
            </div>

            <div
              className={`p-4 rounded-2xl border flex items-center space-x-3 ${
                isPublished
                  ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-600 dark:text-emerald-400 font-bold'
                  : isValidated
                  ? 'bg-purple-500/10 border-purple-500/40 text-purple-600 dark:text-purple-400 font-bold'
                  : 'bg-slate-100 dark:bg-slate-900 border-slate-200 dark:border-slate-800 text-slate-400'
              }`}
            >
              <div className="w-7 h-7 rounded-full bg-purple-500/20 flex items-center justify-center font-bold">2</div>
              <div>
                <p>Stage 2: On-Chain Broadcast</p>
                <p className="text-[10px] opacity-70">{isPublished ? 'CONFIRMED ON-CHAIN' : 'Awaiting Stage 1'}</p>
              </div>
            </div>
          </div>

          {/* Stage 1: Static Security Validator */}
          <ValidatorResult
            agentId={agentId}
            autoValidate={agent.status === 'DRAFT' || agent.status === 'VALIDATION_FAILED'}
            initialPassed={isValidated || isPublished}
            onValidated={(passed) => {
              setIsValidated(passed);
              if (passed && agent.status !== 'PUBLISHED' && agent.status !== 'APPROVED' && agent.status !== 'PENDING_REVIEW') {
                setAgent((prev: any) => (prev ? { ...prev, status: 'VALIDATED' } : prev));
              }
            }}
          />

          {/* Optional Governance Moderation Submission */}
          {agent.status === 'VALIDATED' && (
            <div className="p-5 rounded-3xl glass-panel border border-amber-500/30 bg-amber-500/5 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
              <div className="space-y-1">
                <h3 className="text-sm font-bold text-slate-900 dark:text-white flex items-center gap-2">
                  <ShieldCheck className="w-4 h-4 text-amber-500" />
                  <span>Submit to Admin Governance Queue</span>
                </h3>
                <p className="text-xs font-mono text-slate-500 dark:text-slate-400">
                  Route this validated agent version for conflict-of-interest-protected administrative approval, or deploy directly below.
                </p>
                {reviewMessage && <p className="text-xs font-mono text-amber-600 dark:text-amber-400">{reviewMessage}</p>}
              </div>
              <button
                type="button"
                disabled={isSubmittingReview}
                onClick={async () => {
                  setIsSubmittingReview(true);
                  setReviewMessage(null);
                  try {
                    const res = await api.submitAgentForReview(agentId);
                    setAgent((prev: any) => (prev ? { ...prev, status: res.new_status } : prev));
                    setReviewMessage('Submitted to Admin Moderation Queue (PENDING_REVIEW).');
                  } catch (err: any) {
                    setReviewMessage(err?.message || 'Could not submit for review.');
                  } finally {
                    setIsSubmittingReview(false);
                  }
                }}
                className="px-4 py-2.5 rounded-xl bg-amber-600 hover:bg-amber-500 text-white font-mono font-bold text-xs shrink-0 disabled:opacity-50"
              >
                {isSubmittingReview ? 'Submitting...' : 'Submit to Admin Review'}
              </button>
            </div>
          )}

          {agent.status === 'PENDING_REVIEW' && (
            <div className="p-5 rounded-3xl glass-panel border border-amber-500/30 bg-amber-500/5 space-y-1.5">
              <h3 className="text-sm font-bold text-slate-900 dark:text-white flex items-center gap-2">
                <ShieldCheck className="w-4 h-4 text-amber-500" />
                <span>Awaiting Independent Admin Approval (PENDING_REVIEW)</span>
              </h3>
              <p className="text-xs font-mono text-slate-600 dark:text-slate-400">
                This agent is in the Admin Moderation Queue. An administrator (other than the agent owner) must approve it at{' '}
                <Link href="/admin/moderation" className="underline font-bold text-amber-600 dark:text-amber-400">/admin/moderation</Link>{' '}
                before it can be published on-chain.
              </p>
            </div>
          )}

          {/* Stage 2: On-Chain Publish Button */}
          <OnChainPublishButton
            agentId={agentId}
            versionHash={agent.current_version?.version || 'v1.0.0'}
            isValidated={isValidated && ['VALIDATED', 'APPROVED', 'PAUSED', 'PUBLISHED'].includes(agent.status)}
            isAlreadyPublished={isPublished}
            existingTxHash={txHash || agent.current_version?.onchain_tx_hash}
            onPublished={(hash) => {
              setIsPublished(true);
              setTxHash(hash);
            }}
          />

          {/* Next Step Links when Published */}
          {isPublished && (
            <motion.div
              initial={{ opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              className="p-6 rounded-3xl glass-panel border border-emerald-500/30 bg-emerald-500/5 space-y-4"
            >
              <h3 className="text-base font-bold text-slate-900 dark:text-white flex items-center gap-2">
                <CheckCircle2 className="w-5 h-5 text-emerald-500" />
                <span>Next Actions for Your Published Agent</span>
              </h3>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 pt-2">
                {!hasDeployedWorkspace ? (
                  <Link
                    href="/dashboard/deploy"
                    className="p-4 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 hover:border-cyan-500 transition-all flex items-center space-x-3 text-slate-900 dark:text-white font-bold text-xs"
                  >
                    <Server className="w-5 h-5 text-cyan-500 shrink-0" />
                    <div>
                      <p>Deploy to Virtual Workspace</p>
                      <p className="text-[10px] font-mono text-slate-500 font-normal">Provision isolated runtime node</p>
                    </div>
                  </Link>
                ) : (
                  <Link
                    href="/dashboard/workspaces"
                    className="p-4 rounded-2xl bg-white dark:bg-slate-900 border border-emerald-500/30 hover:border-emerald-500 transition-all flex items-center space-x-3 text-slate-900 dark:text-white font-bold text-xs"
                  >
                    <Server className="w-5 h-5 text-emerald-500 shrink-0" />
                    <div>
                      <p>Workspace Already Deployed</p>
                      <p className="text-[10px] font-mono text-emerald-600 dark:text-emerald-400 font-normal">Manage runtime in My Workspaces →</p>
                    </div>
                  </Link>
                )}

                <Link
                  href="/marketplace"
                  className="p-4 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 hover:border-purple-500 transition-all flex items-center space-x-3 text-slate-900 dark:text-white font-bold text-xs"
                >
                  <ShoppingBag className="w-5 h-5 text-purple-500 shrink-0" />
                  <div>
                    <p>View in Public Marketplace</p>
                    <p className="text-[10px] font-mono text-slate-500 font-normal">Verify listing in public registry</p>
                  </div>
                </Link>
              </div>
            </motion.div>
          )}
        </div>
      ) : null}
    </div>
  );
}
