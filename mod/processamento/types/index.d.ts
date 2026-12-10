export type Machine = string // 'mac' | 'pc' (monobloco) | 'nuvem' | nome de outro PC cadastrado na Ponte

export type Job = {
  id: string
  machine: Machine
  state: string
  seconds: number
  name: string
  origin: string
  command: string
}

export type Gauge = { label: string; pct: number; detail: string; from?: number; missing?: boolean }

export type MachineInfo = {
  online: boolean
  paused: boolean
  gauges: Gauge[]
  note: string
}

export type Snapshot = {
  at: number
  mac: MachineInfo
  pcs: Record<string, MachineInfo> // nome do PC (ex.: "monobloco", "presentebranco") -> estado
  principal?: string // PC principal (pc estado --json); sem ele, "monobloco"
  jobs: Job[]
  error?: string
}

export type BandMachine = {
  key: string
  name: string
  tint: string
  online: boolean
  paused: boolean
  gauges: { label: string; pct: number; missing?: boolean }[]
  running: number
}

export type BandJob = { machine: Machine; name: string; seconds: number; tint?: string; label?: string }

export type BandProps = { machines: BandMachine[]; jobs: BandJob[]; more: number; stamp: number }

declare module 'claude-code' {
  interface PluginState {
    processamento: { snap: Snapshot | null; isHidden: boolean }
  }
}
