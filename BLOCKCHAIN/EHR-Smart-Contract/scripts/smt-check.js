// Jalur 2: jalankan SMTChecker langsung lewat solc-js (standard JSON) dan cetak SEMUA pesan,
// termasuk yang berhasil dibuktikan (info). Pakai:  node scripts/smt-check.js
// (butuh: npm i --no-save solc@0.8.28). Untuk uji alur tanpa SMT: $env:NOSMT="1"
const fs = require("fs");
const path = require("path");
const solc = require("solc");

const root = path.join(__dirname, "..");
const file = "contracts/EHR.sol";
const useSmt = process.env.NOSMT !== "1";

const settings = {
  evmVersion: "cancun",
  optimizer: { enabled: true, runs: 200 },
  outputSelection: { "*": { "*": ["abi"] } },
};
if (useSmt) {
  settings.modelChecker = {
    engine: "chc",
    targets: (process.env.SMT_TARGETS || "assert,underflow,overflow,divByZero,outOfBounds").split(","),
    timeout: Number(process.env.SMT_TIMEOUT ?? 20000),   // 0 = tanpa timer; Z3 memakai batas sumber daya internal (rlimit)
    contracts: { [file]: ["EHR"] },
    showProvedSafe: true,
    showUnproved: true,
  };
  // Opsi percobaan lanjutan: asumsi panggilan eksternal tepercaya (tanpa pemodelan reentrancy) dan daftar fitur yang tidak didukung.
  if (process.env.SMT_EXTCALLS) settings.modelChecker.extCalls = process.env.SMT_EXTCALLS;
  if (process.env.SMT_UNSUPPORTED === "1") settings.modelChecker.showUnsupported = true;
}
const input = { language: "Solidity", sources: { [file]: { content: fs.readFileSync(path.join(root, file), "utf8") } }, settings };

function findImports(p) {
  try { return { contents: fs.readFileSync(path.join(root, "node_modules", p), "utf8") }; }
  catch { return { error: "berkas tidak ditemukan: " + p }; }
}

console.log("solc-js:", solc.version(), "| SMTChecker:", useSmt ? "AKTIF (chc)" : "mati");
const t0 = Date.now();
let out;
try { out = JSON.parse(solc.compile(JSON.stringify(input), { import: findImports })); }
catch (e) { console.log("solc melempar pengecualian:", e.message); process.exit(2); }

const count = { error: 0, warning: 0, info: 0 };
for (const e of out.errors || []) {
  count[e.severity] = (count[e.severity] || 0) + 1;
  console.log(`\n[${e.severity.toUpperCase()}]${e.errorCode ? " (" + e.errorCode + ")" : ""} ${e.formattedMessage.trim()}`);
}
console.log(`\n=== RINGKASAN: ${count.error} error, ${count.warning} warning, ${count.info} info | ${((Date.now() - t0) / 1000).toFixed(0)} detik ===`);
