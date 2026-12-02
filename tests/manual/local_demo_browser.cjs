/* A test-only wallet signs real transactions on loopback Anvil. */
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { createRequire } = require('node:module');
const { resolve } = require('node:path');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');

const frontendRequire = createRequire(resolve('frontend/package.json'));
const { createPublicClient, createWalletClient, http, parseEther } = frontendRequire('viem');
const { privateKeyToAccount, generatePrivateKey } = frontendRequire('viem/accounts');
const { foundry } = frontendRequire('viem/chains');
const rpc = 'http://127.0.0.1:18546';
const portal = 'http://localhost:3001';
const api = 'http://localhost:8001/api/v1';
const deployment = JSON.parse(readFileSync('.env.demo-runtime/deployment.json', 'utf8'));
const tokenAbi = JSON.parse(readFileSync('contracts/artifacts/src/MockUSDC.sol/MockUSDC.json', 'utf8')).abi;

async function main() {
  const buyer = privateKeyToAccount(generatePrivateKey());
  const chain = createPublicClient({ chain: foundry, transport: http(rpc) });
  assert.equal(await chain.getChainId(), 31337);
  const fundingWallet = createWalletClient({ chain: foundry, transport: http(rpc) });
  const [funder] = await fundingWallet.getAddresses();
  const buyerWallet = createWalletClient({ account: buyer, chain: foundry, transport: http(rpc) });
  async function confirm(hash) {
    assert.equal((await chain.waitForTransactionReceipt({ hash })).status, 'success');
  }
  await confirm(await fundingWallet.sendTransaction({ account: funder, to: buyer.address, value: parseEther('1') }));
  await confirm(await fundingWallet.writeContract({
    account: funder, address: deployment.token, abi: tokenAbi, functionName: 'transfer', args: [buyer.address, 5_000_000n],
  }));
  const browser = await chromium.launch({ channel: 'chrome' });
  try {
    const page = await browser.newPage();
    const verifyAddingNetwork = process.env.DEMO_TEST_ADD_NETWORK === '1';
    let selectedChain = verifyAddingNetwork ? '0xaa36a7' : '0x7a69';
    let networkAdded = !verifyAddingNetwork;
    await page.exposeFunction('agentchainTestWallet', async ({ method, params = [] }) => {
      switch (method) {
        case 'eth_chainId': return selectedChain;
        case 'net_version': return String(Number(selectedChain));
        case 'eth_accounts':
        case 'eth_requestAccounts': return [buyer.address];
        case 'personal_sign': return buyer.signMessage({ message: { raw: params[0] } });
        case 'wallet_addEthereumChain':
          assert.equal(params[0].chainId, '0x7a69');
          assert.deepEqual(params[0].rpcUrls, [rpc]);
          networkAdded = true;
          return null;
        case 'wallet_switchEthereumChain':
          assert.ok(networkAdded, 'The local network must be registered before switching');
          selectedChain = params[0].chainId;
          return null;
        case 'eth_sendTransaction': {
          const { to, data, value } = params[0];
          return buyerWallet.sendTransaction({ to, data, value: value ? BigInt(value) : undefined });
        }
        default: return chain.request({ method, params });
      }
    });
    await page.addInitScript(() => {
      const events = new Map();
      window.ethereum = {
        isMetaMask: true,
        request: async args => {
          const result = await window.agentchainTestWallet(args);
          if (args.method === 'wallet_switchEthereumChain') {
            for (const handler of events.get('chainChanged') ?? []) handler(args.params[0].chainId);
          }
          return result;
        },
        on: (event, cb) => {
          if (!events.has(event)) events.set(event, new Set());
          events.get(event).add(cb);
        },
        removeListener: (event, cb) => events.get(event)?.delete(cb),
      };
    });
    await page.goto(portal + '/login');
    const signButton = page.getByRole('button', { name: 'Sign SIWE Nonce', exact: true }).last();
    const connectButton = page.getByRole('button', { name: 'Connect Wallet', exact: true }).last();
    const switchButton = page.getByRole('button', { name: 'Switch to AgentChain Local', exact: true }).last();
    await signButton.or(connectButton).or(switchButton).last().waitFor();
    if (!(await signButton.isVisible()) && !(await switchButton.isVisible())) {
      await connectButton.press('Enter');
      const connector = page.getByRole('button', { name: /Browser Wallet|MetaMask|Injected/i }).last();
      await signButton.or(connector).or(switchButton).last().waitFor();
      if (!(await signButton.isVisible()) && !(await switchButton.isVisible())) await connector.click();
    }
    if (verifyAddingNetwork) {
      await switchButton.click();
      await signButton.waitFor();
      assert.equal(selectedChain, '0x7a69');
      console.log('PASS wallet adds chain 31337 and switches before verification');
    }
    const login = page.waitForResponse(res => res.url() === api + '/auth/siwe' && res.request().method() === 'POST');
    await signButton.click();
    assert.equal((await login).status(), 200);
    await page.waitForURL('**/dashboard');
    console.log('PASS browser wallet connection and signed SIWE');

    const agents = await page.request.get(api + '/marketplace/agents?category=research').then(response => response.json());
    const agent = agents.agents.find(item => item.slug === 'local-research-brief');
    const nonce = await page.request.get(api + '/auth/nonce').then(response => response.json());
    const priorMessage = [
      'localhost:3001 wants you to sign in with your Ethereum account:', buyer.address, '',
      'Verify checkout after switching networks.', '', 'URI: http://localhost:3001', 'Version: 1',
      'Chain ID: 11155111', 'Nonce: ' + nonce.nonce, 'Issued At: ' + new Date().toISOString(),
    ].join('\n');
    const priorLogin = await page.request.post(api + '/auth/siwe', { data: {
      wallet_address: buyer.address,
      message: priorMessage,
      signature: await buyer.signMessage({ message: priorMessage }),
    } });
    assert.equal(priorLogin.status(), 200, await priorLogin.text());
    await page.goto(portal + '/agents/' + agent.id);
    await page.getByText('Local demo · AI on this Mac · Test tokens', { exact: true }).waitFor();
    await page.getByRole('button', { name: 'Rent Workspace Container', exact: true }).click();
    const rental = page.getByRole('dialog', { name: 'Workspace rental unavailable' });
    await rental.waitFor();
    assert.equal(await rental.getByRole('button', { name: /Approve/ }).count(), 0);
    await rental.getByRole('button', { name: 'Open Hire & Run' }).click();
    const verification = page.waitForResponse(res => res.url() === api + '/auth/siwe'
      && res.request().method() === 'POST');
    await page.getByRole('button', { name: 'Verify wallet on AgentChain Local' }).click();
    assert.equal((await verification).status(), 200);
    console.log('PASS rental dialog requests no payment and Hire & Run verifies a previously Sepolia-linked wallet');
    await page.getByPlaceholder(/Describe what you want Local Research Brief/).fill(
      'Draft a short brief. The platform uses test USDC, confirms deposits, and generates answers locally.'
    );
    const preparation = page.waitForResponse(res => res.url() === api + '/tasks/submit'
      && res.request().method() === 'POST');
    await page.getByRole('button', { name: /^Approve ₹/ }).click();
    const prepared = await preparation;
    assert.equal(prepared.status(), 200, await prepared.text());
    const { task_id: taskId } = await prepared.json();
    await page.getByRole('button', { name: /Lock .* in Escrow/ }).click({ timeout: 30_000 });
    await page.getByText('Escrow settlement confirmed', { exact: true }).waitFor({ timeout: 120_000 });
    console.log('PASS browser Hire & Run, real approvals, model output, and confirmed escrow');
    await page.screenshot({ path: '.env.demo-runtime/browser-paid-confirmation.png' });
    await page.goto(portal + '/dashboard/tasks?task=' + taskId);
    await page.getByRole('heading', { name: 'Task History' }).waitFor();
    await page.getByText(/^Execution proof /).waitFor();
    await page.reload();
    await page.getByText(/^Execution proof /).waitFor();
    console.log('PASS browser task history persists after reload');
    await page.screenshot({ path: '.env.demo-runtime/browser-task-history.png' });
  } finally {
    await browser.close();
  }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
