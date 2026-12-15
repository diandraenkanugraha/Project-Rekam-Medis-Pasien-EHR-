const assert = require("node:assert/strict");
const { ethers } = require("hardhat");

const H = (s) => ethers.keccak256(ethers.toUtf8Bytes(s));
// PERBAIKAN AUDIT F1: registerPatient kini menerima dua HASH (HMAC dari backend), bukan data pribadi mentah.
const PH = (nik) => [H("hmac-nik:" + nik), H("hmac-profil:" + nik)];
const DOC = 1, HOSP = 2, ZERO = ethers.ZeroHash;

// Memastikan sebuah panggilan DITOLAK kontrak dengan custom error tertentu (tanpa library tambahan).
async function reverts(promise, errName) {
  try { await promise; } catch (e) {
    const msg = [e.message, e.shortMessage, e.reason, e.revert?.name].filter(Boolean).join(" ");
    assert.ok(msg.includes(errName), `diharapkan error ${errName}, tetapi: ${msg.slice(0, 200)}`);
    return;
  }
  assert.fail(`diharapkan ditolak dengan ${errName}, tetapi berhasil`);
}

describe("EHR v2 - peran dan hak akses", function () {
  let ehr, A, P, P2, hospA, hospB, docA, docA2, docB, fam, stranger;
  let pid, hA, hB, dA, dA2, dB;

  async function idOfEntity(w) { return ehr.entityIdOf(w.address); }
  async function createAs(doc, patientId = pid, label = "x") {
    const tx = await ehr.connect(doc).createRecord(patientId, H(label), "local://" + label, "Rawat Jalan");
    await tx.wait();
  }

  beforeEach(async () => {
    [A, P, P2, hospA, hospB, docA, docA2, docB, fam, stranger] = await ethers.getSigners();
    ehr = await (await ethers.getContractFactory("EHR")).deploy();
    await ehr.registerPatient(P.address, ...PH("3201234567890001"));
    await ehr.registerPatient(P2.address, ...PH("3201234567890002"));
    pid = await ehr.patientIdOf(P.address);
    await ehr.registerEntity(hospA.address, "RS A", "RS-A", "Jl. A", HOSP, ZERO);
    await ehr.registerEntity(hospB.address, "RS B", "RS-B", "Jl. B", HOSP, ZERO);
    hA = await idOfEntity(hospA); hB = await idOfEntity(hospB);
    await ehr.registerEntity(docA.address, "dr. A", "STR-A", "Umum", DOC, hA);
    await ehr.registerEntity(docA2.address, "dr. A2", "STR-A2", "Anak", DOC, hA);
    await ehr.registerEntity(docB.address, "dr. B", "STR-B", "Umum", DOC, hB);
    dA = await idOfEntity(docA); dA2 = await idOfEntity(docA2); dB = await idOfEntity(docB);
  });

  describe("registrasi (Authority = regulator)", () => {
    it("dokter wajib punya RS yang valid", async () => {
      await reverts(ehr.registerEntity(stranger.address, "dr. X", "STR-X", "Umum", DOC, ZERO), "InvalidHospital");
      await reverts(ehr.registerEntity(stranger.address, "dr. X", "STR-X", "Umum", DOC, dA), "InvalidHospital"); // induk bukan RS
    });
    it("RS tidak boleh punya RS induk", async () => {
      await reverts(ehr.registerEntity(stranger.address, "RS C", "RS-C", "Jl. C", HOSP, hA), "InvalidHospital");
    });
    it("hanya Authority yang boleh mendaftarkan", async () => {
      await reverts(ehr.connect(docA).registerEntity(stranger.address, "dr. X", "STR-X", "Umum", DOC, hA), "NotAuthority");
      await reverts(ehr.connect(P).registerPatient(stranger.address, ...PH("3201234567890009")), "NotAuthority");
    });
    it("struct Entity menyimpan hospitalId", async () => {
      assert.equal((await ehr.getEntity(dA)).hospitalId, hA);
      assert.equal((await ehr.getEntity(hA)).hospitalId, ZERO);
    });
  });

  describe("mencatat rekam medis (dokter/RS menandatangani sendiri)", () => {
    it("Authority dan orang tanpa peran TIDAK bisa mencatat", async () => {
      await ehr.connect(P).grantAccess(pid, dA);
      await reverts(ehr.createRecord(pid, H("a"), "ref", "m"), "NotMedicalStaff");
      await reverts(ehr.connect(stranger).createRecord(pid, H("a"), "ref", "m"), "NotMedicalStaff");
      await reverts(ehr.connect(P).createRecord(pid, H("a"), "ref", "m"), "NotMedicalStaff");
    });
    it("tanpa izin pasien ditolak", async () => {
      await reverts(ehr.connect(docA).createRecord(pid, H("a"), "ref", "m"), "AccessDenied");
    });
    it("dengan izin: berhasil, NFT ke pasien, pembuat = msg.sender, RS terisi", async () => {
      await ehr.connect(P).grantAccess(pid, dA);
      await createAs(docA);
      assert.equal(await ehr.ownerOf(1), P.address);
      const r = await ehr.connect(P).getRecord(1);
      assert.equal(r.doctorId, dA);
      assert.equal(r.hospitalId, hA);
    });
    it("RS bisa mencatat langsung bila diberi akses", async () => {
      await ehr.connect(P).grantAccess(pid, hA);
      await createAs(hospA);
      assert.equal((await ehr.connect(P).getRecord(1)).hospitalId, hA);
    });
    it("izin untuk RS berlaku untuk dokternya, tidak untuk dokter RS lain", async () => {
      await ehr.connect(P).grantAccess(pid, hA);
      await createAs(docA); await createAs(docA2, pid, "b");
      await reverts(ehr.connect(docB).createRecord(pid, H("c"), "ref", "m"), "AccessDenied");
      assert.equal(await ehr.hasAccess(dA, pid), true);
      assert.equal(await ehr.hasAccess(dB, pid), false);
    });
    it("pasien lain tidak terdampak izin", async () => {
      await ehr.connect(P).grantAccess(pid, dA);
      const pid2 = await ehr.patientIdOf(P2.address);
      await reverts(ehr.connect(docA).createRecord(pid2, H("a"), "ref", "m"), "AccessDenied");
    });
  });

  describe("status rekam medis", () => {
    beforeEach(async () => { await ehr.connect(P).grantAccess(pid, dA); await createAs(docA); });
    it("maju satu langkah oleh dokter berakses; tidak bisa lompat", async () => {
      await reverts(ehr.connect(docA).updateRecordStatus(1, 2), "InvalidStatusTransition");
      await ehr.connect(docA).updateRecordStatus(1, 1);
      await ehr.connect(docA).updateRecordStatus(1, 2);
      assert.equal(Number((await ehr.connect(P).getRecord(1)).status), 2);
    });
    it("Authority, orang asing, dan dokter tanpa akses ditolak", async () => {
      await reverts(ehr.updateRecordStatus(1, 1), "NotMedicalStaff");
      await reverts(ehr.connect(stranger).updateRecordStatus(1, 1), "NotMedicalStaff");
      await reverts(ehr.connect(docB).updateRecordStatus(1, 1), "AccessDenied");
    });
    it("status tidak pernah mundur", async () => {
      await ehr.connect(docA).updateRecordStatus(1, 1);
      await reverts(ehr.connect(docA).updateRecordStatus(1, 0), "InvalidStatusTransition");
    });
  });

  describe("membaca: pasien, RS pemegang berkas, Authority", () => {
    beforeEach(async () => { await ehr.connect(P).grantAccess(pid, dA); await createAs(docA); });
    it("Authority tidak bisa membaca isi", async () => {
      await reverts(ehr.getRecord(1), "AccessDenied");
      await reverts(ehr.getPatientHistory(pid), "AccessDenied");
    });
    it("RS pembuat tetap bisa membaca setelah akses dicabut (pemegang berkas), RS lain tidak", async () => {
      await ehr.connect(P).revokeAccess(pid, dA);
      await ehr.connect(hospA).getRecord(1);      // RS pemegang berkas
      await ehr.connect(docA2).getRecord(1);      // dokter lain di RS yang sama
      await reverts(ehr.connect(hospB).getRecord(1), "AccessDenied");
      await reverts(ehr.connect(docB).getRecord(1), "AccessDenied");
    });
    it("tetapi akses revoke menghentikan penulisan baru", async () => {
      await ehr.connect(P).revokeAccess(pid, dA);
      await reverts(ehr.connect(docA).createRecord(pid, H("n"), "ref", "m"), "AccessDenied");
      await reverts(ehr.connect(docA).updateRecordStatus(1, 1), "AccessDenied");
    });
    it("riwayat untuk RS tanpa izin hanya memuat rekam medis RS itu", async () => {
      await ehr.connect(P).grantAccess(pid, dB);
      await createAs(docB, pid, "b");                       // record 2 dibuat di RS B
      await ehr.connect(P).revokeAccess(pid, dA);
      await ehr.connect(P).revokeAccess(pid, dB);
      const hist = await ehr.connect(hospA).getPatientHistory(pid);
      assert.equal(hist.length, 1); assert.equal(hist[0].id, 1n);
      const histB = await ehr.connect(hospB).getPatientHistory(pid);
      assert.equal(histB.length, 1); assert.equal(histB[0].id, 2n);
      assert.equal((await ehr.connect(P).getPatientHistory(pid)).length, 2);
      await reverts(ehr.connect(stranger).getPatientHistory(pid), "AccessDenied");
    });
    it("grant/revoke akses hanya oleh pasien itu sendiri", async () => {
      await reverts(ehr.connect(stranger).grantAccess(pid, dB), "NotPatient");
      await reverts(ehr.connect(docA).revokeAccess(pid, dA), "NotPatient");
      await reverts(ehr.connect(P2).grantAccess(pid, dB), "NotPatient");
    });
  });

  describe("keluarga (hanya baca)", () => {
    beforeEach(async () => { await ehr.connect(P).grantAccess(pid, dA); await createAs(docA); });
    it("penunjukan langsung: bisa membaca, tidak bisa menulis, bisa dicabut", async () => {
      await reverts(ehr.connect(fam).getRecord(1), "AccessDenied");
      await ehr.connect(P).grantFamily(fam.address, "Ibu");
      await ehr.connect(fam).getRecord(1);
      assert.equal((await ehr.connect(fam).getPatientHistory(pid)).length, 1);
      await reverts(ehr.connect(fam).createRecord(pid, H("z"), "ref", "m"), "NotMedicalStaff");
      await reverts(ehr.connect(fam).updateRecordStatus(1, 1), "NotMedicalStaff");
      await reverts(ehr.connect(fam).grantAccess(pid, dB), "NotPatient");
      await ehr.connect(P).revokeFamily(fam.address);
      await reverts(ehr.connect(fam).getRecord(1), "AccessDenied");
    });
    it("alur permintaan: pending -> disetujui pasien", async () => {
      await ehr.connect(fam).requestFamilyAccess(pid, "Adik");
      await reverts(ehr.connect(fam).getRecord(1), "AccessDenied");   // belum disetujui
      await reverts(ehr.connect(fam).requestFamilyAccess(pid, "Adik"), "RequestAlreadyPending");
      const l = await ehr.connect(P).getFamilyLink(pid, fam.address);
      assert.equal(l.pending, true); assert.equal(l.relasi, "Adik");
      await ehr.connect(P).approveFamilyRequest(fam.address);
      await ehr.connect(fam).getRecord(1);
    });
    it("alur permintaan: ditolak pasien", async () => {
      await ehr.connect(fam).requestFamilyAccess(pid, "Teman");
      await ehr.connect(P).rejectFamilyRequest(fam.address);
      await reverts(ehr.connect(fam).getRecord(1), "AccessDenied");
      await reverts(ehr.connect(P).approveFamilyRequest(fam.address), "NoPendingRequest");
    });
    it("hanya pasien yang boleh menyetujui/menunjuk; orang lain tidak bisa", async () => {
      await ehr.connect(fam).requestFamilyAccess(pid, "Adik");
      await reverts(ehr.connect(stranger).approveFamilyRequest(fam.address), "NotPatient");
      await reverts(ehr.connect(fam).approveFamilyRequest(fam.address), "NotPatient");
    });
    it("pasien lain tidak bisa membuka tautan keluarga orang lain", async () => {
      await ehr.connect(P).grantFamily(fam.address, "Ibu");
      await reverts(ehr.connect(stranger).getFamilyLink(pid, fam.address), "AccessDenied");
      await reverts(ehr.connect(P2).getFamilyLink(pid, fam.address), "AccessDenied");
      await ehr.connect(fam).getFamilyLink(pid, fam.address);
    });
    it("dokter/RS/pasien tidak boleh menjadi keluarga; relasi wajib dan maksimal 40", async () => {
      await reverts(ehr.connect(P).grantFamily(docB.address, "x"), "InvalidTarget");
      await reverts(ehr.connect(P).grantFamily(P2.address, "x"), "InvalidTarget");
      await reverts(ehr.connect(docB).requestFamilyAccess(pid, "x"), "InvalidTarget");
      await reverts(ehr.connect(P).grantFamily(fam.address, ""), "InvalidInput");
      await reverts(ehr.connect(P).grantFamily(fam.address, "a".repeat(41)), "InvalidInput");
    });
  });

  describe("NFT: kepemilikan tidak memberi hak baca", () => {
    beforeEach(async () => { await ehr.connect(P).grantAccess(pid, dA); await createAs(docA); });
    it("pasien memindahkan NFT ke RS B: RS B pemilik tapi belum bisa membaca; pasien tetap bisa", async () => {
      await ehr.connect(P).transferFrom(P.address, hospB.address, 1);
      assert.equal(await ehr.getRecordOwner(1), hospB.address);
      await reverts(ehr.connect(hospB).getRecord(1), "AccessDenied");
      await ehr.connect(P).getRecord(1);
      await ehr.connect(P).grantAccess(pid, hB);
      await ehr.connect(hospB).getRecord(1);                 // setelah izin diberikan
    });
    it("orang lain tidak bisa memindahkan NFT milik pasien", async () => {
      await reverts(ehr.connect(stranger).transferFrom(P.address, stranger.address, 1), "ERC721InsufficientApproval");
      await reverts(ehr.connect(hospA).transferFrom(P.address, hospA.address, 1), "ERC721InsufficientApproval");
    });
  });
});
