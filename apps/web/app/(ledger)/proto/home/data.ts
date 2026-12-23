// PROTO:home (throwaway, untracked). Real numbers from `just mobile-snapshot`,
// copied here as snapshot.local.json. Derived values every variant shares.
import raw from "./snapshot.local.json"

// biome-ignore lint/suspicious/noExplicitAny: throwaway prototype data
export const S: any = raw

export const asOf: string = S.asOf
const MONTHS = [
  "Jan", "Feb", "Mar", "Apr", "May", "Jun",
  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
]
const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]

export function parse(iso: string) {
  const [y, m, d] = iso.split("-").map(Number)
  return new Date(y, m - 1, d)
}
export function daysFrom(iso: string, from = asOf) {
  return Math.round((parse(iso).getTime() - parse(from).getTime()) / 86_400_000)
}
export function md(iso: string) {
  const d = parse(iso)
  const y = d.getFullYear() !== parse(asOf).getFullYear() ? `, ${d.getFullYear()}` : ""
  return `${MONTHS[d.getMonth()]} ${d.getDate()}${y}`
}
export function weekday(iso: string) {
  return DAYS[parse(iso).getDay()]
}
export function rel(iso: string) {
  const n = daysFrom(iso)
  if (n === 0) return "Today"
  if (n === 1) return "Tomorrow"
  if (n > 1 && n < 7) return `In ${n} days`
  return md(iso)
}
const MINUS = "−"
export function usd(n: number, digits = 0) {
  const s = Math.abs(n).toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
  return `${n < 0 ? MINUS : ""}$${s}`
}
export function signed(n: number, digits = 0) {
  return `${n >= 0 ? "+" : ""}${usd(n, digits)}`
}

// ── Derived ────────────────────────────────────────────────────────────
export const flex = S.spend.flex as {
  mtd: number
  usualByToday: number
  usualMonth: number
  mtdCurve: number[]
  usualCurve: number[]
}
export const paceDelta = flex.mtd - flex.usualByToday // < 0 = under usual
export const afterCards: number = S.float.afterCards
export const reserve: number = S.float.reserve
export const nextPay = S.plan.nextPay
export const low = S.plan.low as { date: string; balance: number }
export const startCash: number = S.plan.startCash

export interface PlanEvent {
  id: string
  date: string
  label: string
  note: string
  amount: number
  kind: "pay" | "card" | "bill" | "info"
  balance: number
  fundedByName?: string
}
export const events: PlanEvent[] = S.plan.events
export const goals = S.goals as {
  id: string
  name: string
  value: number
  target: number
  note: string
  progress: number
  remaining: number
}[]
export const ef = goals.find((g) => g.id === "ef")!
export const keyDates = S.keyDates as {
  date: string
  label: string
  note: string
}[]
export const cardsDue = (
  S.cards.accounts as {
    displayName: string
    value: number
    due?: string
    statement?: number
    fundedBy?: string
  }[]
)
  .filter((c) => c.due && (c.statement ?? 0) > 1)
  .sort((a, b) => a.due!.localeCompare(b.due!))
export const nwSeries = S.netWorth.series as {
  date: string
  netWorth: number
  invest: number
  cash: number
}[]
export const recent = S.recent as {
  date: string
  payee: string
  amount: number
  category: string
  account: string
  logoDomain?: string
}[]
export const categories = S.spend.categories as {
  name: string
  value: number
  usual: number
}[]
export const incomeMtd: number = S.income.mtd
export const spendMtd: number = S.spend.mtd
export const savingsRate3m: number = S.savingsRate3m
export const loan = S.loan as {
  name: string
  balance: number
  original: number
  payment: number
  payoff: string
}
export const equity = S.equity

/** Things that want attention in the next ~3 weeks, soonest first. */
export const needsYou = [
  ...cardsDue
    .filter((c) => daysFrom(c.due!) <= 21)
    .map((c) => ({
      date: c.due!,
      title: `${c.displayName} statement`,
      detail: `${usd(c.statement!, 2)} from ${c.fundedBy ?? "checking"}`,
      kind: "card" as const,
    })),
  ...keyDates
    .filter((k) => daysFrom(k.date) <= 30)
    .map((k) => ({
      date: k.date,
      title: k.label,
      detail: k.note,
      kind: "date" as const,
    })),
].sort((a, b) => a.date.localeCompare(b.date))

/** Daily projected cash, today → horizon, stepping at each plan event. */
export function cashProjection() {
  const end = parse(S.plan.horizon)
  const pts: { date: string; balance: number }[] = []
  let bal = startCash
  const byDate = new Map<string, number>()
  for (const e of events) byDate.set(e.date, e.balance)
  for (
    let d = parse(asOf);
    d <= end;
    d = new Date(d.getFullYear(), d.getMonth(), d.getDate() + 1)
  ) {
    const iso = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`
    if (byDate.has(iso)) bal = byDate.get(iso)!
    pts.push({ date: iso, balance: bal })
  }
  return pts
}
