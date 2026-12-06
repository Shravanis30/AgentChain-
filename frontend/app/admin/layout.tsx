'use client';

import React, { useEffect } from 'react';
import { useRouter } from 'next/navigation';
import { useAuth } from '@/hooks/useAuth';
import {
  ShieldAlert,
  Bot,
  Users,
  Server,
  DollarSign,
  AlertTriangle,
  Activity,
  Lock,
  Loader2,
} from 'lucide-react';
import { PortalShell, PortalNavItem } from '@/components/layout/PortalShell';

export default function AdminLayout({ children }: { children: React.ReactNode }) {
  const { user, roles, isAuthenticated, isLoading } = useAuth();
  const router = useRouter();

  const userRoles = user?.roles && user.roles.length > 0 ? user.roles : roles;
  const isAdmin =
    isAuthenticated &&
    (userRoles.includes('ADMIN') ||
      userRoles.includes('SUPER_ADMIN') ||
      userRoles.includes('admin'));

  useEffect(() => {
    if (!isLoading) {
      if (!isAuthenticated) {
        router.push('/login');
      } else if (!isAdmin) {
        router.push('/dashboard');
      }
    }
  }, [isAuthenticated, isAdmin, isLoading, router]);

  if (isLoading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-[#F8FAFC] dark:bg-slate-950">
        <div className="text-center space-y-3 font-mono text-amber-600 dark:text-amber-500">
          <Loader2 className="w-8 h-8 animate-spin mx-auto text-indigo-600 dark:text-amber-500" />
          <p className="text-xs text-slate-600 dark:text-slate-400">Verifying Administrator Privileges...</p>
        </div>
      </div>
    );
  }

  if (!isAuthenticated || !isAdmin) {
    return null;
  }

  const adminNavItems: PortalNavItem[] = [
    { name: 'Overview', shortName: 'Overview', href: '/admin', icon: ShieldAlert },
    { name: 'Moderation Queue', shortName: 'Moderation', href: '/admin/moderation', icon: Bot },
    { name: 'User Management', shortName: 'Users', href: '/admin/users', icon: Users },
    { name: 'Workspace Monitor', shortName: 'Containers', href: '/admin/workspaces', icon: Server },
    { name: 'Revenue Ledger', shortName: 'Revenue', href: '/admin/revenue', icon: DollarSign },
    { name: 'Disputes Queue', shortName: 'Disputes', href: '/admin/disputes', icon: AlertTriangle },
    { name: 'System Health', shortName: 'Health', href: '/admin/system', icon: Activity },
  ];

  const securityBanner = (
    <div className="bg-gradient-to-r from-amber-50 via-amber-100/70 to-orange-50 dark:from-amber-950/70 dark:via-slate-900 dark:to-red-950/60 border-b border-amber-200 dark:border-amber-500/30 px-3 sm:px-6 py-2">
      <div className="max-w-7xl mx-auto flex items-center justify-between font-mono text-[11px] sm:text-xs gap-2">
        <div className="flex items-center space-x-2 text-amber-800 dark:text-amber-400 font-bold truncate">
          <Lock className="w-3.5 h-3.5 text-amber-600 dark:text-amber-500 shrink-0" />
          <span className="truncate">ADMIN CONSOLE — AUTHORIZED ACCESS ONLY</span>
        </div>
        <div className="text-slate-600 dark:text-slate-400 text-[10px] sm:text-[11px] hidden sm:block shrink-0">
          Signed in as: <span className="text-amber-800 dark:text-amber-400 font-bold">{user?.email}</span>
        </div>
      </div>
    </div>
  );

  return (
    <PortalShell
      mode="admin"
      workspaceSubtitle="GOVERNANCE ADMIN"
      sectionLabel="GOVERNANCE & AUDIT"
      navItems={adminNavItems}
      searchPlaceholder="Search agents, users, escrows, or audit logs..."
      banner={securityBanner}
    >
      {children}
    </PortalShell>
  );
}
