'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { api, EscrowHistoryEntry } from '@/lib/api-client';
import { useAuth } from '@/hooks/useAuth';

export function EarningsCard({ billingOnly = false }: { billingOnly?: boolean }) {
  const { user } = useAuth();
  const [entries, setEntries] = useState<EscrowHistoryEntry[]>();
  const [error, setError] = useState('');
  const wallet = user?.wallets?.find((entry) => entry.is_primary) ?? user?.wallets?.[0];

  useEffect(() => {
    let active = true;
    api.listEscrowHistory().then((results) => {
      if (active) setEntries(results);
    }).catch((cause) => {
      if (active) setError(cause.message);
    });
    return () => { active = false; };
  }, []);

  const visible = billingOnly ? entries?.filter(({ role }) => role === 'buyer') : entries;
  return (
    <section className="min-w-0 space-y-5">
      <h1 className="text-2xl font-bold">{billingOnly ? 'Billing History & Receipts' : 'Wallet & Payouts'}</h1>
      {!billingOnly && (
        <div className="rounded-xl border border-slate-500/40 p-4">
          <h2 className="font-semibold">Primary wallet</h2>
          <p className="break-all text-sm">{wallet?.address || 'No wallet linked.'}</p>
          <Link href="/dashboard/settings" className="text-cyan-600 underline dark:text-cyan-400">
            Manage linked wallets
          </Link>
        </div>
      )}
      <h2 className="text-lg font-semibold">Task escrow transactions</h2>
      {error && <p role="alert" className="text-rose-600">{error}</p>}
      {!entries && !error && <p role="status">Loading transaction history…</p>}
      {visible?.length === 0 && <p>No task escrow transactions.</p>}
      <ul className="space-y-3">
        {visible?.map((entry) => (
          <li key={entry.id} className="space-y-1 rounded-xl border border-slate-500/40 p-4 text-sm">
            {entry.role === 'buyer' ? (
              <Link href={`/dashboard/tasks?task=${entry.task_id}`} className="break-words font-semibold underline">
                {entry.title}
              </Link>
            ) : <p className="break-words font-semibold">{entry.title}</p>}
            <p>{entry.status} · {entry.amount_usdc} USDC · Chain {entry.chain_id}</p>
            <time dateTime={entry.created_at}>{new Date(entry.created_at).toLocaleString()}</time>
            {entry.deposit_tx_hash && <p className="break-all">Funding {entry.deposit_tx_hash}</p>}
            {entry.settlement_tx_hash && <p className="break-all">Settlement {entry.settlement_tx_hash}</p>}
            {entry.refund_tx_hash && <p className="break-all">Refund {entry.refund_tx_hash}</p>}
          </li>
        ))}
      </ul>
    </section>
  );
}
