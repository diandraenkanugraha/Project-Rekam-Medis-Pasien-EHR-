"""
EHR Blockchain - Backend API (FastAPI + Web3.py)

Semua interaksi ke smart contract dilakukan DI SINI memakai Web3.py.
Frontend React hanya memanggil endpoint JSON di bawah ini.

Prinsip penting:
- Alamat kontrak dibaca dari deployment.json, ABI dari artifacts/ (hasil `npx hardhat compile`).
- Pembacaan data medis memakai akun pelaku sebagai msg.sender, jadi aturan akses KONTRAK tetap berlaku.
- createRecord dan updateRecordStatus di kontrak bersifat onlyAuthority (PoA): backend meneruskan
  form dokter lewat akun Authority, sedangkan kontrak tetap memeriksa dokter + izin pasiennya.
- Data sensitif dienkripsi (Fernet) dan disimpan off-chain di offchain_store/. Yang masuk blockchain: hash-nya.
"""
import base64
import contextvars
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import urllib.request
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from pathlib import Path

from cryptography.fernet import Fernet
from eth_account import Account
from eth_account.messages import encode_defunct
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from web3 import Web3

# ---------------------------------------------------------
# KONFIGURASI (mendukung Hardhat lokal maupun Sepolia via env)
# ---------------------------------------------------------
RPC_URL = os.environ.get("SEPOLIA_RPC_URL") or os.environ.get("RPC_URL") or "http://127.0.0.1:8545"
ENV_CONTRACT_ADDRESS = os.environ.get("CONTRACT_ADDRESS", "").strip()
ENV_DEPLOY_BLOCK = int(os.environ.get("DEPLOY_BLOCK", "0") or "0")
PROJECT_DIR = Path(__file__).resolve().parent.parent
DEPLOYMENT_PATH = PROJECT_DIR / "deployment.json"
ARTIFACT_PATH = PROJECT_DIR / "artifacts" / "contracts" / "EHR.sol" / "EHR.json"
BACKEND_ABI_PATH = PROJECT_DIR / "backend" / "EHR_abi.json"
STORE = Path(os.environ.get("EHR_STORE_DIR", str(PROJECT_DIR / "offchain_store")))
PROFILES = STORE / "profiles"
STORE.mkdir(parents=True, exist_ok=True)
PROFILES.mkdir(parents=True, exist_ok=True)

STATUS = ["ADDED", "DIAGNOSED", "TREATED", "DISCHARGED"]
ZERO32 = b"\x00" * 32
MAX_PDF = 5 * 1024 * 1024

ERR = {
    "NotOwner": "Hanya owner kontrak yang boleh melakukan ini.",
    "NotAuthority": "Validasi konsensus gagal: akun ini bukan authority.",
    "InvalidInput": "Input tidak valid. Periksa semua isian (NIK harus 16 karakter).",
    "InvalidAddress": "Alamat wallet tidak valid.",
    "WalletAlreadyUsed": "Wallet ini sudah dipakai oleh peran lain (satu wallet satu peran).",
    "PatientAlreadyRegistered": "Pasien sudah terdaftar.",
    "EntityAlreadyRegistered": "Dokter/RS sudah terdaftar.",
    "PatientNotFound": "Pasien tidak ditemukan.",
    "DoctorNotFound": "Dokter tidak ditemukan atau belum terverifikasi.",
    "EntityNotFound": "ID dokter/RS tidak valid.",
    "RecordNotFound": "Rekam medis tidak ditemukan.",
    "AccessDenied": "Akses ditolak: akun ini tidak punya hak akses ke data pasien.",
    "NotPatient": "Hanya pasien pemilik data yang boleh mengubah akses.",
    "InvalidTarget": "Target tidak valid (harus dokter atau rumah sakit).",
    "AccessAlreadyActive": "Akses sudah aktif.",
    "NoActiveAccess": "Tidak ada akses aktif untuk dicabut.",
    "InvalidStatusTransition": "Transisi status tidak valid. Urutannya harus maju satu langkah.",
    "NoHistory": "Belum ada riwayat rekam medis.",
    "NotMedicalStaff": "Hanya dokter atau RS terdaftar yang boleh mencatat rekam medis.",
    "InvalidHospital": "Dokter wajib dinaungi satu RS yang valid (RS tidak boleh punya RS induk).",
    "RequestAlreadyPending": "Permintaan akses sudah dikirim dan menunggu keputusan pasien.",
    "NoPendingRequest": "Tidak ada permintaan akses yang menunggu.",
    "ERC721InsufficientApproval": "Transfer ditolak: akun ini bukan pemilik NFT.",
    "ERC721NonexistentToken": "Token ID belum ada.",
}

# ---------------------------------------------------------
# SESI LOGIN (perbaikan audit S3): identitas pembaca dibuktikan dengan tanda tangan MetaMask
# ---------------------------------------------------------
# Alur: GET /api/auth/nonce -> pengguna menandatangani pesan (personal_sign, tanpa gas) -> POST /api/auth/login
# -> backend memverifikasi tanda tangan lalu menaruh cookie sesi HttpOnly + SameSite=Strict yang ditandatangani server
# (HMAC). Cookie berisi daftar alamat yang sudah membuktikan diri beserta masa berlakunya (1x tanda tangan per akun).
# JavaScript halaman tidak bisa membaca cookie ini, sehingga pencurian lewat XSS tidak bisa membawa sesi pergi.
SESSION_TTL = 8 * 3600                                   # detik; 8 jam
COOKIE_NAME = "ehr_session"
COOKIE_SECURE = os.environ.get("EHR_COOKIE_SECURE", "0") == "1"   # WAJIB "1" saat deploy (HTTPS)
AUTHED = contextvars.ContextVar("authed", default={})     # {alamat_huruf_kecil: waktu_kedaluwarsa}


def auth_key():
    """Kunci HMAC untuk menandatangani cookie sesi. Disimpan di offchain_store (di-ignore git)."""
    f = STORE / ".auth.key"
    if not f.exists():
        f.write_bytes(secrets.token_bytes(32))
    return f.read_bytes()


def _sig(payload):
    return hmac.new(auth_key(), payload, hashlib.sha256).hexdigest()


def make_session(addrs):
    p = base64.urlsafe_b64encode(json.dumps(addrs, sort_keys=True, separators=(",", ":")).encode()).decode()
    return p + "." + _sig(p.encode())


def read_session(value):
    """Cookie -> {alamat: exp} yang MASIH berlaku. Cookie rusak/dipalsukan -> {}."""
    try:
        p, sig = value.rsplit(".", 1)
        if not hmac.compare_digest(sig, _sig(p.encode())):
            return {}
        d = json.loads(base64.urlsafe_b64decode(p.encode()))
        now = time.time()
        return {str(a).lower(): int(e) for a, e in d.items() if isinstance(e, (int, float)) and e > now}
    except Exception:
        return {}


def authed(a):
    return AUTHED.get().get(str(a).lower(), 0) > time.time()


