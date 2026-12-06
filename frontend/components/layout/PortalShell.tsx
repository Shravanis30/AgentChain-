'use client';

import React, { useState, useEffect } from 'react';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { useTheme } from 'next-themes';
import dynamic from 'next/dynamic';
import {
  Menu,
  X,
  Search,
  Sun,
  Moon,
  LogOut,
  ShieldAlert,
  LayoutDashboard,
  ArrowLeft,
} from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { useAuth } from '@/hooks/useAuth';

const ConnectButton = dynamic(
  () => import('@/components/wallet/ConnectButton').then((mod) => mod.ConnectButton),
  {
    ssr: false,
    loading: () => (
      <div className="h-9 w-28 rounded-xl bg-slate-200 dark:bg-slate-800 animate-pulse" />
    ),
  }
);

export interface PortalNavItem {
  name: string;
  shortName: string;
  href: string;
  icon: LucideIcon;
}

interface PortalShellProps {
  mode: 'dashboard' | 'admin';
  workspaceSubtitle: string;
  sectionLabel: string;
  navItems: PortalNavItem[];
  searchPlaceholder: string;
  onSearchSubmit?: (query: string) => void;
  banner?: React.ReactNode;
  children: React.ReactNode;
}

export function PortalShell({
  mode,
  workspaceSubtitle,
  sectionLabel,
  navItems,
  searchPlaceholder,
  onSearchSubmit,
  banner,
  children,
}: PortalShellProps) {
  const { user, roles, logout } = useAuth();
  const pathname = usePathname();
  const router = useRouter();
  const { theme, setTheme } = useTheme();
  const [mounted, setMounted] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');

  useEffect(() => {
    setMounted(true);
  }, []);

  useEffect(() => {
    setDrawerOpen(false);
  }, [pathname]);

  const userRoles = user?.roles && user.roles.length > 0 ? user.roles : roles;
  const isAdmin =
    userRoles.includes('ADMIN') ||
    userRoles.includes('SUPER_ADMIN') ||
    userRoles.includes('admin');
  const primaryRole =
    mode === 'admin'
      ? userRoles.find((r) => r.includes('ADMIN')) || 'ADMIN'
      : userRoles[0] === 'USER'
      ? 'CLIENT'
      : userRoles[0] || 'CLIENT';

  const primaryWallet =
    user?.wallets?.find((w) => w.is_primary)?.address || user?.wallets?.[0]?.address;
  const shortWallet = primaryWallet
    ? `${primaryWallet.slice(0, 6)}...${primaryWallet.slice(-4)}`
    : null;
  const displayName = user?.full_name || user?.email || shortWallet || 'Session User';
  const avatarInitial = displayName.charAt(0).toUpperCase();
  const siweVerified = Boolean(primaryWallet);

  const handleSearch = (e: React.FormEvent) => {
    e.preventDefault();
    const q = searchQuery.trim();
    if (onSearchSubmit) {
      onSearchSubmit(q);
      return;
    }
    if (!q) return;
    if (mode === 'admin') {
      router.push(`/admin/users?q=${encodeURIComponent(q)}`);
    } else {
      router.push(`/marketplace?q=${encodeURIComponent(q)}`);
    }
  };

  const sidebarContent = (
    <div className="flex h-full flex-col justify-between bg-[#0B101D] text-slate-300 select-none">
      <div className="space-y-6 p-4 sm:p-5">
        {/* Sidebar Brand Header matching reference UI */}
        <div className="flex items-center justify-between gap-2">
          <Link href="/" className="flex items-center gap-3 group min-h-[44px]" title="Back to Home">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-indigo-600 text-xs font-extrabold tracking-wider text-white shadow-md shadow-indigo-600/30">
              AC
            </div>
            <div className="min-w-0">
              <div className="flex items-center gap-1.5 text-sm font-bold tracking-tight text-white">
                <span>AgentChain</span>
              </div>
              <div className="text-[10px] font-mono font-semibold uppercase tracking-wider text-slate-400 truncate">
                {workspaceSubtitle}
              </div>
            </div>
          </Link>
          <button
            type="button"
            onClick={() => setDrawerOpen(false)}
            className="lg:hidden rounded-lg p-2 text-slate-400 hover:bg-slate-800 hover:text-white min-h-[44px] min-w-[44px] flex items-center justify-center"
            aria-label="Close Navigation Drawer"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* Navigation Section */}
        <div className="space-y-2">
          <div className="px-3 text-[10px] font-mono font-bold uppercase tracking-widest text-slate-500">
            {sectionLabel}
          </div>
          <nav className="space-y-1">
            {navItems.map((item) => {
              const Icon = item.icon;
              const isActive = pathname === item.href;
              return (
                <Link
                  key={item.name}
                  href={item.href}
                  onClick={() => setDrawerOpen(false)}
                  className={`flex items-center gap-3 rounded-xl px-3 py-2.5 text-xs font-medium transition-all min-h-[44px] ${
                    isActive
                      ? 'bg-indigo-600 text-white font-semibold shadow-md shadow-indigo-600/25'
                      : 'text-slate-400 hover:bg-slate-800/70 hover:text-slate-100'
                  }`}
                >
                  <Icon
                    className={`h-4 w-4 shrink-0 ${
                      isActive ? 'text-white' : mode === 'admin' ? 'text-amber-400/80' : 'text-slate-400'
                    }`}
                  />
                  <span className="truncate">{item.name}</span>
                </Link>
              );
            })}
          </nav>
        </div>
      </div>

      {/* Bottom Session Card matching reference UI */}
      <div className="p-4 border-t border-slate-800/80 space-y-2.5">
        <Link
          href="/"
          className="flex items-center gap-2 px-3 py-2 rounded-lg text-[11px] font-mono text-slate-400 hover:text-white hover:bg-slate-800/60 transition-colors"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          <span>Public Marketplace</span>
        </Link>
        <div className="rounded-xl border border-slate-800 bg-[#111827] p-3 flex items-center gap-3">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-indigo-600 text-xs font-bold text-white">
            {avatarInitial}
          </div>
          <div className="min-w-0 flex-1">
            <div className="truncate text-xs font-semibold text-white">{displayName}</div>
            <div className="flex items-center gap-1.5 text-[10px] font-mono text-emerald-400 truncate mt-0.5">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 shrink-0" />
              <span className="truncate">
                {siweVerified ? 'SIWE VERIFIED' : 'AUTHENTICATED'} • {primaryRole}
              </span>
            </div>
          </div>
        </div>
      </div>
    </div>
  );

  return (
    <div className="min-h-screen flex bg-[#F8FAFC] dark:bg-slate-950 text-slate-900 dark:text-slate-100 transition-colors duration-300">
      {/* Desktop/Laptop Fixed Sidebar (>=1024px) */}
      <aside className="hidden lg:block lg:fixed lg:inset-y-0 lg:left-0 lg:z-40 w-64 h-screen overflow-y-auto border-r border-slate-800 bg-[#0B101D]">
        {sidebarContent}
      </aside>

      {/* Mobile & Tablet Slide-Over Drawer (<1024px) */}
      {drawerOpen && (
        <div className="lg:hidden fixed inset-0 z-50 flex">
          <div
            className="fixed inset-0 bg-slate-950/60 backdrop-blur-xs"
            onClick={() => setDrawerOpen(false)}
            aria-hidden="true"
          />
          <aside className="relative z-10 w-72 max-w-[85vw] h-full overflow-y-auto shadow-2xl border-r border-slate-800 bg-[#0B101D]">
            {sidebarContent}
          </aside>
        </div>
      )}

      {/* Right Workspace Column */}
      <div className="flex-1 min-w-0 flex flex-col pb-20 md:pb-8 lg:pl-64">
        {banner}

        {/* Top Utility Header Bar */}
        <header className="sticky top-0 z-30 h-16 bg-white/95 dark:bg-slate-900/95 backdrop-blur-md border-b border-slate-200 dark:border-slate-800 px-3 sm:px-6 flex items-center justify-between gap-2 sm:gap-4">
          <div className="flex items-center gap-2 sm:gap-3 flex-1 min-w-0">
            <button
              type="button"
              onClick={() => setDrawerOpen(true)}
              className="lg:hidden inline-flex items-center justify-center rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 px-2.5 py-2 text-slate-700 dark:text-slate-200 min-h-[44px] min-w-[44px]"
              aria-label={mode === 'admin' ? 'Toggle Admin Navigation Drawer' : 'Toggle Dashboard Menu Drawer'}
            >
              <Menu className="h-5 w-5" />
            </button>

            <form onSubmit={handleSearch} className="relative flex-1 max-w-md min-w-0">
              <Search className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-400" />
              <input
                type="search"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder={searchPlaceholder}
                className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800/70 pl-9 pr-3 py-2 text-xs text-slate-800 dark:text-slate-100 placeholder:text-slate-400 focus:outline-none focus:ring-2 focus:ring-indigo-500/40"
              />
            </form>
          </div>

          <div className="flex items-center gap-1.5 sm:gap-2.5 shrink-0">
            <div className="hidden xl:flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-emerald-50 dark:bg-emerald-500/10 border border-emerald-200 dark:border-emerald-500/30 text-[11px] font-mono font-semibold text-emerald-700 dark:text-emerald-400">
              <span className="h-2 w-2 rounded-full bg-emerald-500" />
              <span>INDEXER ACTIVE</span>
            </div>

            <div className="hidden lg:flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-slate-100 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-[11px] font-mono font-semibold text-slate-700 dark:text-slate-200">
              <span className="truncate max-w-[140px]">
                {shortWallet || user?.email || 'SESSION'}
              </span>
              <span className="text-slate-400">|</span>
              <span className={mode === 'admin' ? 'text-amber-600 dark:text-amber-400' : 'text-indigo-600 dark:text-indigo-400'}>
                {primaryRole}
              </span>
            </div>

            {isAdmin && mode === 'dashboard' && (
              <Link
                href="/admin"
                className="hidden sm:inline-flex items-center gap-1.5 px-2.5 py-2 rounded-xl bg-amber-500/10 text-amber-700 dark:text-amber-400 border border-amber-500/30 text-xs font-mono font-bold hover:bg-amber-500/20 min-h-[44px]"
              >
                <ShieldAlert className="h-3.5 w-3.5" />
                <span className="hidden md:inline">Admin Console</span>
              </Link>
            )}

            {isAdmin && mode === 'admin' && (
              <Link
                href="/dashboard"
                className="hidden sm:inline-flex items-center gap-1.5 px-2.5 py-2 rounded-xl bg-indigo-500/10 text-indigo-700 dark:text-indigo-400 border border-indigo-500/30 text-xs font-mono font-bold hover:bg-indigo-500/20 min-h-[44px]"
              >
                <LayoutDashboard className="h-3.5 w-3.5" />
                <span className="hidden md:inline">Dashboard</span>
              </Link>
            )}

            {mounted && (
              <button
                type="button"
                onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
                className="inline-flex items-center justify-center rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 p-2 text-slate-600 dark:text-slate-300 hover:text-indigo-600 dark:hover:text-indigo-400 min-h-[44px] min-w-[44px]"
                aria-label="Toggle Dark/Light Mode"
              >
                {theme === 'dark' ? <Sun className="h-4 w-4 text-amber-400" /> : <Moon className="h-4 w-4" />}
              </button>
            )}

            <div className="hidden sm:block">
              <ConnectButton />
            </div>

            <button
              type="button"
              onClick={logout}
              className="inline-flex items-center gap-1.5 rounded-xl border border-rose-200 dark:border-rose-500/30 bg-rose-50 dark:bg-rose-500/10 px-2.5 sm:px-3 py-2 text-xs font-mono font-bold text-rose-600 dark:text-rose-400 hover:bg-rose-100 dark:hover:bg-rose-500/20 min-h-[44px]"
              title="Logout"
            >
              <LogOut className="h-4 w-4" />
              <span className="hidden sm:inline">Logout</span>
            </button>
          </div>
        </header>

        {/* Main Workspace Page Container */}
        <main className="flex-1 min-w-0 w-full max-w-7xl mx-auto px-3 sm:px-6 lg:px-8 py-5 sm:py-7">
          {children}
        </main>
      </div>

      {/* Persistent Mobile Quick Bottom Nav (<768px) */}
      <nav
        aria-label={mode === 'admin' ? 'Mobile Admin Navigation' : 'Mobile Dashboard Navigation'}
        className="md:hidden fixed bottom-0 left-0 right-0 z-40 bg-white/95 dark:bg-slate-900/95 border-t border-slate-200 dark:border-slate-800 backdrop-blur-md px-2 py-1.5 shadow-2xl"
      >
        <div className="grid grid-cols-5 items-center max-w-md mx-auto">
          {navItems.slice(0, 4).map((item) => {
            const Icon = item.icon;
            const isActive = pathname === item.href;
            return (
              <Link
                key={item.name}
                href={item.href}
                className={`flex flex-col items-center justify-center py-1 rounded-xl min-h-[44px] min-w-[44px] ${
                  isActive
                    ? 'text-indigo-600 dark:text-indigo-400 font-bold'
                    : 'text-slate-500 dark:text-slate-400'
                }`}
              >
                <Icon className="h-5 w-5" />
                <span className="text-[10px] font-mono mt-0.5 truncate max-w-full">{item.shortName}</span>
              </Link>
            );
          })}
          <button
            type="button"
            onClick={() => setDrawerOpen(true)}
            className="flex flex-col items-center justify-center py-1 rounded-xl min-h-[44px] min-w-[44px] text-slate-500 dark:text-slate-400"
            aria-label="Open navigation menu"
          >
            <Menu className="h-5 w-5" />
            <span className="text-[10px] font-mono mt-0.5">Menu</span>
          </button>
        </div>
      </nav>
    </div>
  );
}
