import { atom, read, update } from 'claude-code'
import type { Register } from 'claude-code'

import type { BandMachine, BandProps, Gauge, Job, MachineInfo, Snapshot } from '../types'

// Sem caminho de usuário fixo: o rodada.py acha o `pc` em ~/.local/bin sozinho (kit de render, 10/12/2026).
const PATH = '/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin' // ioreg (GPU do Mac) fica em /usr/sbin
// Shared by every session. Only bin/rodada.py writes it, one round at a time for the whole Mac (flock); the
// sessions read it and run the round only when it is stale and no other session is on it.
// O cache mora dentro da pasta do próprio mod: funciona em qualquer usuário do Mac.
const cacheDir = ($: any) => `${$.plugin.root}/cache`
const CACHE = ($: any) => `${cacheDir($)}/ultimo.json`
const LOCK = ($: any) => `${cacheDir($)}/rodada.lock`
const FRESH_MS = 30_000
const FRESH_MAX_MS = 300_000 // a slow round means a loaded Mac: the cache lasts 4x the round, up to this
const CHECK_MS = 10_000
const BUSY_MS = 15_000 // another session is on the round: look again later, doubling up to BUSY_MAX_MS
const BUSY_MAX_MS = 60_000
const ROUND_MAX_MS = 90_000 // a round older than this in the lock file is a dead one
const FROZEN_MS = 300_000 // cache folder made read-only by hand: the band is frozen
const ERROR_MS = 30_000
const TINT = { mac: '#8ab4ff', pc: '#6fd3b2', nuvem: '#b9a7f5' } as const
// PC extra (não-monobloco): cor por ordem de cadastro, ciclando esta paleta (pc.py: nomes_pcs()).
const EXTRA_PC_TINTS = ['#e3b05f', '#7ea8e3', '#d08bd6', '#9ad67e', '#e38b8b', '#6fc2d3']
const extraPcTint = (i: number) => EXTRA_PC_TINTS[i % EXTRA_PC_TINTS.length]!

// Rótulo curto para a coluna de 9 colunas da faixa (band-client.tsx, LABEL): "presentebranco" -> "Presen…".
function shortLabel(nome: string, max: number, capitalize: boolean) {
  const base = capitalize ? nome.charAt(0).toUpperCase() + nome.slice(1) : nome
  return base.length <= max ? base : base.slice(0, max - 1) + '…'
}

const snapAtom = atom({ plugin: 'processamento', key: 'snap' } as const, null)
const hiddenAtom = atom({ plugin: 'processamento', key: 'isHidden' } as const, false)

const pct = (n: unknown) => Math.max(0, Math.min(100, Math.round(Number(n) || 0)))

const OFFLINE: MachineInfo = { online: false, paused: false, gauges: [], note: 'sem resposta' }

// A missing reading (null, as `pc estado --leve` answers when ioreg cannot run) is drawn as "—", never as 0%.
const has = (v: unknown) => v !== null && v !== undefined && Number.isFinite(Number(v))

function parseState(raw: string): { mac: MachineInfo; pcs: Record<string, MachineInfo>; principal: string } {
  const j = JSON.parse(raw)
  const m = j.mac ?? {}
  const mac: MachineInfo = {
    online: true,
    paused: false,
    gauges: [
      { label: 'CPU', pct: pct(m.cpu), detail: `${pct(m.cpu)}%`, missing: !has(m.cpu) },
      { label: 'GPU', pct: pct(m.gpu), detail: `${pct(m.gpu)}%`, missing: !has(m.gpu) },
      {
        label: 'Memória',
        pct: pct(100 - (m.mem_livre ?? 100)),
        detail: `${pct(100 - (m.mem_livre ?? 100))}%`,
        missing: !has(m.mem_livre),
      },
    ],
    note: m.em_casa === false ? 'fora de casa' : 'principal',
  }

  // j.pcs: nome do PC -> estado (pc.py cmd_estado --json; "monobloco" sempre presente, extras opcionais).
  const pcs: Record<string, MachineInfo> = {}
  const rawPcs = j.pcs ?? {}
  for (const nome of Object.keys(rawPcs)) {
    const p = rawPcs[nome]
    if (!p || !p.maquina) {
      pcs[nome] = OFFLINE
      continue
    }
    const g = p.maquina.gpu ?? {}
    const vram = g.vram_total_mb ? (100 * g.vram_usada_mb) / g.vram_total_mb : 0
    const gauges: Gauge[] = [
      { label: 'CPU', pct: pct(p.maquina.cpu), detail: `${pct(p.maquina.cpu)}%`, missing: !has(p.maquina.cpu) },
      { label: 'GPU', pct: pct(g.uso), detail: `${pct(g.uso)}%`, missing: !has(g.uso) },
      {
        label: 'VRAM',
        pct: pct(vram),
        missing: !g.vram_total_mb,
        detail: `${(g.vram_usada_mb / 1024).toFixed(1)}/${(g.vram_total_mb / 1024).toFixed(0)} GB`,
      },
    ]
    pcs[nome] = {
      online: true,
      paused: !!p.pausado,
      gauges,
      note: p.pausado ? 'pausado (modo jogo)' : `${p.rodando ?? 0} rodando · ${p.na_fila ?? 0} na fila`,
    }
  }
  // PC principal: o que o `pc estado --json` aponta; sem isso, "monobloco" ou o primeiro cadastrado.
  const principal: string = j.principal ?? (rawPcs.monobloco ? 'monobloco' : Object.keys(rawPcs)[0] ?? 'monobloco')
  return { mac, pcs, principal }
}