class SessionMiddleware:
    """ASGI murni: membaca cookie sesi tiap permintaan dan menaruh hasilnya di AUTHED untuk endpoint."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        raw = dict(scope["headers"]).get(b"cookie", b"").decode("latin-1")
        c = SimpleCookie()
        try:
            c.load(raw)
        except Exception:
            pass
        token = AUTHED.set(read_session(c[COOKIE_NAME].value) if COOKIE_NAME in c else {})
        try:
            await self.app(scope, receive, send)
        finally:
            AUTHED.reset(token)


w3 = Web3(Web3.HTTPProvider(RPC_URL, request_kwargs={"timeout": 15}))
app = FastAPI(title="EHR Blockchain API", version="1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(SessionMiddleware)


# ---------------------------------------------------------
# UTIL
# ---------------------------------------------------------
class ApiError(HTTPException):
    def __init__(self, message, code="ERROR", status=400):
        super().__init__(status_code=status, detail={"code": code, "message": message})


def hx(b):
    s = b.hex() if isinstance(b, (bytes, bytearray)) else str(b)
    return s if s.startswith("0x") else "0x" + s


def b32(s):
    try:
        v = bytes.fromhex(s[2:] if s.startswith("0x") else s)
    except Exception:
        raise ApiError("Format ID tidak valid (harus heksadesimal 32 byte).", "BadId")
    if len(v) != 32:
        raise ApiError("Format ID tidak valid (harus 32 byte).", "BadId")
    return v


_cache = {
    "sig": None, "contract": None, "selectors": {}, "fn_sel": {},
    "ev_topics": {}, "deploy_block": 0, "log_cursor": -1, "events": [],
}


def _canon(i):
    """Tipe kanonik parameter ABI (tuple diurai) untuk menghitung selector fungsi."""
    t = i["type"]
    if t.startswith("tuple"):
        return "(" + ",".join(_canon(x) for x in i["components"]) + ")" + t[5:]
    return t


def contract():
    """Muat kontrak dari env (CONTRACT_ADDRESS) atau deployment.json + ABI (artifacts/ atau backend/EHR_abi.json)."""
    if not w3.is_connected():
        raise ApiError("Tidak dapat terhubung ke node blockchain (RPC). Periksa RPC_URL atau Hardhat Node.",
                       "NoRpc", 503)
    dep = json.loads(DEPLOYMENT_PATH.read_text()) if DEPLOYMENT_PATH.exists() else {}
    raw_addr = ENV_CONTRACT_ADDRESS or dep.get("address", "")
    if not raw_addr:
        raise ApiError("Alamat kontrak belum dikonfigurasi (deployment.json atau CONTRACT_ADDRESS tidak ada).",
                       "NoDeployment", 503)
    abi_path = ARTIFACT_PATH if ARTIFACT_PATH.exists() else BACKEND_ABI_PATH
    if not abi_path.exists():
        raise ApiError("ABI smart contract tidak ditemukan. Jalankan compile atau sertakan backend/EHR_abi.json.",
                       "NoArtifact", 503)
    address = Web3.to_checksum_address(raw_addr)
    deploy_block = ENV_DEPLOY_BLOCK or int(dep.get("deployBlock") or 0)
    sig = (address, abi_path.stat().st_mtime, deploy_block)
    if _cache["sig"] != sig:
        abi = json.loads(abi_path.read_text())["abi"]
        sel, fsel, ev_topics = {}, {}, {}
        for it in abi:
            if it.get("type") == "error":
                s = it["name"] + "(" + ",".join(i["type"] for i in it["inputs"]) + ")"
                sel[Web3.keccak(text=s)[:4].hex().removeprefix("0x")] = it["name"]
            elif it.get("type") == "function":
                sg = it["name"] + "(" + ",".join(_canon(x) for x in it["inputs"]) + ")"
                fsel[Web3.keccak(text=sg)[:4].hex().removeprefix("0x")] = it["name"]
            elif it.get("type") == "event" and not it.get("anonymous"):
                sg = it["name"] + "(" + ",".join(_canon(x) for x in it["inputs"]) + ")"
                ev_topics[hx(Web3.keccak(text=sg)).lower()] = it["name"]
        _cache.update(
            sig=sig, contract=w3.eth.contract(address=address, abi=abi),
            selectors=sel, fn_sel=fsel, ev_topics=ev_topics,
            deploy_block=deploy_block, log_cursor=deploy_block - 1, events=[],
        )
    c = _cache["contract"]
    if w3.eth.get_code(c.address) in (b"", b"\x00"):
        raise ApiError("Tidak ada kontrak di alamat yang dikonfigurasi. Pastikan kontrak sudah di-deploy.",
                       "NoContract", 503)
    return c


def err_name(e):
    s = str(e)
    m = re.search(r"custom error\s+\\*['\"]?(\w+)", s)
    if m:
        return m.group(1)
    m = re.search(r"0x([0-9a-fA-F]{8})", s)
    return _cache["selectors"].get(m.group(1).lower()) if m else None


def explain(e):
    name = err_name(e)
    return name, ERR.get(name, f"Transaksi ditolak: {str(e)[:220]}")


def cipher():
    key = STORE / ".key"
    if not key.exists():
        key.write_bytes(Fernet.generate_key())
    return Fernet(key.read_bytes())


def hmac_key():
    """Kunci rahasia HMAC (32 byte) untuk hash NIK/profil yang dikirim ke kontrak. Disimpan di offchain_store (di-ignore git)."""
    key = STORE / ".hmac.key"
    if not key.exists():
        key.write_bytes(secrets.token_bytes(32))
    return key.read_bytes()


def nik_hash(nik):
    """HMAC-SHA256(kunci, NIK). Tidak bisa ditebak lewat brute force tanpa kunci, tetapi deterministik
    (NIK yang sama -> hash sama) sehingga kontrak tetap bisa menolak pendaftaran ganda."""
    return hmac.new(hmac_key(), nik.encode(), hashlib.sha256).digest()


def profile_hash(profile):
    """HMAC-SHA256 atas profil kanonik (JSON berurut). Penanda keutuhan profil off-chain."""
    return hmac.new(hmac_key(), json.dumps(profile, sort_keys=True).encode(), hashlib.sha256).digest()


def addr(a):
    """Validasi format alamat EVM (mendukung Hardhat lokal maupun wallet MetaMask di Sepolia)."""
    try:
        return Web3.to_checksum_address(a)
    except Exception:
        raise ApiError("Alamat wallet tidak valid.", "InvalidAddress")


def who(a):
    """Seperti addr(), tetapi alamat ini HARUS sudah membuktikan kepemilikan lewat tanda tangan (sesi login)."""
    x = addr(a)
    if not authed(x):
        raise ApiError("Belum masuk untuk akun ini. Tanda tangani pesan login di MetaMask.", "NotAuthenticated", 401)
    return x


def ts(t):
    return datetime.fromtimestamp(t).isoformat() if t else None


# ---------------------------------------------------------
# CACHE PER BLOK
# Hasil pembacaan kontrak (call) untuk satu blok selalu sama, jadi cukup dihitung sekali per blok.
# Begitu ada transaksi baru (hash blok terbaru berubah), cache otomatis tidak berlaku lagi.
# ---------------------------------------------------------
_memo = {}
_stamp = [0.0, None]


def memo(fn):
    def wrap(c, *args):
        now = time.time()
        if not _memo or _stamp[1] is None or now - _stamp[0] > 3.0:
            _stamp[1] = bytes(w3.eth.get_block("latest")["hash"])
            _stamp[0] = now
        stamp = _stamp[1]
        key = (fn.__name__, c.address, args)
        hit = _memo.get(key)
        if hit and hit[0] == stamp:
            return hit[1]
        val = fn(c, *args)
        if len(_memo) > 4000:
            _memo.clear()
        _memo[key] = (stamp, val)
        return val
    wrap.__name__ = fn.__name__
    return wrap


@memo
def has_access(c, target_id, patient_id):
    return c.functions.hasAccess(target_id, patient_id).call()


# ---------------------------------------------------------
# PROFIL PASIEN (off-chain, terenkripsi)
# Kontrak hanya menyimpan hash profil, jadi nama/alamat disimpan di sini.
# ---------------------------------------------------------
def save_profile(pid_hex, data):
    (PROFILES / (pid_hex[2:] + ".enc")).write_bytes(cipher().encrypt(json.dumps(data).encode()))


def load_profile(pid_hex):
    f = PROFILES / (pid_hex[2:] + ".enc")
    if not f.exists():
        return None
    try:
        return json.loads(cipher().decrypt(f.read_bytes()))
    except Exception:
        return None


# ---------------------------------------------------------
# PERAN & AKUN
# ---------------------------------------------------------
@memo
def entity_dict(c, eid):
    e = c.functions.getEntity(eid).call()
    hosp = hx(e[8]) if e[8] != ZERO32 else None
    return {"id": hx(e[0]), "wallet": e[1], "role": "doctor" if e[2] == 1 else "hospital",
            "nama": e[3], "nomorIzin": e[4], "detail": e[5], "verified": e[6],
            "hospitalId": hosp, "hospitalName": c.functions.getEntity(e[8]).call()[3] if hosp else None}


@memo
def role_info(c, a):
    base = {"address": a}
    if c.functions.isAuthority(a).call():
        return {**base, "role": "authority", "label": "Authority", "name": "Authority Node", "id": None}
    pid = c.functions.patientIdOf(a).call()
    if pid != ZERO32:
        prof = load_profile(hx(pid))
        return {**base, "role": "patient", "label": "Pasien", "name": (prof or {}).get("nama", "Pasien"), "id": hx(pid)}
    eid = c.functions.entityIdOf(a).call()
    if eid != ZERO32:
        e = entity_dict(c, eid)
        return {**base, "role": e["role"], "label": "Dokter" if e["role"] == "doctor" else "Rumah Sakit",
                "name": e["nama"], "id": e["id"], "hospitalId": e["hospitalId"], "hospitalName": e["hospitalName"]}
    if family_patients(c, a):
        return {**base, "role": "family", "label": "Keluarga", "name": "Keluarga", "id": None}
    return {**base, "role": "none", "label": "Belum terdaftar", "name": "Belum terdaftar", "id": None}


def public_role_info(c, a, reveal=None):
    """role_info untuk endpoint yang bisa dipanggil TANPA login: nama pasien disamarkan kecuali alamat itu sudah login
    di sesi ini. role_info di-cache per blok lintas sesi, jadi penyamaran sengaja dilakukan DI LUAR cache."""
    info = dict(role_info(c, a))
    if info["role"] == "patient" and not (authed(a) if reveal is None else reveal):
        info["name"] = "Pasien"
    return info


@memo
def family_patients(c, a):
    """Pasien yang MENUNJUK wallet ini sebagai keluarga (tautan aktif). Dibaca dengan wallet ini sebagai msg.sender."""
    out = []
    for _, pid in all_patients(c):
        link = c.functions.getFamilyLink(pid, a).call({"from": a})
        if link[0]:
            out.append((pid, link[2]))
    return out


def _local_accounts():
    try:
        if w3.eth.chain_id == 11155111:
            return []
        return [Web3.to_checksum_address(a) for a in w3.eth.accounts]
    except Exception:
        return []


_logs_w3 = None


def _fetch_blockscout_logs(address, frm, to):
    """Ambil log kontrak dari Blockscout Sepolia (mendukung range blok besar tanpa batas 10-blok RPC gratis)."""
    url = (
        f"https://eth-sepolia.blockscout.com/api"
        f"?module=logs&action=getLogs&fromBlock={frm}&toBlock={to}&address={address}"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "MediChain-EHR/1.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if payload.get("status") != "1":
        # status "0" dengan message "No records found" berarti memang belum ada log di rentang ini.
        if "no records" in str(payload.get("message", "")).lower():
            return []
        raise RuntimeError(f"Blockscout error: {payload.get('message')}")
    out = []
    for lg in payload.get("result") or []:
        out.append({
            "address": Web3.to_checksum_address(lg["address"]),
            "topics": [t for t in (lg.get("topics") or []) if t],
            "data": lg.get("data") or "0x",
            "blockNumber": int(lg["blockNumber"], 16) if isinstance(lg["blockNumber"], str) else int(lg["blockNumber"]),
            "transactionHash": lg["transactionHash"],
            "logIndex": int(lg["logIndex"], 16) if isinstance(lg.get("logIndex"), str) else int(lg.get("logIndex", 0)),
            "transactionIndex": int(lg["transactionIndex"], 16) if isinstance(lg.get("transactionIndex"), str) else int(lg.get("transactionIndex", 0)),
            "blockHash": "0x" + "00" * 32,
        })
    return out


def _fetch_logs(address, frm, to):
    """Ambil log kontrak; di Sepolia fallback ke Blockscout jika RPC utama membatasi range blok."""
    global _logs_w3
    try:
        return w3.eth.get_logs({"address": address, "fromBlock": frm, "toBlock": to})
    except Exception:
        if w3.eth.chain_id == 11155111:
            try:
                return _fetch_blockscout_logs(address, frm, to)
            except Exception:
                pass
            if _logs_w3 is None:
                _logs_w3 = Web3(Web3.HTTPProvider("https://ethereum-sepolia-rpc.publicnode.com", request_kwargs={"timeout": 15}))
            try:
                return _logs_w3.eth.get_logs({"address": address, "fromBlock": frm, "toBlock": to})
            except Exception:
                pass
        if to - frm > 200:
            raise ApiError("Gagal mengambil log event dari RPC Sepolia (rentang blok terlalu besar untuk fallback).", "NoRpc", 503)
        out = []
        for s in range(frm, to + 1, 10):
            out.extend(w3.eth.get_logs({"address": address, "fromBlock": s, "toBlock": min(s + 9, to)}))
        return out


def _sync_events(c):
    """Ambil log event kontrak secara inkremental (aman untuk batas range RPC gratis Sepolia)."""
    latest = w3.eth.block_number
    start = _cache["log_cursor"] + 1
    if start <= latest:
        ev_map = _cache["ev_topics"]
        chunk = 50000 if w3.eth.chain_id == 11155111 and (latest - start) > 10 else 5000
        for frm in range(start, latest + 1, chunk):
            to = min(frm + chunk - 1, latest)
            logs = _fetch_logs(c.address, frm, to)
            for lg in logs:
                t0 = hx(lg["topics"][0]).lower() if lg.get("topics") else ""
                name = ev_map.get(t0)
                if not name:
                    continue
                try:
                    ev = getattr(c.events, name)().process_log(lg)
                    _cache["events"].append({
                        "event": name,
                        "args": dict(ev["args"]),
                        "blockNumber": lg["blockNumber"],
                        "txHash": hx(lg["transactionHash"]),
                    })
                except Exception:
                    pass
            _cache["log_cursor"] = to
    return _cache["events"]


def _known_wallets(c, event_names=None):
    seen, out = set(), []
    def add(a):
        if not a:
            return
        try:
            x = Web3.to_checksum_address(a)
        except Exception:
            return
        if x not in seen:
            seen.add(x)
            out.append(x)

    if event_names is None:
        try:
            add(c.functions.owner().call())
        except Exception:
            pass
    for ev in _sync_events(c):
        if event_names and ev["event"] not in event_names:
            continue
        args = ev["args"]
        add(args.get("wallet") or args.get("authority"))
    for a in _local_accounts():
        add(a)
    return out


@memo
def all_patients(c):
    out = []
    for a in _known_wallets(c, {"PatientRegistered"}):
        pid = c.functions.patientIdOf(a).call()
        if pid != ZERO32:
            out.append((a, pid))
    return out


@memo
def all_entities(c):
    out = []
    for a in _known_wallets(c, {"EntityRegistered"}):
        eid = c.functions.entityIdOf(a).call()
        if eid != ZERO32:
            out.append(entity_dict(c, eid))
    return out


def rec_dict(c, r, names=None):
    names = names or {}
    return {
        "id": r[0], "patientId": hx(r[1]), "doctorId": hx(r[2]), "metadata": r[3], "dataHash": hx(r[4]),
        "offChainRef": r[5], "status": r[6], "statusLabel": STATUS[r[6]],
        "createdAt": ts(r[7]), "updatedAt": ts(r[8]),
        "patientName": names.get(hx(r[1])), "doctorName": names.get(hx(r[2])),
        "hospitalId": hx(r[9]), "hospitalName": names.get(hx(r[9])),
    }


@memo
def name_map(c):
    m = {}
    for a, pid in all_patients(c):
        m[hx(pid)] = (load_profile(hx(pid)) or {}).get("nama", "Pasien " + a[:6])
    for e in all_entities(c):
        m[e["id"]] = e["nama"]
    return m


@memo
def history_as(c, pid, caller):
    """getPatientHistory dengan caller sebagai msg.sender. Kosong -> []."""
    try:
        return c.functions.getPatientHistory(pid).call({"from": caller})
    except Exception as e:
        if err_name(e) == "NoHistory":
            return []
        raise


@memo
def visible_history(c, pid, caller):
    """Rekam medis pasien yang BOLEH dibaca caller (penuh, atau hanya yang dibuat di RS-nya). Tak boleh -> []."""
    try:
        return history_as(c, pid, caller)
    except Exception as e:
        if err_name(e) == "AccessDenied":
            return []
        raise


@memo
def aggregate_records(c):
    """Pembaca agregat (hanya untuk statistik): membaca riwayat tiap pasien memakai wallet pasien itu."""
    recs = []
    for a, pid in all_patients(c):
        recs += list(history_as(c, pid, a))
    return sorted(recs, key=lambda r: r[0])


@memo
def token_ids(c):
    """Token ID berurutan mulai 1: cek getRecordOwner sampai RecordNotFound (tanpa event)."""
    ids, i = [], 1
    while True:
        try:
            owner = c.functions.getRecordOwner(i).call()
        except Exception:
            break
        ids.append((i, owner))
        i += 1
    return ids


# ---------------------------------------------------------
# TRANSAKSI
# ---------------------------------------------------------
# ---------------------------------------------------------
# ENDPOINT: STATUS
# ---------------------------------------------------------
# ---------------------------------------------------------
# ENDPOINT: LOGIN BERTANDA TANGAN
# ---------------------------------------------------------
_nonces = {}      # nonce -> (alamat huruf kecil, kedaluwarsa, pesan). Sekali pakai. Cukup untuk 1 proses uvicorn.


def login_message(a, nonce, exp):
    waktu = datetime.fromtimestamp(exp, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    return ("MediChain EHR - masuk\n"
            f"Akun: {a}\n"
            "Menandatangani pesan ini hanya membuktikan kamu pemilik akun. Tidak ada biaya gas dan tidak ada transaksi.\n"
            f"Nonce: {nonce}\n"
            f"Berlaku sampai: {waktu} UTC")


@app.get("/api/auth/nonce")
def auth_nonce(address: str = Query(...)):
    a = addr(address)
    now = time.time()
    for k in [k for k, v in _nonces.items() if v[1] < now]:
        _nonces.pop(k, None)
    if len(_nonces) > 500:
        _nonces.clear()
    n = secrets.token_hex(16)
    exp = now + 300
    msg = login_message(a, n, exp)
    _nonces[n] = (a.lower(), exp, msg)
    return {"nonce": n, "message": msg}


class LoginIn(BaseModel):
    address: str
    nonce: str
    signature: str


def _set_session(response, addrs):
    response.set_cookie(COOKIE_NAME, make_session(addrs), max_age=SESSION_TTL, httponly=True,
                        samesite="strict", secure=COOKIE_SECURE, path="/")


@app.post("/api/auth/login")
def auth_login(p: LoginIn, response: Response):
    a = addr(p.address)
    rec = _nonces.pop(p.nonce, None)                    # sekali pakai: tak bisa diputar ulang
    if not rec or rec[0] != a.lower() or rec[1] < time.time():
        raise ApiError("Pesan login tidak valid atau sudah kedaluwarsa. Coba masuk lagi.", "BadNonce", 401)
    try:
        signer = Account.recover_message(encode_defunct(text=rec[2]), signature=p.signature)
    except Exception:
        raise ApiError("Tanda tangan tidak valid.", "BadSignature", 401)
    if signer.lower() != a.lower():
        raise ApiError("Tanda tangan bukan berasal dari akun ini.", "BadSignature", 401)
    sess = dict(AUTHED.get())
    sess[a.lower()] = int(time.time() + SESSION_TTL)
    _set_session(response, sess)
    return {"address": a, "expiresAt": sess[a.lower()], "authenticated": sess}


@app.get("/api/auth/session")
def auth_session():
    return {"authenticated": dict(AUTHED.get())}


class LogoutIn(BaseModel):
    address: str | None = None


@app.post("/api/auth/logout")
def auth_logout(p: LogoutIn, response: Response):
    sess = dict(AUTHED.get())
    if p.address:
        sess.pop(p.address.lower(), None)
    else:
        sess = {}
    if sess:
        _set_session(response, sess)
    else:
        response.delete_cookie(COOKIE_NAME, path="/")
    return {"authenticated": sess}


@app.get("/api/health")
def health():
    c = contract()
    is_local = "127.0.0.1" in RPC_URL or "localhost" in RPC_URL
    return {
        "rpc": "local" if is_local else "sepolia-rpc", "connected": True,
        "chainId": w3.eth.chain_id, "blockNumber": w3.eth.block_number,
        "contractAddress": c.address, "name": c.functions.name().call(), "symbol": c.functions.symbol().call(),
        "owner": c.functions.owner().call(), "consensus": "Proof of Authority",
    }


@memo
def _wallet_balances(c, a):
    return float(w3.from_wei(w3.eth.get_balance(a), "ether")), c.functions.balanceOf(a).call()


@app.get("/api/accounts")
def accounts():
    c = contract()
    out = []
    for a in _known_wallets(c):
        info = dict(public_role_info(c, a))
        info["balance"], info["nfts"] = _wallet_balances(c, a)
        out.append(info)
    return out


@app.get("/api/stats")
def stats():
    c = contract()
    pats, ents = all_patients(c), all_entities(c)
    recs = aggregate_records(c)
    by_status = [0, 0, 0, 0]
    by_doctor = {}
    names = name_map(c)
    for r in recs:
        by_status[r[6]] += 1
        n = names.get(hx(r[2]), "?")
        by_doctor[n] = by_doctor.get(n, 0) + 1
    active = sum(1 for _, pid in pats for e in ents if has_access(c, b32(e["id"]), pid))
    latest = w3.eth.block_number
    blocks = []
    for n in range(max(0, latest - 9), latest + 1):
        b = w3.eth.get_block(n)
        blocks.append({"number": n, "hash": hx(b["hash"]), "parentHash": hx(b["parentHash"]),
                       "txs": len(b["transactions"]), "timestamp": ts(b["timestamp"])})
    return {
        "patients": len(pats),
        "doctors": sum(1 for e in ents if e["role"] == "doctor"),
        "hospitals": sum(1 for e in ents if e["role"] == "hospital"),
        "records": len(recs), "activeAccess": active, "latestBlock": latest, "chainId": w3.eth.chain_id,
        "byStatus": [{"status": STATUS[i], "count": by_status[i]} for i in range(4)],
        "byDoctor": [{"name": k, "count": v} for k, v in by_doctor.items()],
        "blocks": blocks,
    }


@app.get("/api/network")
def network():
    """Node (peran) dan garis izin akses pasien -> dokter/RS, untuk visual jaringan 3D."""
    c = contract()
    nodes, pats, ents = [], all_patients(c), all_entities(c)
    for a in _known_wallets(c):
        info = public_role_info(c, a)
        if info["role"] != "none":
            nodes.append({"id": info["id"] or a, "address": a, "role": info["role"], "name": info["name"]})
    edges = [{"from": hx(pid), "to": e["id"]} for _, pid in pats for e in ents
             if has_access(c, b32(e["id"]), pid)]
    return {"nodes": nodes, "edges": edges}


@memo
def recent_txs(c, limit):
    """Transaksi ke kontrak dari log event (aman dan cepat di Hardhat maupun Sepolia)."""
    seen, items = set(), []
    for ev in reversed(_sync_events(c)):
        txh = ev["txHash"]
        if txh not in seen:
            seen.add(txh)
            items.append((txh, ev["blockNumber"], ev["event"]))
            if len(items) >= limit:
                break
    out, blk_ts = [], {}
    for txh, bn, ev_name in items:
        tx = w3.eth.get_transaction(txh)
        rc = w3.eth.get_transaction_receipt(txh)
        if bn not in blk_ts:
            blk_ts[bn] = ts(w3.eth.get_block(bn)["timestamp"])
        inp = bytes(tx["input"]).hex()
        method = "deploy" if tx["to"] is None else _cache["fn_sel"].get(inp[:8], EV_TO_FN.get(ev_name, ev_name))
        sender = Web3.to_checksum_address(tx["from"])
        out.append({
            "hash": txh, "block": bn, "method": method, "ok": rc.status == 1,
            "from": sender, "fromName": public_role_info(c, sender, reveal=False)["name"], "gasUsed": rc.gasUsed,
            "timestamp": blk_ts[bn],
        })
    return out


@app.get("/api/transactions")
def transactions(limit: int = 30):
    return recent_txs(contract(), max(1, min(limit, 100)))


# ---------------------------------------------------------
# ENDPOINT: PASIEN
# ---------------------------------------------------------
def can_see_patient(c, actor, pid):
    me = role_info(c, actor)
    if me["role"] == "authority":
        return True
    if me["role"] == "patient":
        return me["id"] == hx(pid)
    if me["role"] in ("doctor", "hospital"):
        return has_access(c, b32(me["id"]), pid) or len(visible_history(c, pid, actor)) > 0
    if me["role"] == "family":
        return any(p == pid for p, _ in family_patients(c, actor))
    return False


@app.get("/api/patients")
def patients(actor: str = Query(...)):
    c = contract()
    actor = who(actor)
    ents = all_entities(c)
    recs = aggregate_records(c)
    out = []
    for a, pid in all_patients(c):
        if not can_see_patient(c, actor, pid):
            continue
        prof = load_profile(hx(pid)) or {}
        out.append({
            "id": hx(pid), "wallet": a, "nama": prof.get("nama"), "golDarah": prof.get("golDarah"),
            "records": sum(1 for r in recs if r[1] == pid),
            "nfts": c.functions.balanceOf(a).call(),
            "accessCount": sum(1 for e in ents if has_access(c, b32(e["id"]), pid)),
        })
    return out


@app.get("/api/patients/{patient_id}")
def patient_detail(patient_id: str, actor: str = Query(...)):
    c = contract()
    actor = who(actor)
    pid = b32(patient_id)
    wallet = next((a for a, p in all_patients(c) if p == pid), None)
    if wallet is None:
        raise ApiError(ERR["PatientNotFound"], "PatientNotFound", 404)
    if not can_see_patient(c, actor, pid):
        raise ApiError(ERR["AccessDenied"], "AccessDenied", 403)
    me = role_info(c, actor)
    names = name_map(c)
    try:
        hist = [rec_dict(c, r, names) for r in history_as(c, pid, actor)]
        locked = False
    except Exception as e:
        hist, locked = [], err_name(e) == "AccessDenied"
        if not locked:
            raise
    return {
        "id": patient_id, "wallet": wallet, "profile": load_profile(patient_id),
        "nfts": c.functions.balanceOf(wallet).call(),
        "access": [{**e, "active": has_access(c, b32(e["id"]), pid)} for e in all_entities(c)],
        "records": hist, "recordsLocked": locked, "viewerRole": me["role"],
    }


class PatientIn(BaseModel):
    actor: str
    wallet: str
    nama: str
    nik: str
    tglLahir: str
    alamat: str
    golDarah: str
    noTelepon: str





# ---------------------------------------------------------
# ENDPOINT: DOKTER / RS
# ---------------------------------------------------------
@app.get("/api/entities")
def entities(actor: str = Query(...)):
    c = contract()
    actor = who(actor)
    me = role_info(c, actor)
    out = []
    for e in all_entities(c):
        row = dict(e)
        if me["role"] == "patient":
            row["accessActive"] = has_access(c, b32(e["id"]), b32(me["id"]))
        out.append(row)
    return out


class EntityIn(BaseModel):
    actor: str
    wallet: str
    role: str          # "doctor" | "hospital"
    nama: str
    nomorIzin: str
    detail: str
    hospital_id: str = ""    # wajib untuk dokter: RS yang menaungi





# ---------------------------------------------------------
# ENDPOINT: REKAM MEDIS
# ---------------------------------------------------------
@app.get("/api/records")
def records(actor: str = Query(...)):
    c = contract()
    actor = who(actor)
    me = role_info(c, actor)
    names = name_map(c)
    if me["role"] == "authority":
        # Authority TIDAK boleh membaca isi (aturan kontrak): hanya info publik NFT.
        out = []
        for i, owner in token_ids(c):
            out.append({"id": i, "owner": owner, "metadata": c.functions.tokenURI(i).call(), "locked": True})
        return {"locked": True, "records": out}
    recs = []
    if me["role"] == "patient":
        recs = list(history_as(c, b32(me["id"]), actor))
    elif me["role"] in ("doctor", "hospital"):
        for _, pid in all_patients(c):
            recs += list(visible_history(c, pid, actor))
    elif me["role"] == "family":
        for pid, _ in family_patients(c, actor):
            recs += list(visible_history(c, pid, actor))
    out = []
    for r in sorted(recs, key=lambda r: r[0]):
        d = rec_dict(c, r, names)
        d["owner"] = c.functions.getRecordOwner(r[0]).call()
        out.append(d)
    return {"locked": False, "records": out}


@app.get("/api/records/{record_id}")
def record_detail(record_id: int, actor: str = Query(...)):
    c = contract()
    actor = who(actor)
    try:
        rec = c.functions.getRecord(record_id).call({"from": actor})
        hist = c.functions.getStatusHistory(record_id).call({"from": actor})
        owner = c.functions.getRecordOwner(record_id).call()
    except Exception as e:
        name, msg = explain(e)
        raise ApiError(msg, name or "ReadFailed", 403 if name == "AccessDenied" else 404 if name == "RecordNotFound" else 400)
    names = name_map(c)
    d = rec_dict(c, rec, names)
    d["owner"] = owner
    d["tokenURI"] = c.functions.tokenURI(record_id).call()
    d["history"] = [{"from": STATUS[h[0]], "to": STATUS[h[1]], "doctorName": names.get(hx(h[2])),
                     "timestamp": ts(h[3])} for h in hist]
    f = STORE / rec[5].replace("local://", "")
    d["offchain"] = None
    if not f.exists():
        d["integrity"] = None
        d["offchainNote"] = "File terenkripsi tidak ada di offchain_store pada komputer ini."
    else:
        raw = f.read_bytes()
        ok = c.functions.verifyRecordIntegrity(record_id, Web3.keccak(raw)).call({"from": actor})
        d["integrity"] = bool(ok)
        if ok:
            data = json.loads(cipher().decrypt(raw))
            d["offchain"] = {"diagnosis": data["diagnosis"], "hasilLab": data["hasil_lab"],
                             "resepObat": data["resep_obat"], "lampiran": data.get("lampiran")}
    return d


@app.get("/api/records/{record_id}/attachment")
def record_attachment(record_id: int, actor: str = Query(...)):
    c = contract()
    actor = who(actor)
    try:
        rec = c.functions.getRecord(record_id).call({"from": actor})
    except Exception as e:
        name, msg = explain(e)
        raise ApiError(msg, name or "ReadFailed", 403)
    f = STORE / rec[5].replace("local://", "")
    if not f.exists():
        raise ApiError("File terenkripsi tidak ditemukan.", "NoFile", 404)
    data = json.loads(cipher().decrypt(f.read_bytes()))
    att = data.get("lampiran")
    if not att:
        raise ApiError("Rekam medis ini tidak punya lampiran.", "NoAttachment", 404)
    pdf = cipher().decrypt((STORE / att["file"]).read_bytes())
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{att["nama"]}"'})


class StatusIn(BaseModel):
    actor: str
    new_status: int
    doctor_id: str = ""





class TransferIn(BaseModel):
    actor: str
    to: str





# ---------------------------------------------------------
# ENDPOINT: HAK AKSES (dipanggil langsung oleh wallet pasien)
# ---------------------------------------------------------
class AccessIn(BaseModel):
    actor: str
    target_id: str


# ---------------------------------------------------------
# TRANSAKSI YANG DITANDATANGANI DI METAMASK (prepare -> MetaMask -> confirm)
# Backend TIDAK menandatangani apa pun di sini. Alurnya:
#   1) /api/prepare/*  : validasi + simulasi ke kontrak, lalu kembalikan {to, data} untuk MetaMask
#   2) browser         : eth_sendTransaction -> popup MetaMask -> pemilik akun menandatangani
#   3) /api/confirm    : baca receipt dari blockchain, susun hasil, simpan profil off-chain
# ---------------------------------------------------------
_pending = {}      # keccak(calldata) -> profil pasien yang menunggu transaksinya terkonfirmasi
_pending_files = {}  # keccak(calldata) -> berkas rekam medis yang menunggu transaksinya terkonfirmasi

FN_LABEL = {"registerPatient": "Pasien terdaftar", "grantAccess": "Akses diberikan",
            "revokeAccess": "Akses dicabut", "createRecord": "Rekam medis dibuat dan NFT dicetak",
            "grantFamily": "Keluarga ditunjuk", "requestFamilyAccess": "Permintaan akses keluarga terkirim",
            "approveFamilyRequest": "Permintaan keluarga disetujui", "rejectFamilyRequest": "Permintaan keluarga ditolak",
            "revokeFamily": "Akses keluarga dicabut"}

EV_TO_FN = {
    "PatientRegistered": "registerPatient",
    "EntityRegistered": "registerEntity",
    "RecordCreated": "createRecord",
    "RecordStatusUpdated": "updateRecordStatus",
    "AccessGranted": "grantAccess",
    "AccessRevoked": "revokeAccess",
    "FamilyGranted": "grantFamily",
    "FamilyRequested": "requestFamilyAccess",
    "FamilyRequestRejected": "rejectFamilyRequest",
    "FamilyRevoked": "revokeFamily",
    "Transfer": "transferFrom",
}


def _receipt_event(c, rc):
    """Ambil event utama kontrak EHR dari receipt (mendukung transaksi langsung maupun EIP-7702 Smart Account)."""
    ev_map = _cache["ev_topics"]
    picked = None
    for lg in rc.get("logs", []):
        if Web3.to_checksum_address(lg["address"]) != c.address:
            continue
        t0 = hx(lg["topics"][0]).lower() if lg.get("topics") else ""
        name = ev_map.get(t0)
        if not name:
            continue
        try:
            decoded = getattr(c.events, name)().process_log(lg)
            item = {"event": name, "args": dict(decoded["args"])}
            if name != "Transfer":
                return item
            picked = picked or item
        except Exception:
            pass
    return picked


def _prepare(c, fn, actor, label, profile=None):
    try:
        fn.call({"from": actor})          # simulasi: kontrak menolak -> batal SEBELUM popup MetaMask muncul
    except ApiError:
        raise
    except Exception as e:
        name, msg = explain(e)
        raise ApiError(msg, name or "TxFailed")
    data = fn._encode_transaction_data()
    if profile is not None:
        _pending[bytes(Web3.keccak(hexstr=data)).hex()] = profile
    return {"to": c.address, "from": actor, "data": data, "label": label}


@app.post("/api/prepare/patient")
def prepare_patient(p: PatientIn):
    c = contract()
    actor, wallet = who(p.actor), addr(p.wallet)
    if not re.fullmatch(r"\d{16}", p.nik):
        raise ApiError("NIK harus tepat 16 digit angka.", "InvalidInput")
    for k, v in (("Nama", p.nama), ("Tanggal lahir", p.tglLahir), ("Alamat", p.alamat), ("Golongan darah", p.golDarah)):
        if not v.strip():
            raise ApiError(f"{k} wajib diisi.", "InvalidInput")
    if not re.fullmatch(r"[0-9+]{8,16}", p.noTelepon):
        raise ApiError("No. telepon harus 8-16 digit.", "InvalidInput")
    profile = {"nama": p.nama, "tglLahir": p.tglLahir, "alamat": p.alamat, "golDarah": p.golDarah,
               "noTelepon": p.noTelepon, "nikMasked": p.nik[:4] + "********" + p.nik[-4:]}
    # PERBAIKAN AUDIT F1: ke kontrak hanya dikirim HASH berkunci; data pribadi mentah tidak pernah masuk calldata.
    fn = c.functions.registerPatient(wallet, nik_hash(p.nik), profile_hash(profile))
    _pending[("patient", wallet.lower())] = profile
    return _prepare(c, fn, actor, "Registrasi pasien", profile)


@app.post("/api/prepare/entity")
def prepare_entity(p: EntityIn):
    c = contract()
    actor, wallet = who(p.actor), addr(p.wallet)
    if p.role not in ("doctor", "hospital"):
        raise ApiError("Peran harus doctor atau hospital.", "InvalidInput")
    for k, v in (("Nama", p.nama), ("Nomor izin", p.nomorIzin), ("Spesialisasi/alamat", p.detail)):
        if not v.strip():
            raise ApiError(f"{k} wajib diisi.", "InvalidInput")
    if p.role == "doctor" and not p.hospital_id:
        raise ApiError("Dokter harus memilih RS yang menaungi.", "InvalidHospital")
    hosp = b32(p.hospital_id) if p.role == "doctor" else ZERO32
    fn = c.functions.registerEntity(wallet, p.nama, p.nomorIzin, p.detail, 1 if p.role == "doctor" else 2, hosp)
    return _prepare(c, fn, actor, "Registrasi dokter" if p.role == "doctor" else "Registrasi rumah sakit")


def _prepare_access(p, grant):
    c = contract()
    actor = who(p.actor)
    me = role_info(c, actor)
    if me["role"] != "patient":
        raise ApiError(ERR["NotPatient"], "NotPatient", 403)
    fn = c.functions.grantAccess if grant else c.functions.revokeAccess
    return _prepare(c, fn(b32(me["id"]), b32(p.target_id)), actor, "Beri akses" if grant else "Cabut akses")


@app.post("/api/prepare/grant")
def prepare_grant(p: AccessIn):
    return _prepare_access(p, True)


@app.post("/api/prepare/revoke")
def prepare_revoke(p: AccessIn):
    return _prepare_access(p, False)


class ConfirmIn(BaseModel):
    txHash: str


@app.post("/api/confirm")
def confirm(p: ConfirmIn):
    c = contract()
    try:
        tx = w3.eth.get_transaction(p.txHash)
        rc = w3.eth.wait_for_transaction_receipt(p.txHash, timeout=30)
    except Exception:
        raise ApiError("Transaksi tidak ditemukan di blockchain.", "TxNotFound")
    is_direct = tx["to"] is not None and Web3.to_checksum_address(tx["to"]) == c.address
    ev = _receipt_event(c, rc)
    if not is_direct and ev is None:
        raise ApiError("Transaksi ini bukan untuk kontrak EHR.", "TxNotFound")
    if rc.status != 1:
        raise ApiError("Transaksi gagal di blockchain.", "TxFailed")

    sender = Web3.to_checksum_address(tx["from"])
    raw = bytes(tx["input"])
    if is_direct:
        fname = _cache["fn_sel"].get(raw[:4].hex(), "")
        _, params = c.decode_function_input(tx["input"])
    else:
        fname = EV_TO_FN.get(ev["event"], "")
        params = dict(ev["args"])
    blk = w3.eth.get_block(rc.blockNumber)
    out = {
        "ok": True, "label": FN_LABEL.get(fname, "Transaksi"), "txHash": hx(Web3.to_bytes(hexstr=p.txHash)),
        "blockNumber": rc.blockNumber, "blockHash": hx(blk["hash"]), "gasUsed": rc.gasUsed, "from": sender,
        "to": c.address, "timestamp": ts(blk["timestamp"]),
        "steps": ["Input diterima", "Validasi kontrak lolos", "Ditandatangani di MetaMask",
                  f"Blok #{rc.blockNumber} ditambahkan", "Selesai"],
    }
    if fname == "registerPatient":
        w = params.get("_wallet") or params.get("wallet")
        pid = hx(ev["args"]["patientId"]) if ev and "patientId" in ev["args"] else hx(c.functions.patientIdOf(w).call())
        prof = _pending.pop(bytes(Web3.keccak(raw)).hex(), None)
        if w:
            prof = _pending.pop(("patient", str(w).lower()), None) or prof
        if prof:
            save_profile(pid, prof)
        _memo.clear()
        out["patientId"] = pid
    elif fname == "registerEntity":
        w = params.get("_wallet") or params.get("wallet")
        eid = hx(ev["args"]["entityId"]) if ev and "entityId" in ev["args"] else hx(c.functions.entityIdOf(w).call())
        role_val = params.get("_role") if "_role" in params else params.get("role", 0)
        out["entityId"] = eid
        out["label"] = "Dokter terdaftar" if int(role_val) == 1 else "Rumah sakit terdaftar"
    elif fname == "createRecord":
        rid = ev["args"]["recordId"] if ev and "recordId" in ev["args"] else c.events.RecordCreated().process_receipt(rc)[0]["args"]["recordId"]
        dhash = hx(params["_dataHash"]) if "_dataHash" in params else hx(c.functions.getRecord(rid).call({"from": sender})[4])
        out["recordId"] = rid
        out["dataHash"] = dhash
        pend = _pending_files.pop(bytes(Web3.keccak(raw)).hex(), None)
        pend = _pending_files.pop(("record", dhash.lower()), None) or pend
        if pend:
            out["attachment"] = pend["attachment"]
    elif fname == "updateRecordStatus":
        rid = params.get("_recordId") if "_recordId" in params else params.get("recordId")
        st = params.get("_newStatus") if "_newStatus" in params else params.get("newStatus")
        out["label"] = f"Status menjadi {STATUS[int(st)]}"
        out["recordId"] = rid
        _memo.clear()
    elif fname == "transferFrom":
        tid = params.get("tokenId") or params.get("_tokenId")
        out["label"] = f"NFT #{tid} dipindahkan"
        out["recordId"] = tid
        _memo.clear()
    return out


class TransferPrepIn(BaseModel):
    actor: str
    record_id: int
    to: str


@app.post("/api/prepare/transfer")
def prepare_transfer(p: TransferPrepIn):
    c = contract()
    actor, to = who(p.actor), addr(p.to)
    return _prepare(c, c.functions.transferFrom(actor, to, p.record_id), actor, f"Transfer NFT #{p.record_id}")


def _need_staff(c, actor):
    me = role_info(c, actor)
    if me["role"] not in ("doctor", "hospital"):
        raise ApiError(ERR["NotMedicalStaff"], "NotMedicalStaff", 403)
    return me


@app.post("/api/prepare/record")
async def prepare_record(
    actor: str = Form(...), patient_id: str = Form(...),
    diagnosis: str = Form(...), hasil_lab: str = Form(...), resep_obat: str = Form(...),
    metadata: str = Form(...), file: UploadFile | None = File(None),
):
    """Dokter/RS menandatangani createRecord SENDIRI di MetaMask. Backend hanya mengenkripsi data & menyiapkan transaksi."""
    c = contract()
    actor = who(actor)
    _need_staff(c, actor)
    for k, v in (("Diagnosis", diagnosis), ("Hasil lab", hasil_lab), ("Resep obat", resep_obat), ("Metadata", metadata)):
        if not v.strip():
            raise ApiError(f"{k} wajib diisi.", "InvalidInput")
    if len(metadata) > 80:
        raise ApiError("Metadata maksimal 80 karakter (metadata ini publik, jangan isi data sensitif).", "InvalidInput")
    pid = b32(patient_id)

    payload = {"diagnosis": diagnosis, "hasil_lab": hasil_lab, "resep_obat": resep_obat}
    att_path, att_bytes = None, None
    if file is not None and file.filename:
        pdf = await file.read()
        if not pdf.startswith(b"%PDF"):
            raise ApiError("Lampiran harus berupa file PDF.", "InvalidInput")
        if len(pdf) > MAX_PDF:
            raise ApiError("Ukuran PDF maksimal 5 MB.", "InvalidInput")
        sha = hashlib.sha256(pdf).hexdigest()
        att_path, att_bytes = STORE / f"{sha}.pdf.enc", cipher().encrypt(pdf)
        payload["lampiran"] = {"nama": Path(file.filename).name, "sha256": sha, "size": len(pdf), "file": att_path.name}

    enc = cipher().encrypt(json.dumps(payload).encode())
    dh = Web3.keccak(enc)
    ref = "local://" + hx(dh)[2:] + ".enc"
    # Simulasi sebagai pemanggil sebenarnya: kontrak menolak (tanpa izin, bukan dokter) -> batal sebelum popup MetaMask
    prep = _prepare(c, c.functions.createRecord(pid, dh, ref, metadata), actor, "Catat rekam medis")
    files = [STORE / (hx(dh)[2:] + ".enc")]
    files[0].write_bytes(enc)
    if att_path:
        att_path.write_bytes(att_bytes)
        files.append(att_path)
    pending_info = {"files": files, "attachment": payload.get("lampiran")}
    _pending_files[bytes(Web3.keccak(hexstr=prep["data"])).hex()] = pending_info
    _pending_files[("record", hx(dh).lower())] = pending_info
    return {**prep, "dataHash": hx(dh), "attachment": payload.get("lampiran")}


class StatusIn(BaseModel):
    actor: str
    record_id: int
    new_status: int


@app.post("/api/prepare/status")
def prepare_status(p: StatusIn):
    c = contract()
    actor = who(p.actor)
    _need_staff(c, actor)
    if p.new_status not in (1, 2, 3):
        raise ApiError("Status baru harus DIAGNOSED, TREATED, atau DISCHARGED.", "InvalidInput")
    return _prepare(c, c.functions.updateRecordStatus(p.record_id, p.new_status), actor, f"Status menjadi {STATUS[p.new_status]}")


# ---------------------------------------------------------
# KELUARGA (hanya baca). Semua ditandatangani pasien di MetaMask, kecuali permintaan (oleh calon keluarga).
# ---------------------------------------------------------
class FamilyGrantIn(BaseModel):
    actor: str
    wallet: str
    relasi: str


class FamilyRequestIn(BaseModel):
    actor: str
    patient_wallet: str
    relasi: str


class FamilyWalletIn(BaseModel):
    actor: str
    wallet: str


@app.post("/api/prepare/family/grant")
def prepare_family_grant(p: FamilyGrantIn):
    c = contract()
    actor, wallet = who(p.actor), addr(p.wallet)
    return _prepare(c, c.functions.grantFamily(wallet, p.relasi.strip()), actor, "Tunjuk keluarga")


@app.post("/api/prepare/family/request")
def prepare_family_request(p: FamilyRequestIn):
    c = contract()
    actor, pw = who(p.actor), addr(p.patient_wallet)
    pid = c.functions.patientIdOf(pw).call()
    if pid == ZERO32:
        raise ApiError(ERR["PatientNotFound"], "PatientNotFound", 404)
    return _prepare(c, c.functions.requestFamilyAccess(pid, p.relasi.strip()), actor, "Minta akses keluarga")


def _family_wallet_tx(p, fname, label):
    c = contract()
    actor, wallet = who(p.actor), addr(p.wallet)
    return _prepare(c, getattr(c.functions, fname)(wallet), actor, label)


@app.post("/api/prepare/family/approve")
def prepare_family_approve(p: FamilyWalletIn):
    return _family_wallet_tx(p, "approveFamilyRequest", "Setujui permintaan keluarga")


@app.post("/api/prepare/family/reject")
def prepare_family_reject(p: FamilyWalletIn):
    return _family_wallet_tx(p, "rejectFamilyRequest", "Tolak permintaan keluarga")


@app.post("/api/prepare/family/revoke")
def prepare_family_revoke(p: FamilyWalletIn):
    return _family_wallet_tx(p, "revokeFamily", "Cabut akses keluarga")


@app.get("/api/family")
def family(actor: str = Query(...)):
    """Pasien: daftar tautan keluarga (aktif & menunggu). Lainnya: tautan yang menunjuk wallet ini."""
    c = contract()
    actor = who(actor)
    me = role_info(c, actor)
    links = []
    if me["role"] == "patient":
        pid = b32(me["id"])
        for a in _known_wallets(c, {"FamilyGranted", "FamilyRequested"}):
            if a == actor:
                continue
            l = c.functions.getFamilyLink(pid, a).call({"from": actor})
            if l[0] or l[1]:
                links.append({"wallet": a, "relasi": l[2], "active": l[0], "pending": l[1], "updatedAt": ts(l[3])})
    else:
        for a, pid in all_patients(c):
            l = c.functions.getFamilyLink(pid, actor).call({"from": actor})
            if l[0] or l[1]:
                links.append({"patientId": hx(pid), "patientWallet": a,
                              "patientName": (load_profile(hx(pid)) or {}).get("nama"),
                              "relasi": l[2], "active": l[0], "pending": l[1], "updatedAt": ts(l[3])})
    return {"role": me["role"], "links": links}


# ---------------------------------------------------------
# ENDPOINT: VERIFIKASI PUBLIK (tujuan QR Code)
# Hanya menjawab: token ada atau tidak, pemilik NFT, metadata publik, dan apakah
# file off-chain masih cocok dengan hash di blockchain. Isi medis TIDAK ikut keluar.
# ---------------------------------------------------------
@app.get("/api/verify/{record_id}")
def verify(record_id: int):
    c = contract()
    try:
        owner = c.functions.getRecordOwner(record_id).call()
    except Exception:
        return {"exists": False, "recordId": record_id}
    integrity = None
    for a, pid in all_patients(c):                       # pembaca agregat: hanya untuk boolean hasil cek
        for r in history_as(c, pid, a):
            if r[0] == record_id:
                f = STORE / r[5].replace("local://", "")
                if f.exists():
                    integrity = bool(c.functions.verifyRecordIntegrity(record_id, Web3.keccak(f.read_bytes()))
                                     .call({"from": a}))
    return {"exists": True, "recordId": record_id, "owner": owner,
            "metadata": c.functions.tokenURI(record_id).call(), "integrity": integrity,
            "contractAddress": c.address, "chainId": w3.eth.chain_id}


# ---------------------------------------------------------
# FRONTEND STATIC BUILD (mode 1-server online: FastAPI menyajikan frontend/dist)
# ---------------------------------------------------------
DIST_DIR = PROJECT_DIR / "frontend" / "dist"
if (DIST_DIR / "index.html").is_file():
    if (DIST_DIR / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=str(DIST_DIR / "assets")), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa(full_path: str):
        if full_path.startswith("api/") or full_path == "api":
            raise HTTPException(status_code=404, detail={"code": "NotFound", "message": "Endpoint tidak ditemukan."})
        target = (DIST_DIR / full_path).resolve()
        if full_path and target.is_file() and str(target).startswith(str(DIST_DIR.resolve())):
            return FileResponse(target)
        return FileResponse(DIST_DIR / "index.html")
