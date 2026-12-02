'use client';

import Link from 'next/link';
import { ArrowRight, X } from 'lucide-react';
import type { MarketplaceAgentDetail } from '@/lib/api/marketplace';

interface RentalCheckoutModalProps {
  agent: MarketplaceAgentDetail | null;
  isOpen: boolean;
  onClose: () => void;
  onHire?: () => void;
}

export function RentalCheckoutModal({ agent, isOpen, onClose, onHire }: RentalCheckoutModalProps) {
  if (!isOpen || !agent) return null;

  const actionClass = 'inline-flex items-center gap-2 rounded-xl bg-cyan-700 px-4 py-2.5 text-sm font-semibold text-white hover:bg-cyan-800';

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto bg-slate-950/80 p-4">
      <section
        role="dialog"
        aria-modal="true"
        aria-labelledby="rental-checkout-title"
        className="w-full max-w-md space-y-5 rounded-3xl bg-white p-6 text-slate-900 shadow-2xl dark:bg-slate-900 dark:text-white"
      >
        <header className="flex items-center justify-between gap-4">
          <h2 id="rental-checkout-title" className="text-xl font-bold">Workspace rental unavailable</h2>
          <button type="button" aria-label="Close workspace rental" onClick={onClose} className="rounded-xl p-2 hover:bg-slate-100 dark:hover:bg-slate-800">
            <X className="h-5 w-5" />
          </button>
        </header>
        <p className="text-sm text-slate-600 dark:text-slate-300">
          Rental checkout lacks verified on-chain lease settlement. You can submit an escrow-backed task to {agent.name} through Hire &amp; Run.
        </p>
        <div className="flex justify-end">
          {onHire ? (
            <button type="button" onClick={onHire} className={actionClass}>
              Open Hire &amp; Run <ArrowRight className="h-4 w-4" />
            </button>
          ) : (
            <Link href={`/agents/${agent.id}`} className={actionClass}>
              Open agent <ArrowRight className="h-4 w-4" />
            </Link>
          )}
        </div>
      </section>
    </div>
  );
}
