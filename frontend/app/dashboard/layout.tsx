'use client';

import React, { useEffect } from 'react';
import { useRouter } from 'next/navigation';
import { useAuth } from '@/hooks/useAuth';
import {
  Bot,
  PlusCircle,
  Server,
  Wallet,
  ShoppingBag,
  FileText,
  Loader2,
  GitBranch,
  User,
  GitMerge,
} from 'lucide-react';
import { PortalShell, PortalNavItem } from '@/components/layout/PortalShell';

export default function DashboardLayout({ children }: { children: React.ReactNode }) {
  const { roles, isAuthenticated, isLoading } = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (!isLoading && !isAuthenticated) {
      router.push('/login');
    }
  }, [isAuthenticated, isLoading, router]);

  if (isLoading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-[#F8FAFC] dark:bg-slate-950">
        <div className="text-center space-y-3 font-mono">
          <Loader2 className="w-8 h-8 text-indigo-600 animate-spin mx-auto" />
          <p className="text-xs text-slate-500">Authenticating session security...</p>
        </div>
      </div>
    );
  }

  if (!isAuthenticated) {
    return null;
  }

  const navItems: PortalNavItem[] = [
    { name: 'My Agents', shortName: 'Agents', href: '/dashboard', icon: Bot },
    { name: 'DAG Orchestrator', shortName: 'Orchestrate', href: '/dashboard/tasks', icon: GitMerge },
    { name: 'Escrow & Wallet', shortName: 'Wallet', href: '/dashboard/wallet', icon: Wallet },
    { name: 'My Workspaces', shortName: 'Workspaces', href: '/dashboard/workspaces', icon: Server },
    { name: 'Deploy Workspace', shortName: 'Deploy', href: '/dashboard/deploy', icon: PlusCircle },
    { name: 'Rent Workspace', shortName: 'Rent', href: '/dashboard/rent', icon: ShoppingBag },
    { name: 'Billing & Invoices', shortName: 'Billing', href: '/dashboard/billing', icon: FileText },
    { name: 'Profile Settings', shortName: 'Profile', href: '/dashboard/settings', icon: User },
    { name: 'Connected Accounts', shortName: 'GitHub', href: '/dashboard/settings/connected-accounts', icon: GitBranch },
  ];

  const isDev = roles.includes('AGENT_OWNER');

  return (
    <PortalShell
      mode="dashboard"
      workspaceSubtitle={isDev ? 'DEVELOPER STUDIO' : 'CLIENT WORKSPACE'}
      sectionLabel="CORE PROTOCOL"
      navItems={navItems}
      searchPlaceholder="Search agents, DAG runs, proof hashes, or escrows..."
    >
      {children}
    </PortalShell>
  );
}
