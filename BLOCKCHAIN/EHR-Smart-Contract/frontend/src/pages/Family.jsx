import { motion } from 'framer-motion'
import { Check, Heart, Lock, ShieldCheck, UserMinus, X } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Avatar } from '../components/AccountSwitcher'
import { Card, Empty, Field, PageHead, Skeleton, inputCls } from '../components/ui'
import { api } from '../lib/api'
import { fmtTime, short } from '../lib/format'
import { usePoll } from '../lib/usePoll'
import { useApp } from '../state'

const Pill = ({ on, children }) => (
  <span className={`rounded-full px-2.5 py-1 text-[11px] font-extrabold ${on ? 'bg-emerald-100 text-emerald-700' : 'bg-amber-100 text-amber-700'}`}>{children}</span>
)

// ---------- Pasien: menunjuk, menyetujui, dan mencabut keluarga ----------
function PatientFamily({ links, reload }) {
  const { actor, accounts, runTx } = useApp()
  const [wallet, setWallet] = useState('')
  const [relasi, setRelasi] = useState('')
  const [tried, setTried] = useState(false)
  const [busy, setBusy] = useState(null)
  const free = accounts.map((a, i) => ({ ...a, i })).filter(a => a.role === 'none')
  const err = { wallet: !wallet && 'Pilih wallet keluarga.', relasi: (relasi.trim().length < 2 || relasi.length > 40) && 'Isi hubungan (2-40 karakter), mis. Ibu.' }
  const pending = links.filter(l => l.pending)
  const active = links.filter(l => l.active)
  const nameOf = (w) => { const i = accounts.findIndex(a => a.address === w); return i >= 0 ? `Akun #${i} · ${short(w, 8, 6)}` : short(w, 8, 6) }

  const run = async (key, label, fn) => {
    setBusy(key)
    try { await runTx(label, fn); await reload() } catch { /* toast */ } finally { setBusy(null) }
  }
  const grant = async (e) => {
    e.preventDefault(); setTried(true)
    if (err.wallet || err.relasi) return
    await run('grant', 'Tunjuk keluarga', () => api.familyGrant({ actor, wallet, relasi: relasi.trim() }))
    setWallet(''); setRelasi(''); setTried(false)
  }

  return (
    <div className="mx-auto max-w-[860px] space-y-5">
      <PageHead icon={Heart} title="Keluarga" sub="Tunjuk orang yang boleh MEMBACA rekam medismu. Seperti mengisi formulir persetujuan umum di rumah sakit, tetapi ditandatangani di MetaMask dan bisa dicabut kapan saja." />

      <Card className="p-6">
        <p className="mb-4 text-sm font-extrabold text-ink-900">Tunjuk keluarga atau orang kepercayaan</p>
        <form onSubmit={grant} noValidate className="grid gap-4 sm:grid-cols-[1fr_1fr_auto] sm:items-end">
          <Field label="Wallet" error={tried ? err.wallet : undefined} hint={free.length ? 'Hanya akun tanpa peran lain.' : 'Tidak ada akun kosong.'}>
            <select className={inputCls} value={wallet} onChange={e => setWallet(e.target.value)}>
              <option value="">Pilih wallet…</option>
              {free.map(a => <option key={a.address} value={a.address}>Akun #{a.i} · {short(a.address, 8, 6)}</option>)}
            </select>
          </Field>
          <Field label={`Hubungan (${relasi.length}/40)`} error={tried ? err.relasi : undefined} hint="Terlihat di blockchain, jangan isi data sensitif.">
            <input className={inputCls} value={relasi} maxLength={40} onChange={e => setRelasi(e.target.value)} placeholder="Ibu" />
          </Field>
          <button type="submit" disabled={!!busy} className="btn btn-primary disabled:opacity-60"><Heart size={16} />{busy === 'grant' ? 'Menunggu…' : 'Tunjuk'}</button>
        </form>
      </Card>

      {pending.length > 0 && (
        <Card className="overflow-hidden !rounded-[28px]">
          <p className="label border-b border-white/70 px-6 py-3">Permintaan menunggu keputusanmu</p>
          {pending.map(l => (
            <div key={l.wallet} className="flex flex-wrap items-center gap-4 border-b border-white/60 px-6 py-4 last:border-0">
              <Avatar role="family" name={l.relasi} size={40} />
              <div className="min-w-0 flex-1">
                <p className="text-sm font-extrabold text-ink-900">Meminta sebagai: {l.relasi}</p>
                <p className="hash text-ink-500">{nameOf(l.wallet)} · {fmtTime(l.updatedAt)}</p>
              </div>
              <button disabled={!!busy} onClick={() => run(l.wallet + 'a', 'Setujui permintaan keluarga', () => api.familyApprove({ actor, wallet: l.wallet }))} className="btn btn-primary !py-2 disabled:opacity-60"><Check size={16} />Setujui</button>
              <button disabled={!!busy} onClick={() => run(l.wallet + 'r', 'Tolak permintaan keluarga', () => api.familyReject({ actor, wallet: l.wallet }))} className="btn btn-ghost !py-2 text-rose-600 disabled:opacity-60"><X size={16} />Tolak</button>
            </div>
          ))}
        </Card>
      )}

      <Card className="overflow-hidden !rounded-[28px]">
        <p className="label border-b border-white/70 px-6 py-3">Keluarga yang boleh membaca</p>
        {active.length === 0 ? <Empty icon={Heart} title="Belum ada keluarga yang ditunjuk" text="Tunjuk wallet keluarga di atas, atau setujui permintaan yang masuk." />
          : active.map((l, i) => (
            <motion.div key={l.wallet} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: i * 0.04 }}
              className="flex flex-wrap items-center gap-4 border-b border-white/60 px-6 py-4 last:border-0">
              <Avatar role="family" name={l.relasi} size={40} />
              <div className="min-w-0 flex-1">
                <p className="text-sm font-extrabold text-ink-900">{l.relasi}</p>
                <p className="hash text-ink-500">{nameOf(l.wallet)} · sejak {fmtTime(l.updatedAt)}</p>
              </div>
              <Pill on>HANYA BACA</Pill>
              <button disabled={!!busy} onClick={() => run(l.wallet + 'x', 'Cabut akses keluarga', () => api.familyRevoke({ actor, wallet: l.wallet }))} className="btn btn-ghost !py-2 text-rose-600 disabled:opacity-60"><UserMinus size={16} />Cabut</button>
            </motion.div>
          ))}
      </Card>
      <p className="flex items-start gap-2 text-xs leading-relaxed text-ink-500"><ShieldCheck size={15} className="mt-0.5 shrink-0 text-teal-600" />Keluarga tidak bisa menulis, mengubah akses, atau memindahkan NFT. Blockchain tidak memeriksa KTP/KK, jadi yang tercatat adalah keputusanmu: siapa yang kamu izinkan dan kapan.</p>
    </div>
  )
}

