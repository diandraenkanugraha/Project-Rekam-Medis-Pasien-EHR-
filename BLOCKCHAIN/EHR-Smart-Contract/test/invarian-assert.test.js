// test/invarian-assert.test.js
// Bukti DINAMIS pelengkap SMTChecker: ratusan operasi acak (seed tetap, bisa diulang) mencoba melanggar 12 assert di EHR.sol.
// Karena assert yang gagal membuat transaksi revert dengan Panic(0x01), satu pelanggaran saja akan terdeteksi di sini.
// CATATAN JUJUR: ini PENGUJIAN, bukan pembuktian formal. Ia hanya membuktikan "tidak ditemukan pelanggaran pada jalur yang dicoba".
// Jalankan: npx hardhat test test\invarian-assert.test.js
const assert = require("node:assert/strict");
const { ethers } = require("hardhat");

const DOC = 1, HOSP = 2, ZERO = ethers.ZeroHash;
const N_LANGKAH = 600;

function rng(seed) { // mulberry32: deterministik
  return () => { seed |= 0; seed = (seed + 0x6D2B79F5) | 0; let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
}
const isPanic = (e) => /panic code 0x1\b|Assertion error/i.test([e.message, e.shortMessage, e.reason].filter(Boolean).join(" ")) ||
  (e.revert?.name === "Panic" && Number(e.revert.args?.[0]) === 1);

describe("Invarian (dinamis) - pelengkap SMTChecker", function () {
  this.timeout(240000);

  it(`${N_LANGKAH} operasi acak: tidak ada assert yang gagal dan semua invarian tetap benar`, async () => {
    const R = rng(20261211);
    const pick = (arr) => arr[Math.floor(R() * arr.length)];
    const S = await ethers.getSigners();
    const ehr = await (await ethers.getContractFactory("EHR")).deploy();
    const stat = {}; const hit = (k) => (stat[k] = (stat[k] || 0) + 1);
    let panics = 0, seq = 0;

    // run: jalankan satu transaksi; revert kustom = wajar (ditolak aturan), Panic assert = PELANGGARAN INVARIAN
    async function run(nama, fn) {
      try { const tx = await fn(); await tx.wait(); hit(nama + ":berhasil"); return true; }
      catch (e) {
        if (isPanic(e)) { panics++; assert.fail(`ASSERT GAGAL pada ${nama}: ${e.message.slice(0, 160)}`); }
        hit(nama + ":ditolak"); return false;
      }
    }

    // ---- model bayangan untuk memeriksa invarian dari luar
    const hospitals = [], doctors = [], patients = [];   // {signer, id}
    const records = [];                                  // {id, pid, patient, status}
    const familyPairs = [];                              // {patient, pid, wallet}
    const entityIds = [];
    const freeWallets = S.slice(8);                      // dompet bebas (boleh dipakai berulang, termasuk lintas peran)

    // persiapan: 2 RS, 2 dokter, 3 pasien
    for (let i = 1; i <= 2; i++) { await ehr.registerEntity(S[i].address, "RS " + i, "LIC-H" + i, "Jl", HOSP, ZERO); const id = await ehr.entityIdOf(S[i].address); hospitals.push({ s: S[i], id }); entityIds.push(id); }
    for (let i = 3; i <= 4; i++) { await ehr.registerEntity(S[i].address, "dr " + i, "LIC-D" + i, "Umum", DOC, hospitals[i - 3].id); const id = await ehr.entityIdOf(S[i].address); doctors.push({ s: S[i], id }); entityIds.push(id); }
    for (let i = 5; i <= 7; i++) { await ehr.registerPatient(S[i].address, ethers.id("nik" + i), ethers.id("prof" + i)); patients.push({ s: S[i], id: await ehr.patientIdOf(S[i].address) }); }

    const staff = () => pick([...hospitals, ...doctors]);
    const junkHosp = () => pick([ZERO, ethers.id("acak" + seq), pick(doctors).id, pick(patients).id, pick(hospitals).id, pick(hospitals).id, pick(hospitals).id]);

    async function cekInvarian() {
      // (4) dokter selalu punya RS (hospitalId != 0 dan menunjuk RS); RS tidak punya induk
      for (const id of entityIds) {
        const e = await ehr.getEntity(id);
        if (Number(e.role) === DOC) { assert.notEqual(e.hospitalId, ZERO, "dokter tanpa RS"); assert.equal(Number((await ehr.getEntity(e.hospitalId)).role), HOSP, "induk dokter bukan RS"); }
        else assert.equal(e.hospitalId, ZERO, "RS punya induk");
      }
      // (3) tautan keluarga tidak active DAN pending sekaligus
      for (const f of familyPairs) { const l = await ehr.connect(f.patient).getFamilyLink(f.pid, f.wallet.address); assert.ok(!(l.active && l.pending), "keluarga active+pending"); }
    }

    for (let step = 0; step < N_LANGKAH; step++) {
      seq = step;
      const op = Math.floor(R() * 12);
      if (op === 0) { // daftar entitas dengan RS induk acak/rusak
        const role = pick([DOC, DOC, HOSP]); const w = pick(freeWallets);
        const ok = await run("registerEntity", () => ehr.registerEntity(w.address, "E" + step, "LIC" + step, "d", role, role === DOC ? junkHosp() : pick([ZERO, ZERO, hospitals[0].id])));
        if (ok) { const id = await ehr.entityIdOf(w.address); entityIds.push(id); if (role === DOC) doctors.push({ s: w, id }); else hospitals.push({ s: w, id }); }
      } else if (op === 1) { // daftar pasien
        const w = pick(freeWallets);
        const ok = await run("registerPatient", () => ehr.registerPatient(w.address, ethers.id("nik-x" + step), ethers.id("prof-x" + step)));
        if (ok) patients.push({ s: w, id: await ehr.patientIdOf(w.address) });
      } else if (op === 2 || op === 3) { // pasien beri/cabut akses
        const p = pick(patients); const t = pick([...hospitals, ...doctors]);
        await run(op === 2 ? "grantAccess" : "revokeAccess", () => (op === 2 ? ehr.connect(p.s).grantAccess(p.id, t.id) : ehr.connect(p.s).revokeAccess(p.id, t.id)));
      } else if (op === 4 || op === 5) { // staf mencatat rekam medis
        const st = staff(); const p = pick(patients);
        const ok = await run("createRecord", () => ehr.connect(st.s).createRecord(p.id, ethers.id("h" + step), "local://r" + step, "Rawat"));
        if (ok) {
          const id = records.length + 1; const r = await ehr.connect(p.s).getRecord(id);
          assert.equal(r.id, BigInt(id), "ID rekam medis tidak berurutan");           // invarian 2
          assert.equal(await ehr.ownerOf(id), p.s.address);
          records.push({ id, pid: p.id, patient: p.s, status: 0 });
        }
      } else if (op === 6 || op === 7) { // staf mengubah status (sering sengaja salah: lompat/mundur)
        if (!records.length) continue;
        const rec = pick(records); const st = staff(); const target = R() < 0.5 ? rec.status + 1 : Math.floor(R() * 4);
        const ok = await run("updateRecordStatus", () => ehr.connect(st.s).updateRecordStatus(rec.id, target));
        const now = Number((await ehr.connect(rec.patient).getRecord(rec.id)).status);
        if (ok) assert.equal(now, rec.status + 1, "status tidak naik tepat satu langkah");   // invarian 1
        else assert.equal(now, rec.status, "status berubah padahal transaksi ditolak");
        assert.ok(now >= rec.status && now <= 3, "status mundur / melewati DISCHARGED");
        rec.status = now;
      } else { // keluarga: semua jalur
        // pilihan sengaja dipersempit (3 pasien x 3 dompet) agar urutan seperti request -> grantFamily pada pasangan yang SAMA sering terjadi
        const p = pick(patients.slice(0, 3)); const w = pick(freeWallets.slice(0, 3));
        const k = Math.floor(R() * 5);
        const nama = ["grantFamily", "requestFamilyAccess", "approveFamilyRequest", "rejectFamilyRequest", "revokeFamily"][k];
        if (nama === "grantFamily") await run(nama, () => ehr.connect(p.s).grantFamily(w.address, "Ibu"));
        else if (nama === "requestFamilyAccess") await run(nama, () => ehr.connect(w).requestFamilyAccess(p.id, "Adik"));
        else if (nama === "approveFamilyRequest") await run(nama, () => ehr.connect(p.s).approveFamilyRequest(w.address));
        else if (nama === "rejectFamilyRequest") await run(nama, () => ehr.connect(p.s).rejectFamilyRequest(w.address));
        else await run(nama, () => ehr.connect(p.s).revokeFamily(w.address));
        if (!familyPairs.find(f => f.pid === p.id && f.wallet.address === w.address)) familyPairs.push({ patient: p.s, pid: p.id, wallet: w });
        const l = await ehr.connect(p.s).getFamilyLink(p.id, w.address);
        assert.ok(!(l.active && l.pending), "keluarga active+pending");
      }
      if (step % 50 === 49) await cekInvarian();
    }
    await cekInvarian();
    // invarian 2: penghitung tidak melompat; rekam medis berikutnya belum ada
    let e2 = null; try { await ehr.getRecordOwner(records.length + 1); } catch (e) { e2 = e; }
    assert.ok(e2 && /RecordNotFound/.test(e2.message + (e2.revert?.name || "")), "ada rekam medis di luar hitungan");

    console.log("      ringkasan operasi:", JSON.stringify(stat));
    console.log(`      entitas=${entityIds.length} pasien=${patients.length} rekam medis=${records.length} pasangan keluarga=${familyPairs.length} panic=${panics}`);
    // uji tidak kosong: tiap jalur assert benar-benar tercapai
    for (const k of ["registerEntity:berhasil", "createRecord:berhasil", "updateRecordStatus:berhasil", "grantFamily:berhasil", "requestFamilyAccess:berhasil", "approveFamilyRequest:berhasil", "rejectFamilyRequest:berhasil", "revokeFamily:berhasil"])
      assert.ok((stat[k] || 0) > 0, "jalur tidak pernah tercapai: " + k);
    assert.equal(panics, 0);
  });

  // Jalur yang TIDAK tercakup uji lain maupun uji acak: pasien menunjuk langsung wallet yang permintaannya masih pending.
  // Ini jalur di mana grantFamily harus membersihkan 'pending' (invarian 3: active dan pending tidak boleh sekaligus).
  it("grantFamily pada wallet yang masih pending membersihkan status pending", async () => {
    const S = await ethers.getSigners();
    const ehr = await (await ethers.getContractFactory("EHR")).deploy();
    await ehr.registerPatient(S[1].address, ethers.id("n1"), ethers.id("p1"));
    const pid = await ehr.patientIdOf(S[1].address);
    await (await ehr.connect(S[2]).requestFamilyAccess(pid, "Adik")).wait();
    assert.equal((await ehr.connect(S[1]).getFamilyLink(pid, S[2].address)).pending, true);
    await (await ehr.connect(S[1]).grantFamily(S[2].address, "Ibu")).wait();
    const l = await ehr.connect(S[1]).getFamilyLink(pid, S[2].address);
    assert.equal(l.active, true);
    assert.equal(l.pending, false);
    let err = null; try { await ehr.connect(S[1]).approveFamilyRequest(S[2].address); } catch (e) { err = e; }
    assert.ok(err && /NoPendingRequest/.test(err.message + (err.revert?.name || "")), "permintaan seharusnya sudah tidak pending");
  });
});