function parseJobs(raw: string, principal = 'monobloco'): Job[] {
  const jobs: Job[] = []
  for (const line of raw.split('\n')) {
    const x = /^(\S+)\s+(\S+)\s+(\d+)s\s+(\S+)\s+(\S+)\s*(.*)$/.exec(line)
    if (!x) continue
    const id = x[1]!
    // PC extra: id vem como "<nome>:<job>" (pc.py cmd_roda/cmd_jobs); monobloco não tem prefixo, como sempre.
    const extraPc = /^([a-z0-9_-]+):/i.exec(id)?.[1]
    jobs.push({
      id,
      machine: id.startsWith('mac-') ? 'mac' : id.startsWith('nuvem-') ? 'nuvem' : extraPc && extraPc !== principal ? extraPc : 'pc',
      state: x[2]!,
      seconds: Number(x[3]),
      name: titleOf(x[4]!, x[6]!.trim()),
      origin: x[5]!,
      command: x[6]!.trim(),
    })
  }
  return jobs
}

const GENERIC = /^(nuvem|claude|codex)$/

function titleOf(name: string, command: string) {
  if (!GENERIC.test(name)) return name
  const m = /\):\s*(?:#\s*)?(.+)$/.exec(command)
  return m ? m[1]!.trim() : name
}

function cloudTitles(raw: string) {
  const titles: Record<string, string> = {}
  for (const line of raw.split('\n')) {
    const x = /^(nuvem-\S+)\s+\S+\s+\S+\s+(.+?)\s+https?:\/\//.exec(line)
    if (x) titles[x[1]!] = x[2]!.trim()
  }
  return titles
}

const isActive = (j: Job) => j.state === 'rodando' || j.state === 'fila' || j.state === 'na_fila'


// `medido` is when the round measured; `at` is only for sessions opened before 29/10/2026 (see bin/rodada.py).
type Raw = { medido?: number; duracao_ms?: number; estado: string; jobs: string; nuvem: string }

async function readJson($: any, path: string): Promise<any> {
  try {
    return JSON.parse(String(await $.fs.read(path)))
  } catch {
    return null
  }
}

const freshFor = (raw: Raw) => Math.min(FRESH_MAX_MS, Math.max(FRESH_MS, 4 * (raw.duracao_ms ?? 0)))

let busyMs = BUSY_MS

// Runs bin/rodada.py unless another session is on the round; answers the new cache, if any, and the next wait.
async function runRound($: any, now: number): Promise<{ raw?: Raw; wait: number }> {
  const lock = await readJson($, LOCK($))
  const busy = () => {
    const wait = busyMs
    busyMs = Math.min(BUSY_MAX_MS, busyMs * 2)
    return { wait }
  }
  if (lock && now - Number(lock.inicio) < ROUND_MAX_MS) return busy()
  try {
    const r = await $.process.run(['/usr/bin/python3', `${$.plugin.root}/bin/rodada.py`, String(FRESH_MS / 1000)], {
      env: { PATH, PROCESSAMENTO_PASTA: cacheDir($) },
      timeoutMs: 75_000,
    })
    if (r.exitCode === 75) return busy()
    if (r.exitCode === 77) return { wait: FROZEN_MS }
    if (r.exitCode !== 0) return { wait: ERROR_MS }
    busyMs = BUSY_MS
    return { raw: JSON.parse(r.stdout) as Raw, wait: CHECK_MS }
  } catch {
    return { wait: ERROR_MS }
  }
}

async function show($: any, raw: Raw | null, now: number) {
  let machines: { mac: MachineInfo; pcs: Record<string, MachineInfo>; principal: string } = { mac: OFFLINE, pcs: {}, principal: 'monobloco' }
  let error: string | undefined
  try {
    if (!raw) throw new Error('sem cache')
    machines = parseState(raw.estado)
  } catch (err) {
    error = String((err as Error)?.message ?? err)
  }
  const old = (await read($, snapAtom)) as Snapshot | null
  for (const g of machines.mac.gauges) {
    g.from = old?.mac.gauges.find((o: Gauge) => o.label === g.label)?.pct ?? g.pct
  }
  for (const nome of Object.keys(machines.pcs)) {
    const prev = old?.pcs?.[nome]
    for (const g of machines.pcs[nome]!.gauges) {
      g.from = prev?.gauges.find((o: Gauge) => o.label === g.label)?.pct ?? g.pct
    }
  }
  const jobs = parseJobs(raw?.jobs ?? '', machines.principal)
  const titles = cloudTitles(raw?.nuvem ?? '')
  const late = Math.max(0, Math.round((now - (raw?.medido ?? now)) / 1000))
  for (const j of jobs) {
    if (titles[j.id]) j.name = titles[j.id]!
    if (isActive(j)) j.seconds += late // the cache may be up to a round old
  }
  const snap: Snapshot = { at: now, mac: machines.mac, pcs: machines.pcs, principal: machines.principal, jobs, ...(error ? { error } : {}) }
  await update($, snapAtom, () => snap)
}

