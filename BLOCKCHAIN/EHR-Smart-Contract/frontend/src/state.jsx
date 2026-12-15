import { createContext, useCallback, useContext, useEffect, useState } from 'react'
import { ApiError, api } from './lib/api'
import * as wallet from './lib/wallet'

const Ctx = createContext(null)
export const useApp = () => useContext(Ctx)

export function AppProvider({ children }) {
  const [accounts, setAccounts] = useState([])
  const [health, setHealth] = useState(null)
  const [error, setError] = useState(null)
  const [booting, setBooting] = useState(true)
  const [txs, setTxs] = useState([])
  const [toast, setToast] = useState(null)

  // --- MetaMask ---
  // `permitted` = semua akun yang sudah kamu izinkan untuk situs ini di MetaMask.
  // `chosen`    = akun yang kamu pilih di dropdown aplikasi (dipakai sebagai penanda tangan).
  const [permitted, setPermitted] = useState([])   // alamat huruf kecil
  const [chosen, setChosen] = useState(() => localStorage.getItem('ehr_actor') || '')
  const [chainId, setChainId] = useState(null)     // hex, mis. "0x7a69"
  const [walletBusy, setWalletBusy] = useState(false)
  const [walletError, setWalletError] = useState('')
  // Sesi login (cookie HttpOnly di server): {alamat huruf kecil: kedaluwarsa dalam detik}. null = belum diperiksa.
  const [authed, setAuthed] = useState(null)

  const load = useCallback(async () => {
    try {
      const [h, a, ses] = await Promise.all([api.health(), api.accounts(), api.session()])
      setHealth(h); setAccounts(a); setAuthed(ses.authenticated || {}); setError(null)
    } catch (e) { setError(e); setHealth(null) }
    finally { setBooting(false) }
  }, [])

  useEffect(() => { load(); const t = setInterval(load, 6000); return () => clearInterval(t) }, [load])

  const isAuthed = (addr) => !!authed && (authed[(addr || '').toLowerCase()] || 0) > Date.now() / 1000

  const refreshSession = useCallback(async () => {
    try { const ses = await api.session(); setAuthed(ses.authenticated || {}) } catch { /* load() melaporkan bila backend mati */ }
  }, [])
  // Backend menjawab 401 (sesi habis): periksa ulang sesi supaya layar "Masuk" muncul.
  useEffect(() => {
    const f = () => refreshSession()
    window.addEventListener('ehr:unauth', f)
    return () => window.removeEventListener('ehr:unauth', f)
  }, [refreshSession])

  // Memilih akun di dropdown = klik pengguna: bila akun itu belum masuk, popup tanda tangan langsung muncul.
  const pick = (addr) => {
    const a = (addr || '').toLowerCase(); setChosen(a); localStorage.setItem('ehr_actor', a)
    if (a && !isAuthed(a)) login(a)
  }

  // Masuk = menandatangani pesan di MetaMask (tanpa gas, bukan transaksi). Cukup sekali per akun selama sesi berlaku.
  const login = async (target) => {
    const a = target || matched?.address
    if (!a) return
    setWalletBusy(true); setWalletError('')
    try {
      const { message, nonce } = await api.authNonce(a)
      const signature = await wallet.personalSign(message, a)
      await api.authLogin({ address: a, nonce, signature })
      await load()
    } catch (e) { setWalletError(e instanceof ApiError ? e.message : wallet.friendlyError(e)) }
    finally { setWalletBusy(false); wallet.refocus() }
  }

  // Sinkronkan daftar akun terizin; pertahankan pilihan dropdown bila masih terizin.
  const refreshPermitted = useCallback(async (preferFirst = false) => {
    const list = await wallet.permittedAccounts()
    setPermitted(list)
    setChosen(cur => {
      const next = !preferFirst && list.includes(cur) ? cur : (list[0] || '')
      localStorage.setItem('ehr_actor', next)
      return next
    })
  }, [])

  useEffect(() => {
    if (!wallet.hasMetaMask()) return
    // Bila kamu memilih akun di MetaMask sendiri, aplikasi ikut ke akun itu.
    const off = wallet.onChange({
      accountsChanged: async (a) => {
        const sel = (a && a[0] ? a[0] : '').toLowerCase()
        if (!sel) { setPermitted([]); setChosen(''); return }
        const list = await wallet.permittedAccounts()
        setPermitted(list.includes(sel) ? list : [sel, ...list]); setChosen(sel); localStorage.setItem('ehr_actor', sel)
      },
      chainChanged: (c) => setChainId(c),
    })
    if (localStorage.getItem('ehr_wallet') === '1') refreshPermitted().catch(() => {})
    wallet.getChainId().then(setChainId).catch(() => {})
    return off
  }, [refreshPermitted])

  const connect = async () => {
    setWalletBusy(true); setWalletError('')
    try {
      await wallet.requestAccounts()
      setChainId(await wallet.getChainId())
      localStorage.setItem('ehr_wallet', '1')
      await refreshPermitted(true)
    } catch (e) { setWalletError(wallet.friendlyError(e)) }
    finally { setWalletBusy(false) }
  }

  const switchNetwork = async () => {
    setWalletBusy(true); setWalletError('')
    try { await wallet.switchToChain(expectedChain); setChainId(await wallet.getChainId()) }
    catch (e) { setWalletError(wallet.friendlyError(e)) }
    finally { setWalletBusy(false) }
  }

  // Buka pemilih akun MetaMask untuk mengizinkan/mencabut akun-akun yang dipakai aplikasi.
  const changeAccount = async () => {
    setWalletError('')
    try { await wallet.pickAccount(); await refreshPermitted() }
    catch (e) { setWalletError(wallet.friendlyError(e)) }
  }

  const disconnect = async () => {
    localStorage.removeItem('ehr_wallet'); setPermitted([]); setChosen('')
    api.logout().catch(() => {}); setAuthed({})
    try { await wallet.revoke() } catch { /* MetaMask lama tidak mendukung; abaikan */ }
  }

  const expectedChain = health?.chainId ?? 31337
  const chainOk = chainId != null && parseInt(chainId, 16) === expectedChain
  // Semua akun yang diizinkan di MetaMask dapat dipilih (termasuk wallet baru di Sepolia yang belum terdaftar).
  const byAddr = new Map(accounts.map(a => [a.address.toLowerCase(), a]))
  const selectable = permitted.map(p => byAddr.get(p) || { address: p, role: 'none', name: `Wallet ${p.slice(0, 6)}`, id: null, balance: 0, nfts: 0 })
  const matched = selectable.find(a => a.address.toLowerCase() === chosen) || selectable[0] || null

  let walletState = 'ready'
  if (!wallet.hasMetaMask()) walletState = 'nometamask'
  else if (!permitted.length) walletState = 'disconnected'
  else if (!chainOk) walletState = 'wrongchain'
  else if (!matched) walletState = 'disconnected'
  else if (authed === null) walletState = 'checking'
  else if (!isAuthed(matched.address)) walletState = 'login'

  const actor = walletState === 'ready' ? matched.address : ''
  const me = walletState === 'ready' ? matched : null
  const walletAddr = actor || permitted[0] || ''
  const loginAs = walletState === 'login' ? matched : null

  // Bungkus semua transaksi: tampilkan status Menunggu -> Berhasil/Gagal, simpan ke log.
  const runTx = useCallback(async (label, fn) => {
    setToast({ state: 'pending', label })
    try {
      const res = await fn()
      const rec = { ...res, label: res.label || label, at: Date.now() }
      setTxs(t => [rec, ...t]); setToast({ state: 'success', ...rec }); load()
      return res
    } catch (e) {
      setToast({ state: 'error', label, message: e.message, code: e.code })
      setTxs(t => [{ ok: false, label, message: e.message, code: e.code, at: Date.now(), from: actor }, ...t])
      throw e
    }
  }, [actor, load])

  return (
    <Ctx.Provider value={{
      accounts, health, error, booting, actor, me, reload: load, txs, toast, setToast, runTx,
      walletAddr, permitted, selectable, selectActor: pick, isAuthed, login, loginAs, walletState, walletBusy, walletError, connect, switchNetwork, changeAccount, disconnect,
    }}>
      {children}
    </Ctx.Provider>
  )
}
