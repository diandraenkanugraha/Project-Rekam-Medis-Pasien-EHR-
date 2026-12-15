# Audit Keamanan MediChain EHR (Modul 13)

Kelompok 3: Diandra Enka Nugraha (2530801104), Maulana Azidan Ghoni (2530801011), Nahdiya Ilmy (2530801010).

Kontrak yang diaudit: `contracts/EHR.sol` (ERC-721, Solidity ^0.8.24, solc 0.8.28).

## Versi (tag git)

| Tag | Arti |
|---|---|
| `v2-audit-rentan` | versi yang diaudit; bukti serangan F1 dan S3 dijalankan pada versi ini |
| `v2-perbaikan-f1` | temuan F1 diperbaiki (data pribadi tidak lagi di calldata) |
| `v2-perbaikan-s3` | temuan S3 diperbaiki (login bertanda tangan MetaMask, sesi cookie HttpOnly) |
| `v2-audit-smt-model` | asersi SMTChecker dan bukti verifikasi pada model |

## Bukti di folder `audit/`

| Berkas | Isi | Output modul |
|---|---|---|
| `01` sampai `06` | keluaran Slither (penuh, reentrancy, misc, human-summary, High/Medium) | (a) |
| `07`, `24` | pemindaian kunci tertanam dan bukti `.env` tidak ter-commit | lembar checklist S1, S2 |
| `08`, `09` | bukti serangan pada versi rentan (F1, S3) | lembar checklist F1, S3 |
| `10` sampai `15` | uji sesudah perbaikan F1 dan S3 | lembar checklist |
| `16` sampai `18b` | percobaan SMTChecker yang gagal (Z3 tidak tersedia, galat thread) | (c) |
| `18a`, `21` | SMTChecker pada kontrak asli (tidak konklusif: custom error tidak didukung) | (c) |
| `20`, `23` | bukti akar masalah (timeout dan penjaga custom error) | (c) |
| `22` | SMTChecker pada model: 12 dari 12 asersi terbukti aman | (c), (d) |
| `19` | regresi uji Hardhat dan uji invarian dinamis | (d) |

## Menjalankan ulang

```
npm install
npx hardhat test test/ehr-v2.test.js test/audit-kelompok.js test/invarian-assert.test.js   # 33 lulus
python backend/test_api_v2.py          # butuh node: npx hardhat node, lalu npx hardhat run scripts/deploy.js --network localhost
python backend/test_audit_s3.py
npm i --no-save solc@0.8.28            # lalu: node scripts/smt-vault.js smt-demo/model/model_family.sol (SMT_TIMEOUT=0 SMT_TARGETS=assert)
```

CI: `.github/workflows/slither.yml` (Slither, gagal hanya bila ada temuan High).
