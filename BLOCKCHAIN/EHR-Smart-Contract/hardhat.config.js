require("dotenv").config();
require("@nomicfoundation/hardhat-ethers");

// SMTChecker (Modul 13) hanya aktif bila variabel lingkungan SMT=1, supaya kompilasi dan uji harian tetap cepat.
//   Aktif : $env:SMT = "1"; npx hardhat compile --force; Remove-Item Env:SMT
//   Biasa : npx hardhat compile
const smt = process.env.SMT === "1";

const modelChecker = {
  engine: "chc", // Constrained Horn Clauses (paling disarankan modul)
  targets: ["assert", "underflow", "overflow", "divByZero", "outOfBounds"],
  timeout: 20000, // milidetik per pertanyaan solver
  contracts: { "contracts/EHR.sol": ["EHR"] }, // hanya kontrak kita, bukan OpenZeppelin
  showProvedSafe: true, // tampilkan target yang BERHASIL dibuktikan (bukti untuk laporan)
};

module.exports = {
  solidity: {
    version: "0.8.28",
    settings: {
      evmVersion: "cancun",
      optimizer: {
        enabled: true,
        runs: 200,
      },
      ...(smt ? { modelChecker } : {}),
    },
  },
  networks: {
    localhost: {
      url: "http://127.0.0.1:8545",
      chainId: 31337,
    },
    ...(process.env.SEPOLIA_RPC_URL
      ? {
          sepolia: {
            url: process.env.SEPOLIA_RPC_URL,
            chainId: 11155111,
            accounts: process.env.DEPLOYER_PRIVATE_KEY ? [process.env.DEPLOYER_PRIVATE_KEY] : [],
          },
        }
      : {}),
  },
};
