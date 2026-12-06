'use client';

import { useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import {
  AlertTriangle,
  ArrowDownLeft,
  ArrowUpRight,
  Check,
  CheckCircle2,
  Clock,
  Coins,
  Copy,
  FileText,
  Layers,
  Receipt,
  RefreshCw,
  Send,
  ShieldCheck,
  Wallet,
} from 'lucide-react';
import { useAccount, useWriteContract } from 'wagmi';
import { api, EscrowHistoryEntry, FinancialSummary } from '@/lib/api-client';
import { AGENT_MARKETPLACE_ABI, AGENT_MARKETPLACE_ADDRESS } from '@/lib/contracts/agentMarketplace';
import { amoyGasOverrides, settlementChain } from '@/lib/wagmi-config';
import { useAuth } from '@/hooks/useAuth';

function getStatusBadgeClass(status: string): string {
  switch (status.toUpperCase()) {
    case 'SETTLED':
      return 'border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300';
    case 'FUNDED':
    case 'LOCKED':
    case 'IN_PROGRESS':
      return 'border-indigo-500/30 bg-indigo-500/10 text-indigo-700 dark:text-indigo-300';
    case 'DISPUTED':
      return 'border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300';
    case 'REFUNDED':
    case 'CANCELLED':
      return 'border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300';
    default:
      return 'border-slate-500/30 bg-slate-500/10 text-slate-700 dark:text-slate-300';
  }
}

export function EarningsCard({ billingOnly = false }: { billingOnly?: boolean }) {
  const { user } = useAuth();
  const { address } = useAccount();
  const { writeContractAsync } = useWriteContract();
  const [entries, setEntries] = useState<EscrowHistoryEntry[]>();
  const [summary, setSummary] = useState<FinancialSummary | null>(null);
  const [error, setError] = useState('');
  const [refreshing, setRefreshing] = useState(false);
  const [statusFilter, setStatusFilter] = useState<'ALL' | 'SETTLED' | 'ACTIVE' | 'DISPUTED'>('ALL');
  const [copiedHash, setCopiedHash] = useState<string | null>(null);
  const [disputeId, setDisputeId] = useState<string | null>(null);
  const [disputeReason, setDisputeReason] = useState('');
  const [disputeError, setDisputeError] = useState('');
  const [submittingDispute, setSubmittingDispute] = useState(false);
  const [withdrawAmount, setWithdrawAmount] = useState('');
  const [withdrawStatus, setWithdrawStatus] = useState('');
  const [releasingId, setReleasingId] = useState<string | null>(null);
  const wallet = user?.wallets?.find((entry) => entry.is_primary) ?? user?.wallets?.[0];

  const loadData = async (isManual = false) => {
    if (isManual) setRefreshing(true);
    const [escrowsRes, summaryRes] = await Promise.allSettled([
      api.listEscrowHistory(),
      billingOnly ? Promise.resolve(null) : api.getFinancialSummary(),
    ]);
    if (escrowsRes.status === 'fulfilled') {
      setEntries(escrowsRes.value);
      setError('');
    } else {
      setError(escrowsRes.reason?.message || 'Unable to load escrow history');
    }
    if (summaryRes.status === 'fulfilled' && summaryRes.value) {
      setSummary(summaryRes.value);
    }
    if (isManual) setRefreshing(false);
  };

  useEffect(() => {
    let active = true;
    Promise.allSettled([
      api.listEscrowHistory(),
      billingOnly ? Promise.resolve(null) : api.getFinancialSummary(),
    ]).then(([escrowsRes, summaryRes]) => {
      if (!active) return;
      if (escrowsRes.status === 'fulfilled') {
        setEntries(escrowsRes.value);
      } else {
        setError(escrowsRes.reason?.message || 'Unable to load escrow history');
      }
      if (summaryRes.status === 'fulfilled' && summaryRes.value) {
        setSummary(summaryRes.value);
      }
    });
    return () => { active = false; };
  }, [billingOnly]);

  const handleCopy = async (value: string) => {
    try {
      await navigator.clipboard.writeText(value);
      setCopiedHash(value);
      setTimeout(() => {
        setCopiedHash((prev) => (prev === value ? null : prev));
      }, 1800);
    } catch {
      // Clipboard unavailable in restricted browser contexts
    }
  };

  const handleDisputeSubmit = async (entry: EscrowHistoryEntry) => {
    if (disputeReason.trim().length < 5) {
      setDisputeError('Please enter at least 5 characters describing the issue.');
      return;
    }
    setSubmittingDispute(true);
    setDisputeError('');
    let txHash: string | undefined;
    try {
      if (address && entry.escrow_identifier && entry.deposit_tx_hash) {
        try {
          txHash = await writeContractAsync({
            address: AGENT_MARKETPLACE_ADDRESS,
            abi: AGENT_MARKETPLACE_ABI,
            functionName: 'raiseDispute',
            args: [entry.escrow_identifier as `0x${string}`, disputeReason.trim()],
            ...amoyGasOverrides(entry.chain_id || settlementChain.id),
          });
        } catch {
          // Proceed with backend dispute sync even if wallet signature is declined or unavailable
        }
      }
      await api.raiseEscrowDispute(entry.id, disputeReason.trim(), txHash);
      setEntries((prev) =>
        prev?.map((item) => (item.id === entry.id ? { ...item, status: 'DISPUTED' } : item))
      );
      setDisputeId(null);
      setDisputeReason('');
    } catch (cause) {
      setDisputeError(cause instanceof Error ? cause.message : 'Unable to submit dispute');
    } finally {
      setSubmittingDispute(false);
    }
  };

  const handleWithdraw = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!wallet?.address) {
      setWithdrawStatus('Link a primary wallet before requesting a payout.');
      return;
    }
    const amt = Number(withdrawAmount);
    if (!amt || amt <= 0) {
      setWithdrawStatus('Enter a valid positive USDC amount.');
      return;
    }
    setWithdrawStatus('Submitting payout request...');
    try {
      await api.requestWithdrawal(wallet.address, amt);
      const updated = await api.getFinancialSummary();
      setSummary(updated);
      setWithdrawAmount('');
      setWithdrawStatus('Withdrawal requested.');
    } catch (cause) {
      setWithdrawStatus(cause instanceof Error ? cause.message : 'Withdrawal failed');
    }
  };

  const handleReleaseToOwner = async (entry: EscrowHistoryEntry) => {
    setReleasingId(entry.id);
    setDisputeError('');
    try {
      const res = await api.releaseEscrow(entry.id);
      setEntries((prev) =>
        prev?.map((item) =>
          item.id === entry.id
            ? {
                ...item,
                status: res.new_status,
                settlement_tx_hash: res.tx_hash || item.settlement_tx_hash,
              }
            : item
        )
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Unable to release locked funds to owner');
    } finally {
      setReleasingId(null);
    }
  };

  const visible = useMemo(
    () => (billingOnly ? entries?.filter(({ role }) => role === 'buyer') : entries),
    [billingOnly, entries]
  );

  const filteredEntries = useMemo(() => {
    if (!visible) return undefined;
    if (statusFilter === 'ALL') return visible;
    if (statusFilter === 'SETTLED') return visible.filter((e) => e.status === 'SETTLED');
    if (statusFilter === 'ACTIVE') {
      return visible.filter((e) => !['SETTLED', 'REFUNDED', 'DISPUTED', 'CANCELLED'].includes(e.status));
    }
    return visible.filter((e) => ['DISPUTED', 'REFUNDED', 'CANCELLED'].includes(e.status));
  }, [visible, statusFilter]);

  const metrics = useMemo(() => {
    const list = visible ?? [];
    const totalCount = list.length;
    const settledEntries = list.filter((e) => e.status === 'SETTLED');
    const activeEntries = list.filter((e) => !['SETTLED', 'REFUNDED', 'DISPUTED', 'CANCELLED'].includes(e.status));
    const settledUsdc = settledEntries.reduce((acc, e) => acc + Number(e.amount_usdc || 0), 0);
    const activeUsdc = activeEntries.reduce((acc, e) => acc + Number(e.amount_usdc || 0), 0);
    const proofCount = list.filter((e) => Boolean(e.proof_of_task_hash)).length;
    return {
      totalCount,
      settledCount: settledEntries.length,
      settledUsdc,
      activeCount: activeEntries.length,
      activeUsdc,
      proofCount,
    };
  }, [visible]);

  return (
    <section className="min-w-0 space-y-6">
      {/* Header Bar */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0 space-y-1">
          <div className="flex items-center gap-2.5">
            <span className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-indigo-600/10 text-indigo-600 ring-1 ring-indigo-500/20 dark:bg-indigo-500/15 dark:text-indigo-400">
              {billingOnly ? <Receipt className="h-5 w-5" /> : <Wallet className="h-5 w-5" />}
            </span>
            <h1 className="truncate text-2xl font-bold tracking-tight text-slate-900 dark:text-slate-100">
              {billingOnly ? 'Billing History & Receipts' : 'Wallet & Payouts'}
            </h1>
          </div>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            {billingOnly
              ? 'Verifiable USDC escrow receipts, on-chain settlement proofs, and dispute controls.'
              : 'Manage linked wallets, multi-agent DAG spending balance, 85% developer settlement payouts, and double-entry audit ledger.'}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => loadData(true)}
            disabled={refreshing}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-700 shadow-sm transition hover:bg-slate-50 disabled:opacity-60 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? 'animate-spin' : ''}`} />
            Refresh
          </button>
          <span className="inline-flex items-center gap-1.5 rounded-xl border border-emerald-500/25 bg-emerald-500/10 px-3 py-2 text-xs font-semibold text-emerald-700 dark:text-emerald-300">
            <ShieldCheck className="h-3.5 w-3.5" />
            {metrics.totalCount} {metrics.totalCount === 1 ? 'Receipt' : 'Receipts'}
          </span>
        </div>
      </div>

      {/* Billing Summary KPI Strip */}
      {billingOnly && (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900/90">
            <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              Total Receipts
            </p>
            <p className="mt-1.5 text-2xl font-bold text-slate-900 dark:text-slate-100">{metrics.totalCount}</p>
            <p className="mt-1 flex items-center gap-1 text-xs text-indigo-600 dark:text-indigo-400">
              <FileText className="h-3.5 w-3.5" /> Buyer task escrows
            </p>
          </div>

          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900/90">
            <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              Settled Volume (USDC)
            </p>
            <p className="mt-1.5 font-mono text-2xl font-bold text-emerald-600 dark:text-emerald-400">
              ${metrics.settledUsdc.toFixed(4)}
            </p>
            <p className="mt-1 flex items-center gap-1 text-xs text-emerald-600 dark:text-emerald-400">
              <CheckCircle2 className="h-3.5 w-3.5" /> {metrics.settledCount} settled on-chain
            </p>
          </div>

          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900/90">
            <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              Locked in Escrow
            </p>
            <p className="mt-1.5 font-mono text-2xl font-bold text-indigo-600 dark:text-indigo-400">
              ${metrics.activeUsdc.toFixed(4)}
            </p>
            <p className="mt-1 flex items-center gap-1 text-xs text-slate-500 dark:text-slate-400">
              <Clock className="h-3.5 w-3.5" /> {metrics.activeCount} active escrows
            </p>
          </div>

          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900/90">
            <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              Proofs Anchored
            </p>
            <p className="mt-1.5 text-2xl font-bold text-slate-900 dark:text-slate-100">{metrics.proofCount}</p>
            <p className="mt-1 flex items-center gap-1 text-xs text-cyan-600 dark:text-cyan-400">
              <ShieldCheck className="h-3.5 w-3.5" /> Keccak-256 verified
            </p>
          </div>
        </div>
      )}

      {/* Wallet Overview Cards */}
      {!billingOnly && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
          <div className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900/90">
            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                  Primary wallet
                </h2>
                <span className="inline-flex h-7 w-7 items-center justify-center rounded-lg bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                  <Wallet className="h-4 w-4" />
                </span>
              </div>
              <p className="break-all rounded-xl border border-slate-200/80 bg-slate-50 px-3 py-2 font-mono text-xs text-slate-700 dark:border-slate-800 dark:bg-slate-950/70 dark:text-slate-300">
                {wallet?.address || 'No wallet linked.'}
              </p>
            </div>
            <div className="mt-3 flex items-center justify-between gap-2">
              <Link
                href="/dashboard/settings"
                className="inline-flex items-center gap-1 text-xs font-semibold text-indigo-600 hover:text-indigo-500 dark:text-indigo-400"
              >
                Manage linked wallets
                <ArrowUpRight className="h-3.5 w-3.5" />
              </Link>
              {wallet?.address && (
                <button
                  type="button"
                  onClick={() => handleCopy(wallet.address)}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
                >
                  {copiedHash === wallet.address ? (
                    <>
                      <Check className="h-3 w-3 text-emerald-500" /> Copied
                    </>
                  ) : (
                    <>
                      <Copy className="h-3 w-3" /> Copy
                    </>
                  )}
                </button>
              )}
            </div>
          </div>

          <div className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900/90">
            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                  Wallet Spending Balance (Multi-Agent DAG)
                </h2>
                <span className="inline-flex h-7 w-7 items-center justify-center rounded-lg bg-cyan-500/10 text-cyan-600 dark:text-cyan-400">
                  <Coins className="h-4 w-4" />
                </span>
              </div>
              <p className="font-mono text-2xl font-bold text-cyan-600 dark:text-cyan-400">
                ${(summary?.spending_balance_usdc ?? 0).toFixed(4)} USDC
              </p>
            </div>
            <div className="mt-3">
              <button
                type="button"
                onClick={async () => {
                  try {
                    await api.topupWallet(25.0);
                    const updated = await api.getFinancialSummary();
                    setSummary(updated);
                  } catch (cause) {
                    setError(cause instanceof Error ? cause.message : 'Unable to add demo USDC');
                  }
                }}
                className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white shadow-sm transition hover:bg-indigo-500"
              >
                + Add $25 Demo USDC
              </button>
            </div>
          </div>

          <div className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900/90">
            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                  Developer Earnings (85% Settlement Split)
                </h2>
                <span className="inline-flex h-7 w-7 items-center justify-center rounded-lg bg-emerald-500/10 text-emerald-600 dark:text-emerald-400">
                  <Layers className="h-4 w-4" />
                </span>
              </div>
              <p className="font-mono text-2xl font-bold text-emerald-600 dark:text-emerald-400">
                ${(summary?.available_balance_usdc ?? 0).toFixed(4)} USDC
              </p>
            </div>
            <div className="mt-3 space-y-1.5">
              {wallet?.address && (summary?.available_balance_usdc ?? 0) > 0 && (
                <form onSubmit={handleWithdraw} className="flex flex-wrap items-center gap-2">
                  <input
                    type="number"
                    step="0.01"
                    min="0.01"
                    max={summary?.available_balance_usdc ?? undefined}
                    value={withdrawAmount}
                    onChange={(e) => setWithdrawAmount(e.target.value)}
                    placeholder="Amount USDC"
                    className="w-32 rounded-xl border border-slate-300 bg-transparent px-3 py-1.5 text-xs focus:border-indigo-500 focus:outline-none dark:border-slate-700"
                  />
                  <button
                    type="submit"
                    className="inline-flex items-center gap-1 rounded-xl bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white shadow-sm transition hover:bg-emerald-500"
                  >
                    <Send className="h-3 w-3" />
                    Withdraw
                  </button>
                </form>
              )}
              {withdrawStatus && <p className="text-xs text-slate-500 dark:text-slate-400">{withdrawStatus}</p>}
            </div>
          </div>
        </div>
      )}

      {/* Double-Entry Ledger Journal */}
      {!billingOnly && summary && summary.recent_entries.length > 0 && (
        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900/90 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
                Double-Entry Ledger Journal
              </h2>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Immutable credit and debit entries across wallet top-ups, DAG executions, and escrow settlements.
              </p>
            </div>
            <span className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] font-medium text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300">
              {summary.recent_entries.length} entries
            </span>
          </div>

          <div className="overflow-x-auto rounded-xl border border-slate-200/80 dark:border-slate-800">
            <table className="w-full min-w-[640px] text-left text-xs">
              <thead className="bg-slate-50/90 dark:bg-slate-950/60">
                <tr className="border-b border-slate-200 text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:border-slate-800 dark:text-slate-400">
                  <th className="px-3.5 py-2.5">Type</th>
                  <th className="px-3.5 py-2.5">Amount</th>
                  <th className="px-3.5 py-2.5">Balance After</th>
                  <th className="px-3.5 py-2.5">Description</th>
                  <th className="px-3.5 py-2.5">Timestamp</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 font-mono dark:divide-slate-800/80">
                {summary.recent_entries.map((row) => {
                  const isDebit = row.type.toUpperCase() === 'DEBIT';
                  return (
                    <tr key={row.id} className="transition hover:bg-slate-50/70 dark:hover:bg-slate-800/40">
                      <td className="px-3.5 py-2.5">
                        <span
                          className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-semibold ${
                            isDebit
                              ? 'border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300'
                              : 'border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
                          }`}
                        >
                          {isDebit ? (
                            <ArrowUpRight className="h-3 w-3" />
                          ) : (
                            <ArrowDownLeft className="h-3 w-3" />
                          )}
                          {row.type}
                        </span>
                      </td>
                      <td className="px-3.5 py-2.5 font-semibold text-slate-900 dark:text-slate-100">
                        {row.amount.toFixed(6)} USDC
                      </td>
                      <td className="px-3.5 py-2.5 text-slate-600 dark:text-slate-300">
                        {row.balance_after.toFixed(6)} USDC
                      </td>
                      <td className="px-3.5 py-2.5 font-sans text-slate-700 dark:text-slate-300">
                        {row.description}
                      </td>
                      <td className="px-3.5 py-2.5 text-slate-500 dark:text-slate-400">
                        {new Date(row.created_at).toLocaleString()}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Task Escrow Transactions */}
      <div className="space-y-4">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-100">
              Task escrow transactions
            </h2>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              On-chain escrow lifecycle, verification proofs, and settlement hashes.
            </p>
          </div>

          {visible && visible.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5 rounded-xl border border-slate-200 bg-white p-1 shadow-sm dark:border-slate-800 dark:bg-slate-900">
              {(
                [
                  { id: 'ALL', label: 'All' },
                  { id: 'SETTLED', label: 'Settled' },
                  { id: 'ACTIVE', label: 'In Escrow' },
                  { id: 'DISPUTED', label: 'Disputed' },
                ] as const
              ).map((tab) => {
                const active = statusFilter === tab.id;
                return (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => setStatusFilter(tab.id)}
                    className={`rounded-lg px-2.5 py-1 text-xs font-medium transition ${
                      active
                        ? 'bg-indigo-600 text-white shadow-sm'
                        : 'text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800'
                    }`}
                  >
                    {tab.label}
                  </button>
                );
              })}
            </div>
          )}
        </div>

        {error && (
          <div role="alert" className="flex items-center gap-2 rounded-xl border border-rose-500/30 bg-rose-500/10 p-3.5 text-sm text-rose-700 dark:text-rose-300">
            <AlertTriangle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {!entries && !error && (
          <div role="status" className="rounded-2xl border border-slate-200 bg-white p-6 text-sm text-slate-500 shadow-sm dark:border-slate-800 dark:bg-slate-900/90 dark:text-slate-400">
            Loading transaction history…
          </div>
        )}

        {filteredEntries?.length === 0 && (
          <div className="rounded-2xl border border-dashed border-slate-300 bg-white/70 p-8 text-center dark:border-slate-700 dark:bg-slate-900/50">
            <Receipt className="mx-auto h-8 w-8 text-slate-400" />
            <p className="mt-2 text-sm font-medium text-slate-700 dark:text-slate-300">
              No task escrow transactions.
            </p>
            <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
              Submit an agent task or DAG workflow to generate verifiable escrow receipts.
            </p>
          </div>
        )}

        <ul className="space-y-4">
          {filteredEntries?.map((entry) => {
            const canDispute = !['SETTLED', 'REFUNDED', 'DISPUTED', 'CANCELLED'].includes(entry.status);
            const hashRows = [
              entry.proof_of_task_hash ? { label: 'Proof', value: entry.proof_of_task_hash, accent: 'text-indigo-600 dark:text-indigo-400' } : null,
              entry.deposit_tx_hash ? { label: 'Funding', value: entry.deposit_tx_hash, accent: 'text-cyan-600 dark:text-cyan-400' } : null,
              entry.settlement_tx_hash ? { label: 'Settlement', value: entry.settlement_tx_hash, accent: 'text-emerald-600 dark:text-emerald-400' } : null,
              entry.refund_tx_hash ? { label: 'Refund', value: entry.refund_tx_hash, accent: 'text-rose-600 dark:text-rose-400' } : null,
            ].filter((row): row is { label: string; value: string; accent: string } => Boolean(row));

            return (
              <li
                key={entry.id}
                className="overflow-hidden rounded-2xl border border-slate-200 bg-white p-5 text-sm shadow-sm transition hover:border-indigo-300/80 dark:border-slate-800 dark:bg-slate-900/90 dark:hover:border-indigo-700/60"
              >
                <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                  <div className="min-w-0 space-y-2">
                    <div className="flex flex-wrap items-center gap-2">
                      {entry.role === 'buyer' ? (
                        <Link
                          href={`/dashboard/tasks?task=${entry.task_id}`}
                          className="inline-flex items-center gap-1.5 break-words text-base font-semibold text-slate-900 hover:text-indigo-600 dark:text-slate-100 dark:hover:text-indigo-400"
                        >
                          <span>{entry.title}</span>
                          <ArrowUpRight className="h-4 w-4 shrink-0 text-slate-400" />
                        </Link>
                      ) : (
                        <p className="break-words text-base font-semibold text-slate-900 dark:text-slate-100">
                          {entry.title}
                        </p>
                      )}
                      <span
                        className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-wide ${getStatusBadgeClass(entry.status)}`}
                      >
                        {entry.status === 'SETTLED' && <CheckCircle2 className="h-3 w-3" />}
                        {entry.status}
                      </span>
                      <span className="rounded-full border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] font-medium capitalize text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300">
                        {entry.role}
                      </span>
                    </div>

                    <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500 dark:text-slate-400">
                      <span className="inline-flex items-center gap-1 rounded-lg bg-slate-100 px-2 py-0.5 font-mono text-slate-700 dark:bg-slate-800 dark:text-slate-200">
                        {entry.status} · {entry.amount_usdc} USDC · Chain {entry.chain_id}
                      </span>
                      <span className="inline-flex items-center gap-1">
                        <Clock className="h-3.5 w-3.5" />
                        <time dateTime={entry.created_at}>{new Date(entry.created_at).toLocaleString()}</time>
                      </span>
                    </div>
                  </div>

                  <div className="flex shrink-0 flex-wrap items-center gap-2 sm:flex-col sm:items-end">
                    <div className="rounded-xl border border-emerald-500/25 bg-emerald-500/10 px-3 py-1.5 text-right">
                      <p className="text-[10px] font-semibold uppercase tracking-wider text-emerald-700/80 dark:text-emerald-300/80">
                        Escrow Amount
                      </p>
                      <p className="font-mono text-sm font-bold text-emerald-700 dark:text-emerald-300">
                        {entry.amount_usdc} USDC
                      </p>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      {entry.role === 'buyer' && canDispute && (
                        <button
                          type="button"
                          disabled={releasingId === entry.id}
                          onClick={() => handleReleaseToOwner(entry)}
                          className="rounded-xl bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white shadow-sm transition hover:bg-emerald-500 disabled:opacity-50"
                        >
                          {releasingId === entry.id ? 'Sending...' : 'Send to Owner'}
                        </button>
                      )}
                      {canDispute && disputeId !== entry.id && (
                        <button
                          type="button"
                          onClick={() => {
                            setDisputeId(entry.id);
                            setDisputeReason('');
                            setDisputeError('');
                          }}
                          className="rounded-xl border border-amber-500/40 bg-amber-500/5 px-3 py-1.5 text-xs font-semibold text-amber-700 transition hover:bg-amber-500/15 dark:text-amber-300"
                        >
                          Raise Dispute
                        </button>
                      )}
                    </div>
                  </div>
                </div>

                {hashRows.length > 0 && (
                  <div className="mt-4 divide-y divide-slate-200/70 rounded-xl border border-slate-200/80 bg-slate-50/80 dark:divide-slate-800 dark:border-slate-800 dark:bg-slate-950/60">
                    {hashRows.map((row) => (
                      <div
                        key={`${entry.id}-${row.label}`}
                        className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2 text-xs"
                      >
                        <div className="min-w-0 flex-1">
                          <p className="break-all font-mono text-slate-700 dark:text-slate-300">
                            <span className={`mr-1.5 font-sans font-semibold ${row.accent}`}>
                              {row.label}
                            </span>
                            {' '}
                            {row.value}
                          </p>
                        </div>
                        <button
                          type="button"
                          onClick={() => handleCopy(row.value)}
                          aria-label={`Copy ${row.label} hash`}
                          className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-1 text-[11px] font-medium text-slate-600 transition hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300 dark:hover:bg-slate-800"
                        >
                          {copiedHash === row.value ? (
                            <>
                              <Check className="h-3 w-3 text-emerald-500" />
                              Copied
                            </>
                          ) : (
                            <>
                              <Copy className="h-3 w-3" />
                              Copy
                            </>
                          )}
                        </button>
                      </div>
                    ))}
                  </div>
                )}

                {disputeId === entry.id && (
                  <div className="mt-3 space-y-2.5 rounded-xl border border-amber-500/30 bg-amber-500/5 p-3.5">
                    <p className="text-xs font-semibold text-amber-800 dark:text-amber-300">
                      Submit Escrow Dispute
                    </p>
                    <textarea
                      rows={2}
                      value={disputeReason}
                      onChange={(e) => setDisputeReason(e.target.value)}
                      placeholder="Describe the output mismatch or settlement dispute..."
                      className="w-full rounded-xl border border-slate-300 bg-white p-2.5 text-xs text-slate-800 focus:border-amber-500 focus:outline-none dark:border-slate-700 dark:bg-slate-950 dark:text-slate-200"
                    />
                    {disputeError && <p className="text-xs text-rose-500">{disputeError}</p>}
                    <div className="flex gap-2">
                      <button
                        type="button"
                        disabled={submittingDispute}
                        onClick={() => handleDisputeSubmit(entry)}
                        className="rounded-xl bg-amber-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-amber-500 disabled:opacity-50"
                      >
                        {submittingDispute ? 'Submitting...' : 'Submit Dispute'}
                      </button>
                      <button
                        type="button"
                        onClick={() => setDisputeId(null)}
                        className="rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300"
                      >
                        Cancel
                      </button>
                    </div>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      </div>
    </section>
  );
}