// ---------- Bukan pasien: meminta akses sebagai keluarga ----------
function Requester({ links, reload }) {
  const { actor, accounts, runTx } = useApp()
  const [pw, setPw] = useState('')
  const [relasi, setRelasi] = useState('')
  const [tried, setTried] = useState(false)
  const [busy, setBusy] = useState(false)
  const pats = accounts.filter(a => a.role === 'patient')
  const err = { pw: !pw && 'Pilih pasien.', relasi: (relasi.trim().length < 2 || relasi.length > 40) && 'Isi hubungan (2-40 karakter), mis. Anak.' }

  const send = async (e) => {
    e.preventDefault(); setTried(true)
    if (err.pw || err.relasi) return
    setBusy(true)
    try { await runTx('Minta akses keluarga', () => api.familyRequest({ actor, patient_wallet: pw, relasi: relasi.trim() })); setPw(''); setRelasi(''); setTried(false); await reload() }
    catch { /* toast */ } finally { setBusy(false) }
  }

  return (
    <div className="mx-auto max-w-[860px] space-y-5">
      <PageHead icon={Heart} title="Keluarga" sub="Belum ditunjuk pasien? Kirim permintaan akses baca. Pasien yang memutuskan di MetaMask-nya, dan bisa menolak." />
      <Card className="p-6">
        <p className="mb-4 text-sm font-extrabold text-ink-900">Minta akses sebagai keluarga</p>
        <form onSubmit={send} noValidate className="grid gap-4 sm:grid-cols-[1fr_1fr_auto] sm:items-end">
          <Field label="Pasien" error={tried ? err.pw : undefined} hint={pats.length ? undefined : 'Belum ada pasien terdaftar.'}>
            <select className={inputCls} value={pw} onChange={e => setPw(e.target.value)}>
              <option value="">Pilih pasien…</option>
              {pats.map(a => <option key={a.address} value={a.address}>{a.name} · {short(a.address, 6, 4)}</option>)}
            </select>
          </Field>
          <Field label={`Hubunganmu (${relasi.length}/40)`} error={tried ? err.relasi : undefined}>
            <input className={inputCls} value={relasi} maxLength={40} onChange={e => setRelasi(e.target.value)} placeholder="Anak" />
          </Field>
          <button type="submit" disabled={busy} className="btn btn-primary disabled:opacity-60"><Heart size={16} />{busy ? 'Menunggu…' : 'Kirim permintaan'}</button>
        </form>
      </Card>

      <Card className="overflow-hidden !rounded-[28px]">
        <p className="label border-b border-white/70 px-6 py-3">Status permintaanmu</p>
        {links.length === 0 ? <Empty icon={Heart} title="Belum ada permintaan" text="Permintaan yang kamu kirim dan izin yang kamu terima tampil di sini." />
          : links.map(l => (
            <div key={l.patientId} className="flex flex-wrap items-center gap-4 border-b border-white/60 px-6 py-4 last:border-0">
              <Avatar role="patient" name={l.patientName || 'P'} size={40} />
              <div className="min-w-0 flex-1">
                <p className="text-sm font-extrabold text-ink-900">{l.patientName || short(l.patientId)}</p>
                <p className="text-xs text-ink-500">Sebagai: {l.relasi}</p>
              </div>
              <Pill on={l.active}>{l.active ? 'DISETUJUI' : 'MENUNGGU PASIEN'}</Pill>
              {l.active && <Link to="/records" className="btn btn-ghost !py-2">Lihat rekam medis</Link>}
            </div>
          ))}
      </Card>
    </div>
  )
}

export default function Family() {
  const { me, actor } = useApp()
  const { data, loading, reload } = usePoll(() => api.family(actor), [actor], 5000)
  const links = data?.links || []

  if (['authority', 'doctor', 'hospital'].includes(me?.role)) {
    return (
      <Card className="mx-auto mt-10 max-w-lg p-8 text-center">
        <div className="mx-auto mb-3 grid h-14 w-14 place-items-center rounded-2xl bg-amber-100 text-amber-600"><Lock size={26} /></div>
        <h2 className="text-lg font-extrabold text-ink-900">Hanya untuk pasien dan keluarga</h2>
        <p className="mt-2 text-sm text-ink-500">Satu wallet satu peran, jadi {me.label} tidak bisa menjadi keluarga pasien.</p>
      </Card>
    )
  }
  if (loading && !data) return <div className="mx-auto max-w-[860px] space-y-4"><Skeleton className="h-40" /><Skeleton className="h-40" /></div>
  return me?.role === 'patient' ? <PatientFamily links={links} reload={reload} /> : <Requester links={links} reload={reload} />
}
