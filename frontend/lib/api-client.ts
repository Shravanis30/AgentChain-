export const API_BASE_URL = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000';
export const WS_BASE_URL = API_BASE_URL.replace(/^http/, 'ws');

export interface EscrowHistoryEntry {
  id: string;
  task_id: string;
  title: string;
  role: 'buyer' | 'developer';
  status: string;
  chain_id: number;
  amount_usdc: number;
  escrow_identifier?: string | null;
  proof_of_task_hash?: string | null;
  deposit_tx_hash?: string | null;
  settlement_tx_hash?: string | null;
  refund_tx_hash?: string | null;
  created_at: string;
}

export interface AgentSubscriptionStatus {
  agent_id: string;
  has_active_subscription: boolean;
  source?: string | null;
  hired_at?: string | null;
  expires_at?: string | null;
  remaining_seconds: number;
  locked_escrows: Array<{
    id: string;
    task_id: string;
    title: string;
    status: string;
    amount_usdc: number;
    deposit_tx_hash?: string | null;
    created_at?: string | null;
  }>;
}

export interface FinancialSummary {
  user_id: string;
  available_balance_usdc: number;
  spending_balance_usdc?: number;
  currency: string;
  recent_entries: Array<{
    id: string;
    type: string;
    amount: number;
    balance_after: number;
    description: string;
    created_at: string;
  }>;
  withdrawals: Array<{
    id: string;
    destination_wallet: string;
    amount_usdc: number;
    status: string;
    tx_hash?: string | null;
    created_at?: string;
  }>;
}

export interface TaskEscrow {
  identifier: `0x${string}`;
  contract_address: `0x${string}`;
  developer_wallet: `0x${string}`;
  client_wallet: `0x${string}`;
  chain_id: number;
  status: string;
  amount_usdc: number;
  deposit_tx_hash?: string | null;
  settlement_tx_hash?: string | null;
  refund_tx_hash?: string | null;
}

export interface UserProfile {
  id: string;
  email: string | null;
  full_name: string | null;
  avatar_url: string | null;
  roles: string[];
  permissions: string[];
  wallets: Array<{
    id: string;
    address: string;
    chain_id: number;
    is_primary: boolean;
    is_verified?: boolean;
  }>;
  created_at: string;
}

export interface AuthResponse {
  access_token: string;
  token_type: string;
  user_id: string;
  email?: string;
  roles: string[];
  permissions: string[];
}

export interface AgentItem {
  id: string;
  name: string;
  slug: string;
  description: string;
  category: string;
  status: 'DRAFT' | 'VALIDATED' | 'VALIDATION_FAILED' | 'PENDING_REVIEW' | 'APPROVED' | 'PUBLISHED' | 'PAUSED' | 'RUNNING' | 'IDLE' | 'ARCHIVED' | string;
  price_per_call_usdc: number;
  pricing_model: string;
  rating?: number;
  completed_tasks?: number;
  current_version?: string;
  current_version_id?: string;
  model_provider?: string;
  model_name?: string;
  source_repo?: string | null;
  system_instructions?: string;
  owner_id?: string;
  owner_name?: string;
  owner_address?: string;
  created_at?: string;
}

export const getToken = (): string | null => {
  if (typeof window === 'undefined') return null;
  return localStorage.getItem('agentchain_token');
};

export const setToken = (token: string): void => {
  if (typeof window !== 'undefined') {
    localStorage.setItem('agentchain_token', token);
  }
};

export const removeToken = (): void => {
  if (typeof window !== 'undefined') {
    localStorage.removeItem('agentchain_token');
  }
};

export async function apiFetch<T>(
  endpoint: string,
  options: RequestInit = {}
): Promise<T> {
  const token = getToken();
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...(options.headers as Record<string, string>),
  };

  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }

  if (!endpoint.startsWith('/') || endpoint.startsWith('//')) throw new Error('Invalid API endpoint.');
  const url = `${API_BASE_URL}${endpoint}`;

  const response = await fetch(url, {
    ...options,
    headers,
  });

  const data = await response.json().catch(() => ({}));

  if (!response.ok) {
    if (response.status === 401 && token) {
      removeToken();
    }
    const details = Array.isArray(data.detail)
      ? data.detail.map((item: { msg?: string }) => item.msg).filter(Boolean).join(' · ')
      : data.detail;
    const errorMsg = details || data.message || `API request failed with status ${response.status}`;
    throw new Error(errorMsg);
  }

  return data as T;
}

