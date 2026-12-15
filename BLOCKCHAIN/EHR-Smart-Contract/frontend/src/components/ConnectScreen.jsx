import { ShieldCheck, Wallet } from 'lucide-react'
import { useApp } from '../state'
import { short } from '../lib/format'

const COPY = {
  nometamask: { title: 'MetaMask belum terdeteksi', text: 'Pasang ekstensi MetaMask di browser ini, lalu muat ulang halaman.' },
  disconnected: { title: 'Hubungkan MetaMask', text: 'Akun yang kamu pilih di MetaMask menentukan siapa kamu di MediChain (Authority, Dokter, atau Pasien).' },
  wrongchain: { title: 'Jaringan MetaMask salah', text: 'MetaMask harus berada di jaringan Hardhat Local (chain ID 31337, RPC http://127.0.0.1:8545).' },
  checking: { title: 'Memeriksa sesi...', text: 'Sebentar, aplikasi memeriksa sesi masukmu.' },
  login: { title: 'Masuk dengan MetaMask', text: 'Tanda tangani pesan singkat untuk membuktikan bahwa kamu pemilik akun ini. Gratis: tanpa biaya gas dan bukan transaksi. Cukup sekali untuk setiap akun, berlaku 8 jam.' },
  unknown: { title: 'Akun ini tidak dikenal', text: 'Akun MetaMask yang aktif bukan salah satu akun Hardhat. Ganti ke akun Hardhat yang sudah diimpor.' },
}

// Ditampilkan sebagai ganti isi halaman selama MetaMask belum siap.
export default function ConnectScreen() {
  const { health, walletState, connect, switchNetwork, changeAccount, login, loginAs, walletBusy, walletError } = useApp()
  const isSepolia = health?.chainId === 11155111
  const netName = isSepolia ? 'Sepolia (chain ID 11155111)' : 'Hardhat Local (chain ID 31337, RPC http://127.0.0.1:8545)'
  const c = walletState === 'wrongchain'
    ? { title: 'Jaringan MetaMask salah', text: `MetaMask harus berada di jaringan ${netName}.` }
    : (COPY[walletState] || COPY.disconnected)
  const action = walletState === 'wrongchain' ? { label: isSepolia ? 'Pindah ke jaringan Sepolia' : 'Pindah ke jaringan Hardhat', run: switchNetwork }
    : walletState === 'unknown' ? { label: 'Ganti akun di MetaMask', run: changeAccount }
    : walletState === 'login' ? { label: 'Tanda tangani di MetaMask', run: () => login() }
    : walletState === 'checking' ? null
    : walletState === 'nometamask' ? null
    : { label: 'Hubungkan MetaMask', run: connect }

  return (
    <div className="mx-auto mt-16 max-w-md">
      <div className="glass p-8 text-center">
        <span className="mx-auto mb-4 grid h-14 w-14 place-items-center rounded-2xl bg-gradient-to-br from-teal-400 to-blue-600 text-white shadow-lg shadow-blue-500/30">
          <Wallet size={26} />
        </span>
        <h1 className="text-xl font-extrabold text-ink-900">{c.title}</h1>
        <p className="mt-2 text-sm leading-relaxed text-ink-500">{c.text}</p>
        {loginAs && (
          <p className="mt-4 rounded-xl bg-white/70 px-3 py-2 text-xs font-semibold text-ink-700">
            Akun: {loginAs.name} <span className="hash text-ink-500">{short(loginAs.address, 6, 4)}</span>
          </p>
        )}
        {action && (
          <button onClick={action.run} disabled={walletBusy} className="btn btn-primary mt-6">
            {walletBusy ? 'Menunggu MetaMask...' : action.label}
          </button>
        )}
        {walletState === 'nometamask' && (
          <a href="https://metamask.io/download/" target="_blank" rel="noreferrer" className="btn btn-primary mt-6">Unduh MetaMask</a>
        )}
        {walletError && <p className="mt-4 rounded-xl bg-rose-50 px-3 py-2 text-xs font-semibold text-rose-600">{walletError}</p>}
        <p className="mt-6 flex items-center justify-center gap-2 text-[11px] text-ink-500">
          <ShieldCheck size={14} className="text-teal-600" /> Halaman Verifikasi tetap bisa dibuka tanpa dompet.
        </p>
      </div>
    </div>
  )
}
