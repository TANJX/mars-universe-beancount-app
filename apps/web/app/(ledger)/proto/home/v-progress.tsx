"use client"
// PROTO:home. Progress: the long view first. The hero is the net-worth
// climb (two years, from negative to positive), then every goal as
// distance-to-target. Day-to-day status is one quiet strip at the bottom.
import {
  Area,
  AreaChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts"

import {
  afterCards,
  ef,
  equity,
  goals,
  loan,
  md,
  nextPay,
  nwSeries,
  paceDelta,
  rel,
  S,
  savingsRate3m,
  usd,
} from "./data"
import { Eyebrow, Meter, Num, Page, Panel } from "./ui"

const MON = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"]
const monthLabel = (iso: string) => `${MON[Number(iso.slice(5, 7)) - 1]} ’${iso.slice(2, 4)}`

export function Progress() {
  const first = nwSeries[0]
  const climb = S.netWorth.value - first.netWorth
  const yearGoals = goals.filter((g) => g.id !== "ef")
  const paid = 1 - loan.balance / loan.original
  const under = paceDelta <= 0
  const data = nwSeries.map((p) => ({ ...p, label: monthLabel(p.date) }))

  return (
    <Page>
      <section className="flex flex-col gap-3">
        <div className="flex items-end justify-between gap-6">
          <div className="flex flex-col gap-1.5">
            <Eyebrow>Net worth</Eyebrow>
            <Num className="text-5xl font-medium">{usd(S.netWorth.value)}</Num>
            <p className="text-sm text-muted-foreground">
              Up <Num className="text-foreground">{usd(climb)}</Num> since{" "}
              {monthLabel(first.date)}, from{" "}
              <Num className="text-foreground">{usd(first.netWorth)}</Num>.
            </p>
          </div>
          <dl className="flex gap-8 text-right">
            <div>
              <dt className="text-xs text-muted-foreground">Saving rate</dt>
              <dd><Num className="text-lg">{Math.round(savingsRate3m * 100)}%</Num> <span className="text-xs text-muted-foreground">3 mo</span></dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">This year</dt>
              <dd><Num className="text-lg">+{usd(S.netWorth.ytd)}</Num></dd>
            </div>
          </dl>
        </div>
        <div className="h-[240px] w-full">
          <ResponsiveContainer>
            <AreaChart data={data} margin={{ top: 8, right: 24, bottom: 0, left: 24 }}>
              <defs>
                <linearGradient id="nw-fill" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="var(--primary)" stopOpacity={0.2} />
                  <stop offset="100%" stopColor="var(--primary)" stopOpacity={0} />
                </linearGradient>
              </defs>
              <XAxis
                dataKey="label"
                interval={5}
                tick={{ fontSize: 11, fill: "var(--muted-foreground)" }}
                axisLine={false}
                tickLine={false}
              />
              <YAxis hide />
              <ReferenceLine y={0} stroke="var(--border)" />
              <Tooltip
                cursor={{ stroke: "var(--border)" }}
                contentStyle={{
                  background: "var(--popover)",
                  border: "none",
                  borderRadius: 8,
                  fontSize: 12,
                  boxShadow: "0 0 0 1px rgb(0 0 0 / 0.06), 0 8px 24px -8px rgb(0 0 0 / 0.2)",
                }}
                formatter={(v) => [usd(Number(v)), "Net worth"]}
              />
              <Area
                dataKey="netWorth"
                stroke="var(--primary)"
                strokeWidth={2}
                fill="url(#nw-fill)"
                isAnimationActive={false}
              />
            </AreaChart>
          </ResponsiveContainer>
        </div>
      </section>

      <div className="grid grid-cols-3 gap-4">
        <Goal
          title="Emergency fund"
          value={ef.value}
          target={ef.target}
          note={`${usd(ef.remaining)} to go · ${ef.note}`}
          tone="pos"
        />
        <Goal
          title={loan.name}
          value={loan.original - loan.balance}
          target={loan.original}
          note={`${usd(loan.original - loan.balance)} paid · ${usd(loan.payment, 2)}/mo`}
          display={usd(loan.balance)}
          valueLabel={`left · paid off ${md(loan.payoff)}`}
        />
        <Goal
          title="Options vested"
          value={equity.vestedValue}
          target={equity.totalValue}
          note={
            equity.nextVest
              ? `+${equity.nextVest.shares} shares ${rel(equity.nextVest.date).toLowerCase()}`
              : ""
          }
        />
      </div>

      <Panel title="2026 contributions">
        <div className="grid grid-cols-4 gap-6 px-4 pt-1 pb-3">
          {yearGoals.map((g) => (
            <div key={g.id} className="flex flex-col gap-1.5">
              <div className="flex items-baseline justify-between gap-2 text-sm">
                <span className="font-medium">{g.name}</span>
                <Num className="text-xs text-muted-foreground">
                  {Math.round(g.progress * 100)}%
                </Num>
              </div>
              <Meter value={g.progress} label={g.name} />
              <Num className="text-xs text-muted-foreground">
                {usd(g.value)} of {usd(g.target)}
              </Num>
            </div>
          ))}
        </div>
      </Panel>

      <div className="flex flex-wrap items-center gap-x-6 gap-y-1 rounded-xl bg-muted/60 px-4 py-2.5 text-sm text-muted-foreground">
        <span>
          Day-to-day{" "}
          <span className={under ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400"}>
            {usd(Math.abs(paceDelta))} {under ? "under" : "over"}
          </span>{" "}
          usual
        </span>
        <span>
          <Num className="text-foreground">{usd(afterCards)}</Num> after cards
        </span>
        <span>
          Paycheck {rel(nextPay.date).toLowerCase()}{" "}
          <Num className="text-foreground">{usd(nextPay.amount, 2)}</Num>
        </span>
      </div>
    </Page>
  )
}

function Goal({
  title,
  value,
  target,
  note,
  valueLabel,
  display,
  tone = "primary",
}: {
  title: string
  value: number
  target: number
  note: string
  valueLabel?: string
  /** Big number override (e.g. a loan leads with what's left). */
  display?: string
  tone?: "primary" | "pos"
}) {
  return (
    <Panel title={title}>
      <div className="flex flex-col gap-2 px-4 pb-2">
        <div className="flex items-baseline justify-between gap-2">
          <Num className="text-2xl font-medium">{display ?? usd(value)}</Num>
          <span className="text-xs text-muted-foreground">
            {valueLabel ?? `of ${usd(target)}`}
          </span>
        </div>
        <Meter value={value / target} tone={tone} label={title} />
        <p className="truncate text-xs text-muted-foreground">{note}</p>
      </div>
    </Panel>
  )
}
