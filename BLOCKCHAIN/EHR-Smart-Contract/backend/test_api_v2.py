# Uji backend v2 (peran baru). Jalankan dari folder root SETELAH node Hardhat BARU + deploy:
#   python backend\test_api_v2.py
# Penandatanganan MetaMask ditiru dengan mengirim {to,data} dari akun Hardhat pemilik. Pakai node uji, bukan data demo.
import sys, json
sys.path.insert(0, "backend")
from fastapi.testclient import TestClient
import main
from main import w3
from web3 import Web3
cl = TestClient(main.app)
acc = w3.eth.accounts
A, HA, HB, DA, DB, P, FAM, STR = acc[0], acc[1], acc[2], acc[3], acc[4], acc[5], acc[6], acc[7]

def ok(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name, extra)
    if not cond: sys.exit(1)
def send(prep):   # pengganti MetaMask: kirim {to,data} dari akun pemilik
    h = w3.eth.send_transaction({"from": prep["from"], "to": prep["to"], "data": prep["data"]}); w3.eth.wait_for_transaction_receipt(h)
    h = h.hex(); return h if h.startswith("0x") else "0x" + h
def tx(url, body=None, **kw):
    r = cl.post(url, json=body, **kw) if body is not None else cl.post(url, **kw)
    ok("prepare " + url, r.status_code == 200, r.text[:110] if r.status_code != 200 else "")
    j = cl.post("/api/confirm", json={"txHash": send(r.json())}); ok("  confirm", j.status_code == 200, j.text[:110] if j.status_code != 200 else j.json()["label"])
    return j.json()
def fails(url, code, body=None, status=None, **kw):
    r = cl.post(url, json=body, **kw) if body is not None else cl.post(url, **kw)
    d = r.json().get("detail", {}); got = d.get("code") if isinstance(d, dict) else d
    ok(f"{url} ditolak ({code})", r.status_code >= 400 and (code is None or got == code), f"{r.status_code} {got}")
def get(url, **params): return cl.get(url, params=params)

# --- PERBAIKAN AUDIT S3: tiap akun harus membuktikan kepemilikan dulu (tanda tangan pesan login), seperti di MetaMask.
# Node Hardhat menandatangani dengan akunnya sendiri lewat personal_sign (tanpa kunci apa pun di berkas ini).
def login(a):
    m = cl.get("/api/auth/nonce", params={"address": a}).json()
    sig = w3.provider.make_request("personal_sign", [Web3.to_hex(text=m["message"]), a])["result"]
    r = cl.post("/api/auth/login", json={"address": a, "nonce": m["nonce"], "signature": sig})
    ok("login " + a[:8], r.status_code == 200, r.text[:100] if r.status_code != 200 else "")
for _a in acc[:8]: login(_a)

# --- registrasi (Authority = regulator)
hA = tx("/api/prepare/entity", dict(actor=A, wallet=HA, role="hospital", nama="RS Alpha", nomorIzin="RS-A", detail="Jl. A"))["entityId"]
hB = tx("/api/prepare/entity", dict(actor=A, wallet=HB, role="hospital", nama="RS Beta", nomorIzin="RS-B", detail="Jl. B"))["entityId"]
fails("/api/prepare/entity", "InvalidHospital", dict(actor=A, wallet=DA, role="doctor", nama="dr. A", nomorIzin="STR-A", detail="Umum"))
dA = tx("/api/prepare/entity", dict(actor=A, wallet=DA, role="doctor", nama="dr. Andi", nomorIzin="STR-A", detail="Umum", hospital_id=hA))["entityId"]
dB = tx("/api/prepare/entity", dict(actor=A, wallet=DB, role="doctor", nama="dr. Budi", nomorIzin="STR-B", detail="Umum", hospital_id=hB))["entityId"]
pj = tx("/api/prepare/patient", dict(actor=A, wallet=P, nama="Ani Test", nik="3201234567890001", tglLahir="2000-01-01", alamat="Cirebon", golDarah="O", noTelepon="081234567890"))
pid = pj["patientId"]
doc = [e for e in get("/api/entities", actor=A).json() if e["id"] == dA][0]
ok("dokter terafiliasi ke RS Alpha", doc["hospitalName"] == "RS Alpha", doc["hospitalName"])

# --- mencatat rekam medis: dokter menandatangani sendiri
form = dict(actor=DA, patient_id=pid, diagnosis="Hipertensi", hasil_lab="TD 150/95", resep_obat="Amlodipine", metadata="Rawat Jalan")
fails("/api/prepare/record", "AccessDenied", data=form)                         # belum ada izin pasien
fails("/api/prepare/record", "NotMedicalStaff", data={**form, "actor": A})      # Authority tak boleh mencatat
tx("/api/prepare/grant", dict(actor=P, target_id=hA))                           # pasien beri akses ke RS Alpha
fails("/api/prepare/record", "AccessDenied", data={**form, "actor": DB})        # dokter RS lain tetap ditolak
j = tx("/api/prepare/record", data=form, files={"file": ("hasil.pdf", b"%PDF-1.4 tes", "application/pdf")})
RID = j["recordId"]; ok("rekam medis tercetak, lampiran terbawa", RID == 1 and j["attachment"]["nama"] == "hasil.pdf")
r = get("/api/records", actor=P).json()["records"]
ok("pasien melihat rekam medisnya + RS pemegang berkas", len(r) == 1 and r[0]["hospitalName"] == "RS Alpha" and r[0]["doctorName"] == "dr. Andi", r[0]["hospitalName"])
ok("pemilik NFT = pasien", r[0]["owner"] == P)
ok("Authority tidak bisa membaca isi", get("/api/records", actor=A).json()["locked"] and get(f"/api/records/{RID}", actor=A).status_code == 403)
d = get(f"/api/records/{RID}", actor=P).json()
ok("isi terdekripsi & integritas valid", d["offchain"]["diagnosis"] == "Hipertensi" and d["integrity"] is True)

