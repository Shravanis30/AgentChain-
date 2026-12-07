import { apiFetch } from '@/lib/api-client';

export interface MarketplaceAgent {
  id: string;
  name: string;
  slug: string;
  description: string;
  category: string;
  price_per_call_usdc: number;
  pricing_model: string;
  status: 'PUBLISHED' | 'RUNNING' | 'IDLE' | 'DRAFT';
  rating: number;
  total_reviews: number;
  current_version: string;
  model_provider: string;
  model_name: string;
  owner_id?: string;
  owner_name?: string;
  owner_address?: string;
  published_at: string;
}

export interface MarketplaceReview {
  id: string;
  rating: number;
  review_text: string | null;
  reviewer_id: string;
  reviewer_name?: string | null;
  reviewer_address?: string | null;
  created_at: string;
}

export interface MarketplaceAgentDetail extends MarketplaceAgent {
  current_version_id?: string | null;
  reviews: MarketplaceReview[];
  tool_permissions: Array<{
    tool_name: string;
    network: boolean;
    shell: boolean;
  }>;
  system_instructions?: string;
  owner_id?: string;
  owner_name?: string;
  owner_address?: string;
}

export interface MarketplaceFilterParams {
  category?: string;
  search?: string;
  min_price?: number;
  max_price?: number;
  sort_by?: 'newest' | 'price_asc' | 'price_desc' | 'rating';
  limit?: number;
  offset?: number;
}

export interface MarketplaceAgentsResponse {
  agents: MarketplaceAgent[];
  count: number;
  total: number;
  offset: number;
  limit: number;
}

export async function fetchMarketplaceAgents(
  params: MarketplaceFilterParams = {}
): Promise<MarketplaceAgentsResponse> {
  const queryParts: string[] = [];

  if (params.category && params.category !== 'All') {
    queryParts.push(`category=${encodeURIComponent(params.category.toLowerCase())}`);
  }
  if (params.search) {
    queryParts.push(`search=${encodeURIComponent(params.search)}`);
  }
  if (params.min_price !== undefined) {
    queryParts.push(`min_price=${params.min_price}`);
  }
  if (params.max_price !== undefined) {
    queryParts.push(`max_price=${params.max_price}`);
  }
  if (params.sort_by) {
    queryParts.push(`sort_by=${params.sort_by}`);
  }
  if (params.limit !== undefined) {
    queryParts.push(`limit=${params.limit}`);
  }
  if (params.offset !== undefined) {
    queryParts.push(`offset=${params.offset}`);
  }

  const queryString = queryParts.length > 0 ? `?${queryParts.join('&')}` : '';

  return apiFetch<MarketplaceAgentsResponse>(`/api/v1/marketplace/agents${queryString}`);
}

export async function fetchAgentProfile(agentId: string): Promise<MarketplaceAgentDetail> {
  return apiFetch<MarketplaceAgentDetail>(`/api/v1/marketplace/agents/${encodeURIComponent(agentId)}`);
}

export async function submitAgentReview(
  agentId: string,
  payload: { rating: number; review_text?: string; task_id: string }
): Promise<{ status: string; review_id: string }> {
  return apiFetch<{ status: string; review_id: string }>(`/api/v1/marketplace/agents/${agentId}/review`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}
