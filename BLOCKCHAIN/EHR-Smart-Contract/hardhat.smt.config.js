// Konfigurasi KHUSUS SMTChecker: memakai solc-js (npm) karena kompiler native Windows tidak membawa Z3.
// Pakai:  npm i --no-save solc@0.8.28
//         npx hardhat --config hardhat.smt.config.js compile --force
if (process.env.SMT === undefined) process.env.SMT = "1";   // aktifkan modelChecker dari hardhat.config.js
const base = require("./hardhat.config.js");
const { subtask } = require("hardhat/config");
const { TASK_COMPILE_SOLIDITY_GET_SOLC_BUILD } = require("hardhat/builtin-tasks/task-names");

subtask(TASK_COMPILE_SOLIDITY_GET_SOLC_BUILD, async () => {
  const solc = require("solc");
  const v = solc.version().split(".Emscripten")[0];   // mis. "0.8.28+commit.7893614a"
  return { compilerPath: require.resolve("solc/soljson.js"), isSolcJs: true, version: v.split("+")[0], longVersion: v };
});

module.exports = base;
