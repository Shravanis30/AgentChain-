import { getDefaultConfig } from '@rainbow-me/rainbowkit';
import { injectedWallet } from '@rainbow-me/rainbowkit/wallets';
import { polygonAmoy, polygon, mainnet, sepolia, foundry } from 'wagmi/chains';
import { http, fallback } from 'wagmi';
import { parseGwei, type EIP1193Provider } from 'viem';

/**
 * Polygon Amoy (80002) rejects EIP-1559 priority fees below 25 Gwei.
 * Enforce a 30 Gwei floor whenever writing transactions on Polygon Amoy.
 */
export function amoyGasOverrides(chainId?: number): { maxPriorityFeePerGas?: bigint; maxFeePerGas?: bigint } {
  if (chainId === 80002) {
    return {
      maxPriorityFeePerGas: parseGwei('30'),
      maxFeePerGas: parseGwei('60'),
    };
  }
  return {};
}

const projectId = process.env.NEXT_PUBLIC_WALLETCONNECT_PROJECT_ID;
const localRpcUrl = process.env.NEXT_PUBLIC_LOCAL_RPC_URL;
const localChain = localRpcUrl ? {
  ...foundry,
  name: 'AgentChain Local',
  rpcUrls: { default: { http: [localRpcUrl] } },
} : null;
export const settlementChain = localChain ?? polygonAmoy;

export async function addLocalSettlementNetwork(connector?: { getProvider: () => Promise<unknown> }) {
  if (!localChain || !connector) return;
  const provider = await connector.getProvider() as EIP1193Provider | undefined;
  if (!provider) throw new Error('Reconnect your wallet before choosing the local network.');
  await provider.request({
    method: 'wallet_addEthereumChain',
    params: [{
      chainId: `0x${localChain.id.toString(16)}`,
      chainName: localChain.name,
      nativeCurrency: localChain.nativeCurrency,
      rpcUrls: [...localChain.rpcUrls.default.http],
    }],
  });
}

export const wagmiConfig = getDefaultConfig({
  appName: 'AgentChain Protocol',
  // The injected-only connector never sends this value to WalletConnect.
  projectId: projectId || 'injected-only',
  ...(projectId ? {} : { wallets: [{ groupName: 'Browser wallet', wallets: [injectedWallet] }] }),
  chains: localChain ? [localChain] : [polygonAmoy, polygon, mainnet, sepolia],
  transports: {
    [foundry.id]: http(localRpcUrl),
    [polygonAmoy.id]: fallback([
      http('https://polygon-amoy-bor-rpc.publicnode.com'),
      http('https://polygon-amoy.gateway.tenderly.co'),
    ]),
    [polygon.id]: http('https://polygon-bor-rpc.publicnode.com'),
    [mainnet.id]: http('https://ethereum-rpc.publicnode.com'),
    [sepolia.id]: http('https://ethereum-sepolia-rpc.publicnode.com'),
  },
  ssr: true,
});