// Auth & Agent API Calls
export const api = {
  getSIWENonce: async (walletAddress?: string): Promise<{ nonce: string; expires_in_seconds: number }> => {
    const query = walletAddress ? `?wallet_address=${encodeURIComponent(walletAddress)}` : '';
    return apiFetch<{ nonce: string; expires_in_seconds: number }>(`/api/v1/auth/nonce${query}`);
  },

  verifySIWE: async (payload: { wallet_address: string; message: string; signature: string }): Promise<AuthResponse> => {
    return apiFetch<AuthResponse>('/api/v1/auth/siwe', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  register: async (payload: { email: string; password: string; full_name: string; role?: string }): Promise<AuthResponse> => {
    return apiFetch<AuthResponse>('/api/v1/auth/register', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  login: async (payload: { email: string; password: string }): Promise<AuthResponse> => {
    return apiFetch<AuthResponse>('/api/v1/auth/login', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  getMe: async (): Promise<UserProfile> => {
    return apiFetch<UserProfile>('/api/v1/auth/me');
  },

  updateProfile: async (payload: { full_name: string }): Promise<UserProfile> => {
    return apiFetch<UserProfile>('/api/v1/auth/me', {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
  },

  linkWallet: async (payload: {
    wallet_address: string;
    message: string;
    signature: string;
    chain_id: number;
  }): Promise<{ status: string; message: string; wallet: { id: string; address: string; chain_id: number; is_primary: boolean } }> => {
    return apiFetch('/api/v1/auth/wallets/link', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  logout: async (): Promise<{ status: string; message: string }> => {
    try {
      return await apiFetch<{ status: string; message: string }>('/api/v1/auth/logout', {
        method: 'POST',
      });
    } finally {
      removeToken();
    }
  },

  // Agent Operations
  getMyAgents: async (): Promise<AgentItem[]> => {
    try {
      return await apiFetch<AgentItem[]>('/api/v1/agents/me');
    } catch {
      return [];
    }
  },

  getAgents: async (): Promise<AgentItem[]> => {
    try {
      const res = await apiFetch<any>('/api/v1/agents');
      if (Array.isArray(res)) return res;
      if (res && Array.isArray(res.items)) return res.items;
      if (res && Array.isArray(res.agents)) return res.agents;
      return [];
    } catch {
      try {
        const mres = await apiFetch<any>('/api/v1/marketplace/agents');
        return mres.agents || [];
      } catch {
        return [];
      }
    }
  },

  createAgent: async (payload: {
    name: string;
    slug: string;
    description: string;
    category: string;
    price_per_call_usdc: number;
    pricing_model: string;
    initial_version: {
      version: string;
      system_instructions: string;
      model_provider: string;
      model_name: string;
      temperature: number;
      max_tokens: number;
    };
    tool_permissions?: any[];
  }): Promise<{
    status: string;
    agent_id: string;
    id?: string;
    name: string;
    slug: string;
    current_status: string;
    version: string;
  }> => {
    return apiFetch<any>('/api/v1/agents', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  getPendingAgents: async (): Promise<any[]> => {
    return apiFetch<any[]>('/api/v1/admin/agents/pending');
  },

  approveAgent: async (agentId: string): Promise<{ status: string; agent_id: string; new_status: string }> => {
    return apiFetch<{ status: string; agent_id: string; new_status: string }>(`/api/v1/admin/agents/${agentId}/approve`, {
      method: 'POST',
    });
  },

  rejectAgent: async (agentId: string, reason?: string): Promise<{ status: string; agent_id: string; new_status: string }> => {
    return apiFetch<{ status: string; agent_id: string; new_status: string }>(`/api/v1/admin/agents/${agentId}/reject`, {
      method: 'POST',
      body: JSON.stringify({ reason: reason || 'Admin rejection during moderation' }),
    });
  },

  // Workspace Operations
  createWorkspace: async (payload: {
    agent_id: string;
    resource_tier: string;
    pricing_mode: string;
    rate_usdc: number;
    flat_duration_days?: number;
  }) => {
    return apiFetch<any>('/api/v1/workspaces', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  deployFromGitHub: async (payload: {
    repo_full_name: string;
    branch?: string;
    installation_id?: string;
    project_name?: string;
    resource_tier?: string;
    pricing_mode?: string;
    rate_usdc?: number;
    flat_duration_days?: number;
    env_vars?: Record<string, string>;
  }) => {
    return apiFetch<any>('/api/v1/workspaces/deploy-github', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  rebuildAgent: async (agentId: string) => {
    return apiFetch<any>(`/api/v1/agents/${agentId}/rebuild`, {
      method: 'POST',
    });
  },

  getMyWorkspaces: async () => {
    try {
      return await apiFetch<any[]>('/api/v1/workspaces/me');
    } catch {
      return [];
    }
  },

  getWorkspace: async (workspaceId: string) => {
    return apiFetch<any>(`/api/v1/workspaces/${workspaceId}`);
  },

  getWorkspaceLogs: async (workspaceId: string, tail: number = 100) => {
    return apiFetch<{ workspace_id: string; container_id: string; logs: string }>(
      `/api/v1/workspaces/${workspaceId}/logs?tail=${tail}`
    );
  },

  stopWorkspace: async (workspaceId: string) => {
    return apiFetch<any>(`/api/v1/workspaces/${workspaceId}/stop`, { method: 'POST' });
  },

  getMyWorkspaceLeases: async (): Promise<WorkspaceLeaseItem[]> => {
    try {
      return await apiFetch<WorkspaceLeaseItem[]>('/api/v1/workspaces/leases/my');
    } catch {
      return [];
    }
  },

  claimTestnetFaucet: async (walletAddress: string) => {
    return apiFetch<{ success: boolean; amount_pol: number; recipient: string; tx_hash: string; explorer_url: string }>(
      '/api/v1/financial/faucet',
      {
        method: 'POST',
        body: JSON.stringify({ wallet_address: walletAddress }),
      }
    );
  },

  // GitHub Integration & Build Engine
  getGitHubInstallUrl: async (redirectPath: string = '/dashboard/settings/connected-accounts') => {
    return apiFetch<{ install_url: string; state: string }>(`/api/v1/github/install?redirect_path=${encodeURIComponent(redirectPath)}`, { credentials: 'include' });
  },

  getGitHubRepos: async () => apiFetch<{
    connected: boolean;
    installations: any[];
    repos: Array<{ full_name: string; default_branch: string; installation_id: string; id: string; name: string; owner: string; is_private: boolean; language?: string; updated_at: string }>;
  }>('/api/v1/github/repos'),

  getGitHubContents: (repository: string, ref: string, path: string) => {
    const params = new URLSearchParams({ repository, ref, path });
    return apiFetch<{ entries?: Array<{name: string; path: string; type: 'file' | 'dir'}>;
      path?: string; text?: string | null }>(`/api/v1/github/contents?${params}`);
  },

  getGitHubInstallations: async () => {
    try {
      return await apiFetch<any[]>('/api/v1/github/installations');
    } catch {
      return [];
    }
  },

  syncGitHubInstallations: async () => {
    return apiFetch<any[]>('/api/v1/github/installations/sync', {
      method: 'POST',
    });
  },

  linkGitHubInstallation: async (installationId: string) => {
    return apiFetch<any>('/api/v1/github/installations/link', {
      method: 'POST',
      body: JSON.stringify({ installation_id: installationId }),
    });
  },

  disconnectGitHubInstallation: async (installationDbId: string) => {
    return apiFetch<any>(`/api/v1/github/installations/${installationDbId}`, {
      method: 'DELETE',
    });
  },

  createAgentVersionWithRepo: async (agentId: string, payload: {
    version: string;
    system_instructions: string;
    source_type?: string;
    source_repo?: string;
    source_ref?: string;
    installation_id?: string;
    changelog?: string;
  }) => {
    return apiFetch<any>(`/api/v1/agents/${agentId}/versions`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  getBuildStatus: async (agentId: string, versionId: string) => {
    return apiFetch<any>(`/api/v1/agents/${agentId}/versions/${versionId}/build`);
  },

  getAgentDetail: async (agentId: string) => {
    return apiFetch<any>(`/api/v1/agents/${agentId}`);
  },

  validateAgent: async (agentId: string) => {
    return apiFetch<{
      status: string;
      validation_id: string;
      passed: boolean;
      validation_passed: boolean;
      new_status: string;
      new_agent_status: string;
      risk_score: number;
      findings: any[];
    }>(`/api/v1/agents/${agentId}/validate`, {
      method: 'POST',
    });
  },

  publishAgent: async (agentId: string, payload?: { tx_hash?: string; block_number?: number }) => {
    return apiFetch<{
      status: string;
      agent_id: string;
      new_status: string;
      tx_hash?: string;
      block_number?: number;
    }>(`/api/v1/agents/${agentId}/publish`, {
      method: 'POST',
      body: payload ? JSON.stringify(payload) : undefined,
    });
  },

  submitAgentForReview: async (agentId: string) => {
    return apiFetch<{ status: string; agent_id: string; new_status: string }>(`/api/v1/agents/${agentId}/submit`, {
      method: 'POST',
    });
  },

  updateAgent: async (
    agentId: string,
    payload: {
      name?: string;
      description?: string;
      category?: string;
      price_per_call_usdc?: number;
      pricing_model?: string;
    }
  ) => {
    return apiFetch<{ status: string; agent_id: string; name: string; price_per_call_usdc: number }>(
      `/api/v1/agents/${agentId}`,
      {
        method: 'PATCH',
        body: JSON.stringify(payload),
      }
    );
  },

  updateAgentPermissions: async (agentId: string, toolPermissions: any[]) => {
    return apiFetch<any>(`/api/v1/agents/${agentId}/permissions`, {
      method: 'PATCH',
      body: JSON.stringify({ tool_permissions: toolPermissions }),
    });
  },

  // Task & Multi-Agent Execution Operations
  submitTask: async (payload: {
    idempotency_key?: string;
    escrow_client_wallet?: string;
    title: string;
    user_prompt: string;
    budget_usdc: number;
    agent_version_id?: string;
    agent_version_ids?: string[];
    charge_wallet?: boolean;
    project_id?: string;
    workflow_mode?: 'sequential' | 'single' | 'parallel' | 'fork_join';
  }) => {
    return apiFetch<{
      status: string;
      task_id: string;
      escrow?: TaskEscrow | null;
      current_status: string;
      workflow_id?: string;
      total_nodes?: number;
      budget_usdc?: number;
      final_output?: string;
      proof_of_task_hash?: string;
    }>('/api/v1/tasks/submit', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  confirmTaskEscrow: async (taskId: string, txHash: string) =>
    apiFetch<{ status: string; funded: boolean; escrow: TaskEscrow }>(
      `/api/v1/tasks/${encodeURIComponent(taskId)}/confirm-escrow`,
      { method: 'POST', body: JSON.stringify({ tx_hash: txHash }) }
    ),

  topupWallet: async (amount_usdc: number = 25.0) =>
    apiFetch<{ status: string; spending_balance_usdc: number; credited_usdc: number }>(
      '/api/v1/financial/topup',
      { method: 'POST', body: JSON.stringify({ amount_usdc }) }
    ),

  listEscrowHistory: async () => apiFetch<EscrowHistoryEntry[]>('/api/v1/financial/escrows'),

  getFinancialSummary: async () => apiFetch<FinancialSummary>('/api/v1/financial/summary'),

  getAgentSubscription: async (agentId: string) =>
    apiFetch<AgentSubscriptionStatus>(`/api/v1/agents/${encodeURIComponent(agentId)}/subscription`),

  releaseEscrow: async (escrowId: string) =>
    apiFetch<{ status: string; escrow_id: string; new_status: string; tx_hash?: string | null; proof_hash?: string | null }>(
      `/api/v1/financial/escrows/${encodeURIComponent(escrowId)}/release`,
      { method: 'POST' }
    ),

  requestWithdrawal: async (destination_wallet: string, amount_usdc: number) =>
    apiFetch<{ withdrawal_id?: string; status: string }>('/api/v1/financial/withdraw', {
      method: 'POST',
      body: JSON.stringify({ destination_wallet, amount_usdc }),
    }),

  raiseEscrowDispute: async (escrowId: string, reason: string, tx_hash?: string) =>
    apiFetch<{ status: string; escrow_id: string; new_status: string }>(
      `/api/v1/financial/escrows/${encodeURIComponent(escrowId)}/dispute`,
      {
        method: 'POST',
        body: JSON.stringify({ reason, tx_hash: tx_hash || null }),
      }
    ),

  listTasks: async (agentId?: string) => apiFetch<Array<{
    id: string;
    title: string;
    user_prompt?: string;
    status: string;
    steps_count: number;
    budget_usdc?: number;
    agent_version_id?: string | null;
    proof_of_task_hash?: string | null;
    final_output?: string | null;
    error_message?: string | null;
    created_at?: string;
    completed_at?: string | null;
  }>>(agentId ? `/api/v1/tasks/my?agent_id=${encodeURIComponent(agentId)}` : '/api/v1/tasks/my'),

  cancelTask: async (taskId: string) => apiFetch<{ new_status: string }>(
    `/api/v1/tasks/${encodeURIComponent(taskId)}/cancel`, { method: 'POST' }
  ),

  getTask: async (taskId: string) => {
    return apiFetch<{
      id: string;
      title: string;
      user_prompt: string;
      status: string;
      budget_usdc: number;
      escrow?: TaskEscrow | null;
      proof_of_task_hash?: string;
      final_output?: string;
      error_message?: string;
      steps: Array<{
        id: string;
        step_order: number;
        depends_on?: number[];
        domain: string;
        title: string;
        status: string;
        agent_id?: string | null;
        agent_name?: string | null;
        owner_name?: string | null;
        cost_usdc?: number;
        output_result?: string;
        tokens_used?: number;
      }>;
      created_at: string;
      completed_at?: string;
    }>(`/api/v1/tasks/${taskId}`);
  },

  getAdminUsers: async (): Promise<AdminUser[]> => {
    return apiFetch<AdminUser[]>('/api/v1/admin/users');
  },

  deleteAdminUser: async (userId: string): Promise<{ status: string; deleted_user_id: string }> => {
    return apiFetch<{ status: string; deleted_user_id: string }>(
      `/api/v1/admin/users/${encodeURIComponent(userId)}`,
      { method: 'DELETE' }
    );
  },

  getAdminAgents: async (): Promise<AdminAgent[]> => {
    return apiFetch<AdminAgent[]>('/api/v1/admin/agents');
  },

  deleteAdminAgent: async (agentId: string): Promise<{ status: string; deleted_agent_id: string }> => {
    return apiFetch<{ status: string; deleted_agent_id: string }>(
      `/api/v1/admin/agents/${encodeURIComponent(agentId)}`,
      { method: 'DELETE' }
    );
  },

  updateAdminUserStatus: async (userId: string, isActive: boolean): Promise<{ status: string; user_id: string; is_active: boolean }> => {
    return apiFetch<{ status: string; user_id: string; is_active: boolean }>(`/api/v1/admin/users/${userId}/status`, {
      method: 'POST',
      body: JSON.stringify({ is_active: isActive }),
    });
  },

  updateAdminUserName: async (userId: string, fullName: string): Promise<{ status: string; user_id: string; full_name: string }> => {
    return apiFetch<{ status: string; user_id: string; full_name: string }>(
      `/api/v1/admin/users/${encodeURIComponent(userId)}`,
      {
        method: 'PATCH',
        body: JSON.stringify({ full_name: fullName }),
      }
    );
  },

  getAdminStats: async (): Promise<AdminStats> => {
    return apiFetch<AdminStats>('/api/v1/admin/stats');
  },

  getAdminWorkspaces: async (): Promise<AdminWorkspace[]> => {
    return apiFetch<AdminWorkspace[]>('/api/v1/admin/workspaces');
  },

  getAdminRevenueLedger: async (): Promise<AdminLedgerRow[]> => {
    return apiFetch<AdminLedgerRow[]>('/api/v1/admin/revenue');
  },

  getAdminDisputes: async (): Promise<AdminDispute[]> => {
    return apiFetch<AdminDispute[]>('/api/v1/admin/disputes');
  },

  resolveAdminDispute: async (escrowId: string, action: 'REFUND_BUYER' | 'RELEASE_TO_OWNER') => {
    return apiFetch<{ status: string; escrow_id: string; new_status: string }>(
      `/api/v1/admin/disputes/${encodeURIComponent(escrowId)}/resolve`,
      { method: 'POST', body: JSON.stringify({ action }) }
    );
  },

  flagAdminWorkspace: async (workspaceId: string) => {
    return apiFetch<{ status: string; workspace_id: string; new_status: string }>(
      `/api/v1/admin/workspaces/${encodeURIComponent(workspaceId)}/flag`,
      { method: 'POST' }
    );
  },
};

export interface AdminAgent {
  id: string;
  name: string;
  slug: string;
  category: string;
  status: string;
  owner_id: string;
  owner_name?: string;
  owner_wallet?: string | null;
  price_per_call_usdc: number;
  pricing_model: string;
  latest_version?: string;
  created_at?: string | null;
}

export interface AdminUser {
  id: string;
  email: string;
  raw_email?: string | null;
  full_name: string;
  is_active: boolean;
  roles: string[];
  primary_role: string;
  primary_wallet: string | null;
  wallets: string[];
  wallets_count: number;
  created_at: string;
}

export interface AdminStats {
  total_agents: number;
  published_agents: number;
  pending_agents: number;
  total_workspaces: number;
  running_workspaces: number;
  stopped_workspaces: number;
  task_escrow_gmv_usdc: number;
  workspace_rental_gmv_usdc: number;
  treasury_fees_usdc: number;
  dev_distributions_usdc: number;
  staker_distributions_usdc: number;
  dao_distributions_usdc: number;
}

export interface AdminWorkspace {
  id: string;
  agentName: string;
  tenantEmail: string;
  cpuPercent: number;
  ramMB: number;
  uptimeHours: number;
  status: 'RUNNING' | 'FLAGGED' | 'STOPPED';
  dockerContainerId?: string;
  createdAt: string;
}

export interface AdminLedgerRow {
  id: string;
  workspaceId: string;
  renterEmail: string;
  ownerAddress: string;
  grossRentalUSDC: number;
  treasuryFee2USDC: number; // 10% platform fee
  daoFee5USDC?: number; // 5% DAO pool
  netPayoutUSDC: number; // 85% developer payout
  status?: string;
  date: string;
  txHash: string;
}

export interface AdminDispute {
  id: string;
  workspaceId: string;
  renterEmail: string;
  issue: string;
  amountUSDC: number;
  status: 'OPEN' | 'RESOLVED';
  date: string;
}

export interface WorkspaceLeaseItem {
  id: string;
  workspace_id: string;
  workspace_name?: string;
  agent_name?: string;
  renter_id: string;
  renter_email?: string;
  owner_id?: string;
  owner_name?: string;
  duration_hours: number;
  gross_amount_usdc: number;
  developer_payout_85percent: number;
  platform_fee_10percent: number;
  dao_fee_5percent: number;
  platform_fee_2percent?: number;
  net_owner_payout?: number;
  tx_hash?: string;
  status: string;
  created_at: string;
  settled_at?: string;
}

