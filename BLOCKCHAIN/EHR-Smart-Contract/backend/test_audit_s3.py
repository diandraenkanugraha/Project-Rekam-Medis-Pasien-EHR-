# Uji bukti perbaikan audit S3 (baca data tanpa autentikasi). Jalankan dari folder root, node Hardhat + deploy aktif:
#   python backend\test_audit_s3.py
# Pada versi rentan (tag v2-audit-rentan) serangan nomor 1 BERHASIL (data medis terdekripsi keluar tanpa login).
# Pada versi ini semuanya DITOLAK. Node Hardhat menandatangani lewat personal_sign (tanpa kunci apa pun di berkas ini).
import sys
sys.path.insert(0, "backend")
from fastapi.testclient import TestClient
from web3 import Web3
import main
from main import w3

acc = w3.eth.accounts
A, HA, P, ATT = acc[0], acc[10], acc[11], acc[12]    # Authority, RS, pasien, PENYERANG (tak punya peran)
NIK = "3201234567890077"


def ok(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name, extra)
    if not cond:
        sys.exit(1)


def sign(a, msg):
    return w3.provider.make_request("personal_sign", [Web3.to_hex(text=msg), a])["result"]


def login(cl, a, signer=None):
    m = cl.get("/api/auth/nonce", params={"address": a}).json()
    sig = sign(signer or a, m["message"])
    return cl.post("/api/auth/login", json={"address": a, "nonce": m["nonce"], "signature": sig}), m, sig


def code(r):
    d = r.json().get("detail", {})
    return d.get("code") if isinstance(d, dict) else d


def tx(cl, url, body=None, **kw):
    r = cl.post(url, json=body, **kw) if body is not None else cl.post(url, **kw)
    ok("prepare " + url, r.status_code == 200, r.text[:110] if r.status_code != 200 else "")
    p = r.json()
    h = w3.eth.send_transaction({"from": p["from"], "to": p["to"], "data": p["data"]})
    w3.eth.wait_for_transaction_receipt(h)
    j = cl.post("/api/confirm", json={"txHash": Web3.to_hex(h)})
    ok("  confirm", j.status_code == 200, j.text[:110] if j.status_code != 200 else j.json()["label"])
    return j.json()


# ---- persiapan: pengguna sah (satu 'browser' dengan cookie sendiri) membuat data nyata
legit = TestClient(main.app)
for a in (A, HA, P):
    ok("login sah " + a[:8], login(legit, a)[0].status_code == 200)
hid = tx(legit, "/api/prepare/entity", dict(actor=A, wallet=HA, role="hospital", nama="RS Audit", nomorIzin="RS-S3", detail="Jl. S3"))["entityId"]
pid = tx(legit, "/api/prepare/patient", dict(actor=A, wallet=P, nama="Ani Rahasia", nik=NIK, tglLahir="2000-01-01",
         alamat="Cirebon", golDarah="O", noTelepon="081234567890"))["patientId"]
tx(legit, "/api/prepare/grant", dict(actor=P, target_id=hid))
form = dict(actor=HA, patient_id=pid, diagnosis="Hipertensi", hasil_lab="TD 150/95", resep_obat="Amlodipine", metadata="Rawat Jalan")
RID = tx(legit, "/api/prepare/record", data=form, files={"file": ("hasil.pdf", b"%PDF-1.4 rahasia", "application/pdf")})["recordId"]

# ---- S3 serangan lama: tahu alamat pasien (publik), tanpa MetaMask, tanpa tanda tangan
attacker = TestClient(main.app)
for url in (f"/api/records/{RID}", f"/api/records/{RID}/attachment", f"/api/patients/{pid}", "/api/records", "/api/patients", "/api/entities", "/api/family"):
    r = attacker.get(url, params={"actor": P})
    ok(f"penyerang tanpa login ditolak: GET {url}", r.status_code == 401 and code(r) == "NotAuthenticated", f"{r.status_code} {code(r)}")
r = attacker.post("/api/prepare/grant", json=dict(actor=P, target_id=hid))
ok("penyerang tak bisa menyiapkan transaksi atas nama pasien", r.status_code == 401 and code(r) == "NotAuthenticated")