# --- status
fails("/api/prepare/status", "InvalidStatusTransition", dict(actor=DA, record_id=RID, new_status=2))
j = tx("/api/prepare/status", dict(actor=DA, record_id=RID, new_status=1)); ok("status maju", j["label"] == "Status menjadi DIAGNOSED")
fails("/api/prepare/status", "NotMedicalStaff", dict(actor=A, record_id=RID, new_status=2))

# --- RS pemegang berkas tetap bisa membaca setelah akses dicabut; RS lain tidak
tx("/api/prepare/revoke", dict(actor=P, target_id=hA))
ok("dokter RS Alpha tetap bisa baca (pemegang berkas)", get(f"/api/records/{RID}", actor=DA).status_code == 200)
ok("RS Alpha melihatnya di daftar", len(get("/api/records", actor=HA).json()["records"]) == 1)
ok("dokter RS Beta tidak bisa baca", get(f"/api/records/{RID}", actor=DB).status_code == 403)
fails("/api/prepare/status", "AccessDenied", dict(actor=DA, record_id=RID, new_status=2))   # menulis butuh izin aktif

# --- keluarga
tx("/api/prepare/family/grant", dict(actor=P, wallet=FAM, relasi="Ibu"))
ok("wallet keluarga berperan 'family'", [a for a in get("/api/accounts").json() if a["address"] == FAM][0]["role"] == "family")
ok("keluarga membaca rekam medis", len(get("/api/records", actor=FAM).json()["records"]) == 1 and get(f"/api/records/{RID}", actor=FAM).status_code == 200)
fails("/api/prepare/record", "NotMedicalStaff", data={**form, "actor": FAM})
fam = get("/api/family", actor=P).json()["links"]; ok("pasien melihat daftar keluarga", len(fam) == 1 and fam[0]["relasi"] == "Ibu" and fam[0]["active"])
fam2 = get("/api/family", actor=FAM).json()["links"]; ok("keluarga melihat pasien yang menunjuknya", len(fam2) == 1 and fam2[0]["patientName"] == "Ani Test")
tx("/api/prepare/family/revoke", dict(actor=P, wallet=FAM))
ok("setelah dicabut tidak bisa baca", get(f"/api/records/{RID}", actor=FAM).status_code == 403 and get("/api/records", actor=FAM).json()["records"] == [])

# --- permintaan akses dari orang yang belum ada di daftar
tx("/api/prepare/family/request", dict(actor=STR, patient_wallet=P, relasi="Adik"))
fails("/api/prepare/family/request", "RequestAlreadyPending", dict(actor=STR, patient_wallet=P, relasi="Adik"))
l = get("/api/family", actor=P).json()["links"]; ok("pasien melihat permintaan menunggu", len(l) == 1 and l[0]["pending"] and l[0]["wallet"] == STR)
ok("belum disetujui = belum bisa baca", get(f"/api/records/{RID}", actor=STR).status_code == 403)
tx("/api/prepare/family/approve", dict(actor=P, wallet=STR))
ok("setelah disetujui bisa baca", get(f"/api/records/{RID}", actor=STR).status_code == 200)
fails("/api/prepare/family/approve", "NotPatient", dict(actor=STR, wallet=STR))     # orang lain tak bisa menyetujui diri sendiri

# --- NFT dipindah ke RS Beta: pemilik, tetapi tidak bisa membaca
j = tx("/api/prepare/transfer", dict(actor=P, record_id=RID, to=HB)); ok("transfer NFT", "dipindahkan" in j["label"])
ok("RS Beta pemilik NFT tapi tidak bisa membaca", get(f"/api/records/{RID}", actor=HB).status_code == 403 and get("/api/records", actor=HB).json()["records"] == [])
ok("pasien tetap bisa membaca", get(f"/api/records/{RID}", actor=P).status_code == 200)
tx("/api/prepare/grant", dict(actor=P, target_id=hB))
ok("setelah pasien memberi izin, RS Beta bisa membaca", get(f"/api/records/{RID}", actor=HB).status_code == 200)

# --- publik & jalur lama
v = get(f"/api/verify/{RID}").json(); ok("verifikasi publik", v["exists"] and v["integrity"] is True)
ok("endpoint lama sudah tidak ada", cl.post("/api/access/grant", json={}).status_code in (404, 405) and cl.post("/api/records", json={}).status_code in (404, 405))
ok("stats berjalan", get("/api/stats").status_code == 200 and get("/api/network").status_code == 200 and get("/api/transactions").status_code == 200)
print("SEMUA TES BACKEND V2 LULUS")
