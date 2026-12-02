const hre = require("hardhat");

async function main() {
  const rpc = new URL(process.env.LOCAL_RPC_URL || "http://127.0.0.1:18546");
  if (rpc.protocol !== "http:" || !["127.0.0.1", "localhost"].includes(rpc.hostname) ||
      rpc.username || rpc.password) {
    throw new Error("Local deployment requires a loopback RPC URL.");
  }
  const provider = new hre.ethers.JsonRpcProvider(rpc.toString());
  if ((await provider.getNetwork()).chainId !== 31337n) {
    throw new Error("Local deployment requires chain ID 31337.");
  }
  const [deployer, defaultOracle, staker, dao] = await provider.listAccounts();
  const oracle = process.env.SETTLEMENT_ORACLE_ADDRESS || defaultOracle.address;
  const deploy = async (name, ...args) => {
    const contract = await (await hre.ethers.getContractFactory(name, deployer)).deploy(...args);
    await contract.waitForDeployment();
    return contract.getAddress();
  };
  const token = await deploy("MockUSDC");
  const registry = await deploy("AgentRegistry");
  const marketplace = await deploy("AgentMarketplace", token, dao.address, staker.address, oracle);
  console.log(JSON.stringify({
    chainId: 31337, rpcUrl: rpc.toString(), token, registry, marketplace, oracle, testTokenHolder: deployer.address,
  }, null, 2));
  provider.destroy();
}

main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