# ---- penyerang mencoba login sebagai pasien dengan tanda tangan miliknya sendiri
r, _, _ = login(attacker, P, signer=ATT)
ok("tanda tangan akun lain ditolak (BadSignature)", r.status_code == 401 and code(r) == "BadSignature", f"{r.status_code} {code(r)}")
ok("tetap tak bisa membaca setelah percobaan itu", attacker.get(f"/api/records/{RID}", params={"actor": P}).status_code == 401)

# ---- nonce sekali pakai (tak bisa diputar ulang)
other = TestClient(main.app)
r1, m, sig = login(other, P)
ok("login sah berhasil", r1.status_code == 200)
r2 = attacker.post("/api/auth/login", json={"address": P, "nonce": m["nonce"], "signature": sig})
ok("pesan login yang sama tak bisa dipakai ulang", r2.status_code == 401 and code(r2) == "BadNonce", f"{r2.status_code} {code(r2)}")

# ---- pengguna sah tetap bisa; cookie pasien tidak otomatis berlaku untuk akun lain
d = legit.get(f"/api/records/{RID}", params={"actor": P})
ok("pasien sah membaca isi terdekripsi", d.status_code == 200 and d.json()["offchain"]["diagnosis"] == "Hipertensi")
ok("lampiran PDF terbuka untuk pasien sah", legit.get(f"/api/records/{RID}/attachment", params={"actor": P}).status_code == 200)
ok("cookie sah tak bisa dipakai bertindak sebagai akun yang belum login", legit.get(f"/api/records/{RID}", params={"actor": ATT}).status_code == 401)

# ---- cookie dipalsukan / dirusak
ck = legit.cookies.get("ehr_session")
bad = TestClient(main.app)
bad.cookies.set("ehr_session", ck[:-3] + ("aaa" if not ck.endswith("aaa") else "bbb"))
ok("cookie yang dirusak ditolak", bad.get(f"/api/records/{RID}", params={"actor": P}).status_code == 401)
forged = TestClient(main.app)
forged.cookies.set("ehr_session", main.make_session({P.lower(): 4102444800}).rsplit(".", 1)[0] + "." + "0" * 64)
ok("cookie berisi alamat pasien dengan tanda tangan palsu ditolak", forged.get(f"/api/records/{RID}", params={"actor": P}).status_code == 401)

# ---- cookie aman
rr, _, _ = login(TestClient(main.app), P)
sc = rr.headers.get("set-cookie", "").lower()
ok("cookie HttpOnly + SameSite=Strict", "httponly" in sc and "samesite=strict" in sc, sc[:90])

# ---- nama pasien tak bocor di endpoint publik
def names(cl):
    return {a["address"]: a["name"] for a in cl.get("/api/accounts").json()}
ok("publik: nama pasien disamarkan di /api/accounts", names(attacker)[P] == "Pasien", names(attacker)[P])
ok("pasien yang sudah login melihat namanya sendiri", names(legit)[P] == "Ani Rahasia", names(legit)[P])
for cl, who_ in ((attacker, "penyerang"), (legit, "pengguna sah")):
    ok(f"nama pasien tidak ada di /api/transactions ({who_})", "Ani Rahasia" not in cl.get("/api/transactions").text)
ok("nama pasien tidak ada di /api/network untuk penyerang", "Ani Rahasia" not in attacker.get("/api/network").text)

# ---- logout dan kedaluwarsa
legit.post("/api/auth/logout", json={"address": P})
ok("setelah logout akun pasien ditolak lagi", legit.get(f"/api/records/{RID}", params={"actor": P}).status_code == 401)
ok("akun lain di cookie yang sama tetap aktif", legit.get("/api/records", params={"actor": HA}).status_code == 200)
old_ttl = main.SESSION_TTL
main.SESSION_TTL = -5                                  # sesi langsung kedaluwarsa
ok("login dengan TTL negatif dibuat", login(legit, P)[0].status_code == 200)
main.SESSION_TTL = old_ttl
ok("sesi kedaluwarsa ditolak", legit.get(f"/api/records/{RID}", params={"actor": P}).status_code == 401)
print("SEMUA UJI AUDIT S3 LULUS")
