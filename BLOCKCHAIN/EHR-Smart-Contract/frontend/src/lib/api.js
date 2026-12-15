import * as wallet from './wallet'

// Klien API: semua data berasal dari backend FastAPI (Web3.py) -> smart contract.
export class ApiError extends Error {
  constructor(message, code, status) { super(message); this.code = code; this.status = status }
}

async function j(url, opts) {
  let r
  try { r = await fetch(url, opts) }
  catch { throw new ApiError('Backend tidak dapat dihubungi. Pastikan uvicorn berjalan di port 8000.', 'NoBackend', 0) }
  const data = await r.json().catch(() => null)
  if (!r.ok) {
    const d = data?.detail
    const msg = typeof d === 'string' ? d : d?.message || (Array.isArray(d) ? d.map(x => x.msg).join('; ') : 'Permintaan gagal.')
    // Sesi login habis / belum ada: beri tahu aplikasi supaya menampilkan layar "Masuk dengan MetaMask".
    if (r.status === 401 && d?.code === 'NotAuthenticated') window.dispatchEvent(new Event('ehr:unauth'))
    throw new ApiError(msg, d?.code, r.status)
  }
  return data
}
const post = (url, body) => j(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
// Semua pemanggilan MetaMask lewat sini: pesan error ramah + fokus dikembalikan ke halaman sesudahnya.
async function walletCall(fn) {
  try { return await fn() }
  catch (e) { throw new ApiError(wallet.friendlyError(e), e?.code === 4001 ? 'UserRejected' : 'WalletError', 0) }
  finally { wallet.refocus() }
}
// Transaksi bertanda tangan MetaMask: backend menyiapkan -> MetaMask menandatangani (popup) -> backend mengonfirmasi.
async function signed(kind, body, url = `/api/prepare/${kind}`) {
  const prep = await post(url, body)
  const hash = await walletCall(() => wallet.sendTransaction({ from: prep.from, to: prep.to, data: prep.data }))
  const rc = await wallet.waitReceipt(hash).catch(e => { throw new ApiError(e.message, 'TxPending', 0) })
  if (rc.status === '0x0') throw new ApiError('Transaksi gagal di blockchain.', 'TxFailed', 0)
  return post('/api/confirm', { txHash: hash })
}
// Sama seperti signed(), tetapi untuk form multipart (rekam medis + PDF).
async function signedForm(url, formData) {
  const prep = await j(url, { method: 'POST', body: formData })
  const hash = await walletCall(() => wallet.sendTransaction({ from: prep.from, to: prep.to, data: prep.data }))
  const rc = await wallet.waitReceipt(hash).catch(e => { throw new ApiError(e.message, 'TxPending', 0) })
  if (rc.status === '0x0') throw new ApiError('Transaksi gagal di blockchain.', 'TxFailed', 0)
  return post('/api/confirm', { txHash: hash })
}
const q = (actor) => `?actor=${encodeURIComponent(actor)}`

export const api = {
  // Login bertanda tangan (perbaikan audit S3). Sesi disimpan server sebagai cookie HttpOnly: JavaScript tidak memegang token.
  authNonce: (address) => j(`/api/auth/nonce?address=${encodeURIComponent(address)}`),
  authLogin: (b) => post('/api/auth/login', b),
  session: () => j('/api/auth/session'),
  logout: (address) => post('/api/auth/logout', address ? { address } : {}),
  health: () => j('/api/health'),
  accounts: () => j('/api/accounts'),
  stats: () => j('/api/stats'),
  network: () => j('/api/network'),
  transactions: (limit = 30) => j(`/api/transactions?limit=${limit}`),
  patients: (actor) => j('/api/patients' + q(actor)),
  patient: (id, actor) => j(`/api/patients/${id}` + q(actor)),
  entities: (actor) => j('/api/entities' + q(actor)),
  records: (actor) => j('/api/records' + q(actor)),
  record: (id, actor) => j(`/api/records/${id}` + q(actor)),
  verify: (id) => j(`/api/verify/${id}`),
  registerPatient: (b) => signed('patient', b),
  registerEntity: (b) => signed('entity', b),
  createRecord: (formData) => signedForm('/api/prepare/record', formData),
  updateStatus: (id, b) => signed('status', { actor: b.actor, record_id: id, new_status: b.new_status }),
  family: (actor) => j('/api/family' + q(actor)),
  familyGrant: (b) => signed('family/grant', b),
  familyRequest: (b) => signed('family/request', b),
  familyApprove: (b) => signed('family/approve', b),
  familyReject: (b) => signed('family/reject', b),
  familyRevoke: (b) => signed('family/revoke', b),
  transfer: (id, b) => signed('transfer', { actor: b.actor, record_id: id, to: b.to }),
  grant: (b) => signed('grant', b),
  revoke: (b) => signed('revoke', b),
}
