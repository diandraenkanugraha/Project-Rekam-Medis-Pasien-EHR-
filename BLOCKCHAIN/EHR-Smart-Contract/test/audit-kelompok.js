// test/audit-kelompok.js  (VERSI SETELAH PERBAIKAN AUDIT, cabang perbaikan-audit)
// Versi rentan (tag v2-audit-rentan) memakai registerPatient(wallet, struct data pribadi) dan uji F1-nya LULUS sebagai bukti serangan.
// Di sini uji F1 dibalik: membuktikan calldata kini hanya berisi hash. Uji S3/A2/F2 tidak berubah.
// Jalankan: npx hardhat test test\audit-kelompok.js
const assert = require("node:assert/strict");
const { ethers } = require("hardhat");

const HOSPITAL = 2;
const NIK = "3209876543210001";
const NAMA = "Siti Aminah";
const ALAMAT = "Jl. Merdeka No. 12, Cirebon";
const TELP = "081234567890";
// Pada aplikasi, kedua hash ini dihitung backend (HMAC dengan kunci rahasia). Di uji cukup nilai 32 byte.
const nikH = (s) => ethers.id("hmac-nik:" + s);
const profH = (s) => ethers.id("hmac-profil:" + s);

async function reverts(fn) {
  try { await fn(); } catch (e) { return e; }
  assert.fail("seharusnya revert, tetapi berhasil");
}
const nama = (e) => String(e.revert?.name ?? e.message);

describe("Audit kelompok - bukti pada EHR (setelah perbaikan F1)", function () {
  let ehr, authority, rs, pasien, penyerang, pid, rsId;

  beforeEach(async () => {
    [authority, rs, pasien, penyerang] = await ethers.getSigners();
    ehr = await (await ethers.getContractFactory("EHR")).deploy();
    await ehr.waitForDeployment();
    await (await ehr.registerEntity(rs.address, "RS Alpha", "IZIN-RS-001", "Cirebon", HOSPITAL, ethers.ZeroHash)).wait();
    await (await ehr.registerPatient(pasien.address, nikH(NIK), profH(NIK))).wait();
    pid = await ehr.patientIdOf(pasien.address);
    rsId = await ehr.entityIdOf(rs.address);
  });

  // ---- F1 (Tinggi) SUDAH DIPERBAIKI: calldata hanya hash ----
  it("F1: calldata registerPatient hanya berisi hash, tanpa data pribadi mentah", async () => {
    const fn = ehr.interface.getFunction("registerPatient");
    assert.ok(fn.inputs.every((i) => i.type !== "string" && i.type !== "tuple"));   // tidak ada argumen teks/struct
    const tx = await ehr.registerPatient(penyerang.address, nikH("3209876543210002"), profH("x"));
    await tx.wait();
    const onChain = await ethers.provider.getTransaction(tx.hash);
    assert.equal(ethers.dataLength(onChain.data), 4 + 32 * 3);                     // selector + alamat + 2 hash
    for (const rahasia of [NIK, "3209876543210002", NAMA, ALAMAT, TELP]) {
      assert.ok(!onChain.data.includes(ethers.hexlify(ethers.toUtf8Bytes(rahasia)).slice(2)), "bocor: " + rahasia);
    }
  });

  it("F1: validasi tetap berlaku (hash NIK ganda, hash kosong, bukan authority)", async () => {
    let e = await reverts(() => ehr.registerPatient(penyerang.address, nikH(NIK), profH("lain")));
    assert.ok(nama(e).includes("PatientAlreadyRegistered"));
    e = await reverts(() => ehr.registerPatient(penyerang.address, ethers.ZeroHash, profH("a")));
    assert.ok(nama(e).includes("InvalidInput"));
    e = await reverts(() => ehr.registerPatient(penyerang.address, nikH("baru"), ethers.ZeroHash));
    assert.ok(nama(e).includes("InvalidInput"));
    e = await reverts(() => ehr.connect(penyerang).registerPatient(penyerang.address, nikH("baru"), profH("b")));
    assert.ok(nama(e).includes("NotAuthority"));
  });

  // ---- S3 (sisi kontrak): pembatasan baca bergantung pada msg.sender yang bisa ditiru di eth_call ----
  it("S3: siapa pun bisa meniru 'from' pasien lewat eth_call dan lolos cek akses getRecord", async () => {
    await (await ehr.connect(pasien).grantAccess(pid, rsId)).wait();
    const dataHash = ethers.keccak256(ethers.toUtf8Bytes("berkas-terenkripsi"));
    await (await ehr.connect(rs).createRecord(pid, dataHash, "local://abc.enc", "Rawat Jalan - Poli Umum")).wait();
    const e = await reverts(() => ehr.connect(penyerang).getRecord(1));
    assert.ok(nama(e).includes("AccessDenied"));
    const data = ehr.interface.encodeFunctionData("getRecord", [1]);
    const raw = await ethers.provider.call({ to: await ehr.getAddress(), from: pasien.address, data });
    const rec = ehr.interface.decodeFunctionResult("getRecord", raw)[0];
    assert.equal(rec.dataHash, dataHash);
    assert.equal(rec.offChainRef, "local://abc.enc");
  });

  // ---- A2/D1 (Rendah, belum diperbaiki): aturan 'satu wallet satu peran' hanya dicek satu arah ----
  it("D1: wallet yang sudah jadi keluarga masih bisa didaftarkan sebagai RS/dokter", async () => {
    await (await ehr.connect(pasien).grantFamily(penyerang.address, "Ibu")).wait();
    await reverts(() => ehr.connect(pasien).grantFamily(rs.address, "Ayah"));
    await (await ehr.registerEntity(penyerang.address, "RS Beta", "IZIN-RS-002", "Bandung", HOSPITAL, ethers.ZeroHash)).wait();
    assert.notEqual(await ehr.entityIdOf(penyerang.address), ethers.ZeroHash);
    const link = await ehr.connect(pasien).getFamilyLink(pid, penyerang.address);
    assert.equal(link.active, true);
  });

  // ---- F2 (Rendah, belum diperbaiki): gas getPatientHistory tumbuh linear ----
  it("F2: gas getPatientHistory naik seiring jumlah rekam medis (loop tanpa batas)", async () => {
    await (await ehr.connect(pasien).grantAccess(pid, rsId)).wait();
    const data = ehr.interface.encodeFunctionData("getPatientHistory", [pid]);
    const addr = await ehr.getAddress();
    const h = (i) => ethers.keccak256(ethers.toUtf8Bytes("h" + i));
    const add = async (n, start) => { for (let i = 0; i < n; i++) await (await ehr.connect(rs).createRecord(pid, h(start + i), "local://r" + (start + i), "Rawat Jalan")).wait(); };
    await add(5, 0);
    const g5 = await ethers.provider.estimateGas({ to: addr, from: pasien.address, data });
    await add(35, 5);
    const g40 = await ethers.provider.estimateGas({ to: addr, from: pasien.address, data });
    console.log("      -> estimasi gas 5 rekam:", g5.toString(), "| 40 rekam:", g40.toString());
    assert.ok(g40 > g5 * 3n);
  });
});
