"use client"
// PROTO:home. Brief: language first. One status sentence answers "am I
// fine?", then what needs you, then the next two weeks. Numbers support the
// sentence instead of leading it.
import { CalendarClock, CreditCard } from "lucide-react"

import {
  afterCards,
  asOf,
  daysFrom,
  events,
  incomeMtd,
  low,
  md,
  needsYou,
  nextPay,
  paceDelta,
  rel,
  recent,
  S,
  savingsRate3m,
  spendMtd,
  usd,
  weekday,
} from "./data"
import { EventRow, Eyebrow, Num, Page, Panel } from "./ui"

export function Brief() {
  const under = paceDelta <= 0
  const twoWeeks = events.filter((e) => daysFrom(e.date) <= 14)
  return (
    <Page className="max-w-[1100px]">
      <header className="flex flex-col gap-2 pt-2">
        <Eyebrow>
          {weekday(asOf)}, {md(asOf)}
        </Eyebrow>
        <h1 className="max-w-[34ch] text-[28px] leading-[1.25] font-medium tracking-tight text-balance">
          You&apos;re{" "}
          <span
            className={
              under
                ? "text-emerald-600 dark:text-emerald-400"
                : "text-rose-600 dark:text-rose-400"
            }
          >
            {usd(Math.abs(paceDelta))} {under ? "under" : "over"}
          </span>{" "}
          your usual day-to-day spending, with{" "}
          <Num>{usd(afterCards)}</Num> left after cards.
        </h1>
        <p className="max-w-[62ch] text-[15px] text-muted-foreground text-pretty">
          Paycheck {rel(nextPay.date).toLowerCase()} brings{" "}
          <Num className="text-foreground">{usd(nextPay.amount, 2)}</Num>.
          Cash bottoms out at{" "}
          <Num className="text-foreground">{usd(low.balance)}</Num> on{" "}
          {md(low.date)}, after card payments.
        </p>
      </header>

      <div className="grid grid-cols-[1.4fr_1fr] gap-4">
        <div className="flex flex-col gap-4">
          <Panel title="Needs you">
            {needsYou.length === 0 ? (
              <p className="px-4 pb-2 text-sm text-muted-foreground">
                Nothing in the next three weeks.
              </p>
            ) : (
              needsYou.map((n) => (
                <div
                  key={n.date + n.title}
                  className="flex items-center gap-3 px-4 py-2"
                >
                  <span className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-muted">
                    {n.kind === "card" ? (
                      <CreditCard size={15} />
                    ) : (
                      <CalendarClock size={15} />
                    )}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm font-medium">
                      {n.title}
                    </span>
                    <span className="block truncate text-xs text-muted-foreground">
                      {n.detail}
                    </span>
                  </span>
                  <span className="shrink-0 text-xs text-muted-foreground">
                    {rel(n.date)}
                  </span>
                </div>
              ))
            )}
          </Panel>

          <Panel
            title="Next two weeks"
            action={
              <span className="text-xs text-muted-foreground">Cash after</span>
            }
          >
            {twoWeeks.map((e) => (
              <EventRow key={e.id} e={e} />
            ))}
          </Panel>
        </div>

        <div className="flex flex-col gap-4">
          <Panel title="This month">
            <dl className="grid grid-cols-2 gap-x-4 gap-y-3 px-4 pb-2">
              <Stat label="Net worth" value={usd(S.netWorth.value)} sub={`${S.netWorth.d30 >= 0 ? "+" : ""}${usd(S.netWorth.d30)} in 30 days`} />
              <Stat label="Saving rate" value={`${Math.round(savingsRate3m * 100)}%`} sub="last 3 months" />
              <Stat label="Income" value={usd(incomeMtd)} sub="so far" />
              <Stat label="Spent" value={usd(spendMtd)} sub="all spending" />
            </dl>
          </Panel>
          <Panel title="Lately">
            {recent.slice(0, 6).map((r, i) => (
              <div
                key={`${r.date}-${r.payee}-${i}`}
                className="flex items-center gap-3 px-4 py-1.5 text-sm"
              >
                <span className="min-w-0 flex-1 truncate">{r.payee}</span>
                <span className="shrink-0 text-xs text-muted-foreground">
                  {rel(r.date)}
                </span>
                <Num className="w-20 text-right">{usd(-r.amount, 2)}</Num>
              </div>
            ))}
          </Panel>
        </div>
      </div>
    </Page>
  )
}

function Stat({
  label,
  value,
  sub,
}: {
  label: string
  value: string
  sub: string
}) {
  return (
    <div>
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="font-mono text-lg tracking-tight tabular-nums">{value}</dd>
      <dd className="text-xs text-muted-foreground">{sub}</dd>
    </div>
  )
}
