// SMTChecker pada contoh Vault dari modul (kecil, selesai dalam hitungan detik-menit).
//   node scripts/smt-vault.js              -> timeout 20000 (nilai modul)
//   $env:SMT_TIMEOUT="0"; node scripts/smt-vault.js   -> timeout 0 (tanpa thread timer)
const fs = require("fs");
const path = require("path");
const solc = require("solc");
const file = process.argv[2] || "smt-demo/Vault.sol";   // contoh: node scripts/smt-vault.js smt-demo/Guards.sol
const input = {
  language: "Solidity",
  sources: { [file]: { content: fs.readFileSync(path.join(__dirname, "..", file), "utf8") } },
  settings: {
    outputSelection: { "*": { "*": ["abi"] } },
    modelChecker: {
      engine: "chc",
      targets: (process.env.SMT_TARGETS || "assert,underflow,overflow,divByZero,outOfBounds").split(","),
      timeout: Number(process.env.SMT_TIMEOUT ?? 20000),
      showProvedSafe: true,
      showUnproved: true,
    },
  },
};
console.log("solc-js:", solc.version(), "| timeout:", input.settings.modelChecker.timeout);
const t0 = Date.now();
let out;
try { out = JSON.parse(solc.compile(JSON.stringify(input))); }
catch (e) { console.log("solc melempar pengecualian:", e.message); process.exit(2); }
const c = { error: 0, warning: 0, info: 0 };
for (const e of out.errors || []) { c[e.severity] = (c[e.severity] || 0) + 1; console.log(`\n[${e.severity.toUpperCase()}] ${e.formattedMessage.trim()}`); }
console.log(`\n=== RINGKASAN: ${c.error} error, ${c.warning} warning, ${c.info} info | ${((Date.now() - t0) / 1000).toFixed(0)} detik ===`);
