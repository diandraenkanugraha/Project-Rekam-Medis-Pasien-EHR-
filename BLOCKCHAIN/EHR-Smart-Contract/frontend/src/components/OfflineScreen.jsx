import { motion } from 'framer-motion'
import { PlugZap, RefreshCw } from 'lucide-react'
import { useApp } from '../state'

const LOCAL_STEPS = {
  NoBackend: ['uvicorn main:app --reload --port 8000  (di folder backend)', 'npx hardhat node  (terminal lain)'],
  NoRpc: ['npx hardhat node'],
  NoDeployment: ['npx hardhat run scripts/deploy.js --network localhost'],
  NoArtifact: ['npx hardhat compile'],
  NoContract: ['npx hardhat run scripts/deploy.js --network localhost'],
}

const REMOTE_STEPS = {
  NoRpc: ['Koneksi server ke node RPC Sepolia gagal atau terkena rate limit.', 'Periksa SEPOLIA_RPC_URL di server, lalu coba lagi.'],
  NoDeployment: ['CONTRACT_ADDRESS atau deployment.json belum dikonfigurasi di server.'],
  NoContract: ['Kontrak belum ditemukan di jaringan Sepolia pada alamat yang dikonfigurasi.'],
  NoBackend: ['Server backend sedang bermasalah atau RPC Sepolia lambat/limit.', 'Klik "Coba lagi" beberapa saat lagi.'],
}

export default function OfflineScreen({ error }) {
  const { reload } = useApp()
  const isLocal = ['localhost', '127.0.0.1'].includes(window.location.hostname)
  const map = isLocal ? LOCAL_STEPS : REMOTE_STEPS
  const steps = map[error?.code] || map.NoBackend
  return (
    <motion.div initial={{ opacity: 0, scale: 0.97 }} animate={{ opacity: 1, scale: 1 }} className="glass mx-auto mt-16 max-w-xl p-8 text-center">
      <div className="mx-auto mb-4 grid h-14 w-14 place-items-center rounded-2xl bg-rose-100 text-rose-500"><PlugZap size={28} /></div>
      <h2 className="text-xl font-extrabold text-ink-900">Belum terhubung ke blockchain</h2>
      <p className="mt-2 text-sm text-ink-500">{error?.message}</p>
      <div className="mt-5 space-y-2 text-left">
        {steps.map(s => <code key={s} className="hash block rounded-xl bg-white/80 px-3 py-2.5 text-ink-700">{s}</code>)}
      </div>
      <button onClick={reload} className="btn btn-primary mt-6"><RefreshCw size={16} /> Coba lagi</button>
    </motion.div>
  )
}
