const hre = require("hardhat");
const fs = require("fs");
const path = require("path");

async function main() {
  console.log("Memulai deployment EHR...");

  const ContractFactory = await hre.ethers.getContractFactory("EHR");

  // Constructor EHR tidak membutuhkan argumen.
  // Akun yang melakukan deploy otomatis menjadi owner sekaligus authority pertama.
  const contract = await ContractFactory.deploy();

  await contract.waitForDeployment();

  const contractAddress = await contract.getAddress();
  const tx = contract.deploymentTransaction();
  const receipt = tx ? await tx.wait() : null;
  const network = await hre.ethers.provider.getNetwork();

  console.log("Deployment berhasil!");
  console.log("Jaringan:", hre.network.name, "(chainId:", Number(network.chainId) + ")");
  console.log("Alamat kontrak:", contractAddress);
  if (receipt) console.log("Blok deploy:", receipt.blockNumber);

  // Simpan alamat kontrak ke deployment.json
  const deploymentData = {
    contractName: "EHR",
    address: contractAddress,
    network: hre.network.name,
    chainId: Number(network.chainId),
    deployBlock: receipt ? receipt.blockNumber : 0,
  };

  const deploymentPath = path.join(__dirname, "..", "deployment.json");

  fs.writeFileSync(
    deploymentPath,
    JSON.stringify(deploymentData, null, 2)
  );

  console.log("Alamat kontrak disimpan ke deployment.json");

  // Salin ABI terbaru ke backend/EHR_abi.json agar tersedia saat deploy online (artifacts/ di-ignore Git)
  const artifactPath = path.join(__dirname, "..", "artifacts", "contracts", "EHR.sol", "EHR.json");
  if (fs.existsSync(artifactPath)) {
    const artifact = JSON.parse(fs.readFileSync(artifactPath, "utf8"));
    const backendAbiPath = path.join(__dirname, "..", "backend", "EHR_abi.json");
    fs.writeFileSync(backendAbiPath, JSON.stringify({ abi: artifact.abi }, null, 2));
    console.log("ABI kontrak disalin ke backend/EHR_abi.json");
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