// One look: show the cache (even stale), run the round if it is stale, show again. Answers the next wait.
async function refresh($: any): Promise<number> {
  const now = await $.clock.now()
  const raw = (await readJson($, CACHE($))) as Raw | null
  await show($, raw, now)
  if (raw && now - (raw.medido ?? 0) < freshFor(raw)) return CHECK_MS
  const round = await runRound($, now)
  if (round.raw) await show($, round.raw, await $.clock.now())
  return round.wait
}

let inFlight: Promise<number> | undefined
const refreshOnce = ($: any) => (inFlight ??= refresh($).finally(() => (inFlight = undefined)))

function pickJobs(snap: Snapshot) {
  const active = snap.jobs.filter(isActive)
  const recent = snap.jobs.filter(j => !isActive(j)).slice(0, 5)
  return { active, recent }
}

let timer: { cancel: () => void } | undefined
let generation = 0

// Chained, never overlapping: the next look is scheduled only once this one ended, jittered so the
// sessions do not look all at once.
function poll($: any) {
  const mine = ++generation
  timer?.cancel()
  const tick = async () => {
    const wait = await refreshOnce($).catch(() => ERROR_MS)
    if (mine !== generation) return
    timer = $.clock.after(Math.round(wait * (0.8 + 0.4 * Math.random())), () => void tick())
  }
  void tick()
}

function stop() {
  generation++
  timer?.cancel()
  timer = undefined
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    await $.command.register({
      name: 'processamento',
      description: 'Liga ou desliga a faixa com o processamento do Mac, do PC e da nuvem',
    })
    const isHidden = (await $.store.get('isHidden')) === true
    await update($, hiddenAtom, () => isHidden)
    if (!isHidden) poll($)
    return next(e)
  })

  on('command.run', { command: 'processamento' }, async $ => {
    const isHidden = !(await read($, hiddenAtom))
    await $.store.set('isHidden', isHidden)
    await update($, hiddenAtom, () => isHidden)
    if (isHidden) {
      stop()
      return { text: 'Faixa de processamento desligada. /processamento liga de novo.' }
    }
    poll($)
    return { text: 'Faixa de processamento ligada acima da caixa de texto.' }
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    const snap = (await read($, snapAtom)) as Snapshot | null
    if (!snap || e.props.hasSurvey || (await read($, hiddenAtom))) return next(e)
    const { Client } = $.ui.resolve(e) as any
    const { active } = pickJobs(snap)

    // monobloco sempre em "pc" (visual igual a antes); cada PC extra (presentebranco e o que vier) ganha a
    // própria cor, por ordem de nome, e um rótulo curto para a coluna de 9 colunas da faixa.
    const principal = snap.principal ?? 'monobloco'
    const extras = Object.keys(snap.pcs).filter(n => n !== principal).sort()
    const tintByKey: Record<string, string> = { mac: TINT.mac, pc: TINT.pc, nuvem: TINT.nuvem }
    extras.forEach((nome, i) => { tintByKey[nome] = extraPcTint(i) })

    const machine = (key: string, name: string, i: MachineInfo): BandMachine => ({
      key,
      name,
      tint: tintByKey[key] ?? TINT.pc,
      online: i.online,
      paused: i.paused,
      gauges: i.gauges.map(g => ({ label: g.label === 'Memória' ? 'mem' : g.label.toLowerCase(), pct: g.pct, missing: g.missing })),
      running: active.filter(j => j.machine === key).length,
    })

    const machines: BandMachine[] = [
      machine('mac', 'Mac', snap.mac),
      machine('pc', 'PC', snap.pcs[principal] ?? OFFLINE),
      ...extras.map(nome => machine(nome, shortLabel(nome, 7, true), snap.pcs[nome]!)),
    ]

    const label = (key: string) =>
      key === 'mac' ? 'mac' : key === 'pc' ? 'pc' : key === 'nuvem' ? 'nuvem' : shortLabel(key, 7, false)

    const props: BandProps = {
      machines,
      jobs: active.slice(0, 4).map(j => ({
        machine: j.machine,
        name: j.name,
        seconds: j.seconds,
        tint: tintByKey[j.machine] ?? TINT.pc,
        label: label(j.machine),
      })),
      more: Math.max(0, active.length - 4),
      stamp: snap.at,
    }
    return <Client key="processamento-band" module="./band-client.tsx" props={props} width="100%" />
  })

}
