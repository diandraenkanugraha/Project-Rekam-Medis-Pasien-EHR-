// Pembungkus MetaMask (window.ethereum). Semua fungsi di sini hanya bicara ke MetaMask.
export const HARDHAT = {
  chainId: '0x7a69', // 31337
  chainName: 'Hardhat Local',
  rpcUrls: ['http://127.0.0.1:8545'],
  nativeCurrency: { name: 'Ether', symbol: 'ETH', decimals: 18 },
}

export const SEPOLIA = {
  chainId: '0xaa36a7', // 11155111
  chainName: 'Sepolia',
  rpcUrls: ['https://ethereum-sepolia-rpc.publicnode.com'],
  nativeCurrency: { name: 'SepoliaETH', symbol: 'ETH', decimals: 18 },
  blockExplorerUrls: ['https://sepolia.etherscan.io'],
}

export const CHAINS = { 31337: HARDHAT, 11155111: SEPOLIA }

// Bila ada beberapa dompet terpasang, pilih yang MetaMask.
export function provider() {
  const e = typeof window !== 'undefined' ? window.ethereum : null
  if (!e) return null
  if (Array.isArray(e.providers)) return e.providers.find(p => p.isMetaMask) || e.providers[0]
  return e
}
export const hasMetaMask = () => !!provider()

const req = (method, params) => provider().request({ method, params })

export const requestAccounts = () => req('eth_requestAccounts')   // memunculkan popup connect
export const getAccounts = () => req('eth_accounts')              // tanpa popup
export const getChainId = () => req('eth_chainId')

// Semua akun yang DIIZINKAN untuk situs ini (bukan hanya yang sedang dipilih di MetaMask).
export async function permittedAccounts() {
  try {
    const perms = await req('wallet_getPermissions')
    const p = perms.find(x => x.parentCapability === 'eth_accounts')
    const cav = p?.caveats?.find(c => c.type === 'restrictReturnedAccounts')
    const list = (cav?.value || []).map(v => (typeof v === 'string' ? v : v.address)).filter(Boolean)
    if (list.length) return list.map(a => a.toLowerCase())
  } catch { /* MetaMask lama: pakai eth_accounts */ }
  return (await getAccounts()).map(a => a.toLowerCase())
}

// Minta MetaMask menandatangani + mengirim transaksi. Popup muncul di sini.
export const sendTransaction = ({ from, to, data }) => req('eth_sendTransaction', [{ from, to, data }])

// Tanda tangan pesan (tanpa gas). Popup MetaMask muncul; tanda tangan membuktikan pemilik akun menyetujui isi pesan.
const toHex = (s) => '0x' + [...new TextEncoder().encode(s)].map(b => b.toString(16).padStart(2, '0')).join('')
export const personalSign = (message, address) => req('personal_sign', [toHex(message), address])

// Setelah panel/popup MetaMask ditutup, kembalikan fokus ke halaman aplikasi.
export function refocus() {
  const f = () => { try { window.focus(); document.activeElement?.blur?.() } catch { /* abaikan */ } }
  f(); setTimeout(f, 250); setTimeout(f, 900)
}

// Tunggu transaksi masuk blok (Hardhat automine biasanya langsung).
export async function waitReceipt(hash, timeoutMs = 90000) {
  const t0 = Date.now()
  while (Date.now() - t0 < timeoutMs) {
    const r = await req('eth_getTransactionReceipt', [hash])
    if (r) return r
    await new Promise(res => setTimeout(res, 500))
  }
  throw new Error('Transaksi belum masuk blok. Cek MetaMask dan node Hardhat.')
}

export async function switchToChain(targetChainId = 31337) {
  const cfg = CHAINS[targetChainId] || { chainId: '0x' + Number(targetChainId).toString(16) }
  try {
    await req('wallet_switchEthereumChain', [{ chainId: cfg.chainId }])
  } catch (e) {
    if ((e?.code === 4902 || e?.data?.originalError?.code === 4902) && cfg.rpcUrls) {
      await req('wallet_addEthereumChain', [cfg])
    } else throw e
  }
}

export const switchToHardhat = () => switchToChain(31337)

// Membuka pemilih akun MetaMask (ganti akun).
export const pickAccount = () => req('wallet_requestPermissions', [{ eth_accounts: {} }])
export const revoke = () => req('wallet_revokePermissions', [{ eth_accounts: {} }])

export function onChange({ accountsChanged, chainChanged }) {
  const p = provider()
  if (!p?.on) return () => {}
  p.on('accountsChanged', accountsChanged)
  p.on('chainChanged', chainChanged)
  return () => { p.removeListener?.('accountsChanged', accountsChanged); p.removeListener?.('chainChanged', chainChanged) }
}

export function friendlyError(e) {
  if (e?.code === 4001) return 'Kamu menolak permintaan di MetaMask.'
  if (e?.code === 4100) return 'Akun ini belum diizinkan untuk situs ini. Buka menu akun lalu pilih "Kelola akun di MetaMask" dan centang akunnya.'
  if (e?.code === -32002) return 'Ada permintaan yang masih terbuka. Klik ikon MetaMask di browser.'
  return e?.message || 'Terjadi kesalahan pada MetaMask.'
}
