/** Insights (ADR-0018): measured figures, costs from entered rates, and estimates from entered assumptions. */

export type Totals = {
  executions: number
  succeeded: number
  failed: number
  unclear: number
  cancelled: number
  open: number
  successRate: number | null
  runMedian: number | null
  runP95: number | null
  waitMedian: number | null
  waitP95: number | null
  workerSeconds: number
  aiCost: number | null
  aiAnswersWithoutPrice: number
}

export type DayFigures = { day: string; succeeded: number; failed: number; unclear: number; cancelled: number; open: number }

export type Cost = {
  worker: number | null
  ai: number | null
  platform: number | null
  total: number
  perExecution: number | null
  perItem: number | null
}

export type AutomationFigures = Totals & {
  automationId: string
  name: string
  workspaceId: string
  itemsDone: number
  cost: Cost | null
}

export type FailureFigures = {
  automationId: string
  automationName: string
  code: string
  activity: string | null
  count: number
  before: number
  lastAt: string
  exampleId: string
}

export type QueueFigures = {
  queueId: string
  name: string
  added: number
  done: number
  failed: number
  waiting: number
  waitMedian: number | null
  waitP95: number | null
}

export type WorkerFigures = {
  workerId: string
  name: string
  onlineHours: number
  busyHours: number
  utilization: number | null
  tasks: number
  failedTasks: number
}

export type LevelFigures = {
  levelId: string
  automationName: string
  environmentName: string | null
  maxMinutes: number
  targetPercent: number
  counted: number
  onTime: number
}

export type Rates = {
  currency: string
  workerHour: number | null
  platformMonth: number | null
  source: string
  version: number
}

export type BusinessCase = {
  unit: 'EXECUTION' | 'WORK_ITEM'
  minutesPerUnit: number
  personHour: number
  buildCost: number
  monthCost: number
  source: string
  version: number
}

export type BusinessCaseView = BusinessCase & { automationId: string; workspaceId: string; updatedBy: string; updatedAt: string }

export type Estimate = {
  automationId: string
  name: string
  units: number
  hoursSaved: number
  saved: number
  monthSaved: number
  monthCost: number
  monthNet: number
  paybackMonths: number | null
  yearCost: number
  yearRoi: number | null
  assumption: BusinessCaseView
}

export type Insights = {
  firstDay: string
  lastDay: string
  timeZone: string
  totals: Totals
  before: Totals
  itemsDone: number
  days: DayFigures[]
  automations: AutomationFigures[]
  failures: FailureFigures[]
  queues: QueueFigures[]
  workers: WorkerFigures[] | null
  workersMeasuredSince: string | null
  levels: LevelFigures[]
  rates: (Rates & { updatedBy: string; updatedAt: string }) | null
  cost: Cost | null
  estimates: Estimate[]
  migration: { project: string; bots: number; converted: number; accepted: number; live: number; excluded: number }[] | null
}

const HOUR = 3600

/** 0.4 s, 12 s, 3 min 5 s, 2 h 10 min */
export function seconds(value: number | null): string {
  if (value === null) return '—'
  if (value < 10) return `${Number(value.toFixed(1))} s`
  if (value < 60) return `${Math.round(value)} s`
  const whole = Math.round(value)
  if (whole < HOUR) return `${Math.floor(whole / 60)} min${whole % 60 ? ` ${whole % 60} s` : ''}`
  const minutes = Math.round(value / 60)
  return `${Math.floor(minutes / 60)} h${minutes % 60 ? ` ${minutes % 60} min` : ''}`
}

export function money(value: number | null | undefined, currency: string): string {
  if (value === null || value === undefined) return '—'
  const digits = Math.abs(value) >= 1000 ? 0 : 2
  return new Intl.NumberFormat(undefined, { style: 'currency', currency, minimumFractionDigits: digits, maximumFractionDigits: digits }).format(value)
}

/** Round steps for an axis that ends at or above ``largest``. Counts have no fractions. */
export function ticks(largest: number, wanted = 4): number[] {
  if (largest <= 0) return [0, 1]
  const raw = largest / wanted
  const power = 10 ** Math.floor(Math.log10(raw))
  const step = Math.max(1, [1, 2, 5, 10].map((f) => f * power).find((s) => s >= raw) ?? raw)
  const count = Math.ceil(largest / step)
  return Array.from({ length: count + 1 }, (_, i) => i * step)
}

/** The first and last day of the last ``days`` days, in the browser's time zone. */
export function lastDays(days: number, today = new Date()): [string, string] {
  const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
  const first = new Date(today.getFullYear(), today.getMonth(), today.getDate() - days + 1)
  return [iso(first), iso(today)]
}
