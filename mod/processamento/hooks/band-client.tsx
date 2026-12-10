import type { ClientModule } from 'claude-code'

import type { BandJob, BandProps } from '../types'

type State = { shown: Record<string, number>; frame: number }

const TINT = { mac: '#8ab4ff', pc: '#6fd3b2', nuvem: '#b9a7f5' } as const
const MUTED = '#5c6069'
const WARM = '#e9bd6b'
const HOT = '#f09088'

let latest: BandProps | undefined
let lastStamp = -1
let receivedAt = 0

const now = () => (typeof Date === 'undefined' ? 0 : Date.now())
const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v))

function hex(c: string) {
  const n = parseInt(c.slice(1), 16)
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255]
}

function mix(a: string, b: string, t: number) {
  const x = hex(a)
  const y = hex(b)
  const out = x.map((v, i) => Math.round(v + (y[i]! - v) * t))
  return '#' + out.map(v => v.toString(16).padStart(2, '0')).join('')
}

function targets(p: BandProps) {
  const t: Record<string, number> = {}
  for (const m of p.machines) for (const g of m.gauges) t[`${m.key}.${g.label}`] = g.pct

  return t
}

function step(s: { state: State | undefined; setState: (n: State) => void }) {
  if (!latest) return
  const goal = targets(latest)
  const prev = s.state?.shown ?? {}
  const shown: Record<string, number> = {}
  let isMoving = false
  for (const k of Object.keys(goal)) {
    const v = prev[k] ?? 0
    const next = v + (goal[k]! - v) * 0.14
    shown[k] = Math.abs(goal[k]! - next) < 0.05 ? goal[k]! : next
    if (shown[k] !== v) isMoving = true
  }
  const isBusy = latest.jobs.length > 0
  if (isMoving || isBusy || !s.state) s.setState({ shown, frame: (s.state?.frame ?? 0) + 1 })
}

function clock(s: number) {
  const m = Math.floor(s / 60)
  const h = Math.floor(m / 60)
  if (h > 0) return `${h}h ${String(m % 60).padStart(2, '0')}m`
  if (m > 0) return `${m}m ${String(s % 60).padStart(2, '0')}s`

  return `${s}s`
}

const Band: ClientModule<any, State> = (props, surface) => {
  const p = props as BandProps
  const { Box, Text } = surface.elements
  latest = p
  if (p.stamp !== lastStamp) {
    lastStamp = p.stamp
    receivedAt = now()
  }
  if (surface.state === undefined) surface.every(40, () => step(surface))

  const shown = surface.state?.shown ?? {}
  const frame = surface.state?.frame ?? 0
  const width = surface.columns > 0 ? surface.columns : 100
  const breath = 0.5 + 0.5 * Math.sin(frame * 0.09)

  const LABEL = 9
  const gaugeW = Math.floor((width - LABEL) / 3)
  const barW = clamp(gaugeW - 11, 6, 28)

  const bar = (v: number, tint: string, real: number, isFaint: boolean) => {
    const halves = Math.round((clamp(v, 0, 100) / 100) * barW * 2)
    const on = '━'.repeat(Math.floor(halves / 2)) + (halves % 2 ? '╸' : '')
    const off = '─'.repeat(barW - Math.ceil(halves / 2))
    const color = isFaint ? MUTED : real >= 90 ? HOT : real >= 75 ? WARM : tint

    return (
      <Text mono>
        <Text color={color}>{on}</Text>
        <Text dimColor>{off}</Text>
      </Text>
    )
  }

  const rows = p.machines.map(m => {
    const dot = !m.online ? '○' : m.paused ? '◌' : '●'
    const dotColor = !m.online ? MUTED : m.paused ? WARM : m.running > 0 ? mix(MUTED, m.tint, 0.35 + 0.65 * breath) : m.tint

    return (
      <Box>
        <Box width={LABEL}>
          <Text mono>
            <Text color={dotColor}>{dot}</Text> <Text>{m.name}</Text>
          </Text>
        </Box>
        {!m.online && <Text dimColor>fora do ar</Text>}
        {m.online &&
          m.gauges.map(g => {
            const v = shown[`${m.key}.${g.label}`] ?? 0
            return (
              <Box width={gaugeW}>
                <Text mono dimColor>
                  {g.label.padEnd(5)}
                </Text>
                {bar(g.missing ? 0 : v, m.tint, g.pct, m.paused || !!g.missing)}
                <Text mono dimColor={g.missing || v < 1}>
                  {(g.missing ? '—' : `${Math.round(v)}%`).padStart(5)}
                </Text>
              </Box>
            )
          })}
      </Box>
    )
  })

  const elapsed = Math.max(0, Math.floor((now() - receivedAt) / 1000))
  const NAME = 34
  const trackW = clamp(width - LABEL - NAME - 12, 8, 46)

  const comet = (tint: string, offset: number) => {
    const span = trackW + 8
    const head = ((frame * 0.45 + offset) % span) - 4
    const cells = []
    for (let i = 0; i < trackW; i++) {
      const d = head - i
      const glow = d >= 0 && d < 7 ? 1 - d / 7 : 0
      cells.push(
        <Text color={glow > 0 ? mix(MUTED, tint, glow) : undefined} dimColor={glow === 0}>
          {glow > 0.45 ? '━' : '─'}
        </Text>,
      )
    }

    return <Text mono>{cells}</Text>
  }

  const job = (j: BandJob, i: number) => {
    const tint = j.tint ?? TINT[j.machine as keyof typeof TINT] ?? MUTED
    const pulse = mix(MUTED, tint, 0.35 + 0.65 * (0.5 + 0.5 * Math.sin(frame * 0.09 + i)))
    const name = j.name.length > NAME - 1 ? j.name.slice(0, NAME - 2) + '…' : j.name

    return (
      <Box>
        <Box width={LABEL}>
          <Text mono>
            <Text color={pulse}>●</Text> <Text dimColor>{j.label ?? j.machine}</Text>
          </Text>
        </Box>
        <Box width={NAME}>
          <Text mono>{name}</Text>
        </Box>
        {comet(tint, i * 9)}
        <Text mono dimColor>
          {clock(j.seconds + elapsed).padStart(9)}
        </Text>
      </Box>
    )
  }

  return (
    <Box flexDirection="column">
      {rows}
      {p.jobs.length > 0 && (
        <Box flexDirection="column" marginTop={1}>
          {p.jobs.map(job)}
          {p.more > 0 && (
            <Text mono dimColor>
              {' '.repeat(LABEL)}+{p.more} {p.more === 1 ? 'tarefa' : 'tarefas'}
            </Text>
          )}
        </Box>
      )}
    </Box>
  )
}

export default Band
