"use client"
// PROTO:home. Instruments: equal-weight tiles, one question each, scanned
// in seconds (the iOS "Feed" model on a desktop grid). No hero: nothing
// outranks anything else.
import type * as React from "react"

import {
  afterCards,
  cardsDue,
  ef,
  equity,
  flex,
  goals,
  loan,
  md,
  nextPay,
  nwSeries,
  paceDelta,
  rel,
  reserve,
  S,
  usd,
} from "./data"
import { Meter, Num, PaceChart, Page, Spark } from "./ui"

function Tile({
  title,
  meta,
  children,
}: {
  title: string
  meta?: React.ReactNode
  children: React.ReactNode
}) {
  return (
    <section className="flex min-h-[188px] flex-col gap-2 rounded-xl bg-card p-4 shadow-[0_0_0_1px_rgb(0_0_0/0.05),0_1px_3px_rgb(0_0_0/0.05)] dark:shadow-[0_0_0_1px_rgb(255_255_255/0.08)]">
      <header className="flex items-baseline justify-between gap-2">
        <h2 className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
          {title}
        </h2>
        {meta && (
          <span className="text-xs text-muted-foreground">{meta}</span>
        )}
      </header>
      {children}
    </section>
  )
}

function Big({ children }: { children: React.ReactNode }) {
  return <Num className="text-[26px] leading-none font-medium">{children}</Num>
}

export function Instruments() {
  const under = paceDelta <= 0
  const yearGoals = goals.filter((g) => g.id !== "ef")
  const paid = 1 - loan.balance / loan.original
  return (
    <Page>
      <div className="grid grid-cols-3 gap-4">
        <Tile title="Net worth" meta={`${S.netWorth.d30 >= 0 ? "+" : ""}${usd(S.netWorth.d30)} · 30d`}>
          <Big>{usd(S.netWorth.value)}</Big>
          <div className="mt-auto">
            <Spark data={nwSeries.slice(-12)} dataKey="netWorth" />
          </div>
        </Tile>

        <Tile title="Day-to-day spend" meta={`usual ${usd(flex.usualMonth)}/mo`}>
          <div className="flex items-baseline gap-2">
            <Big>{usd(flex.mtd)}</Big>
            <span
              className={
                "text-sm " +
                (under
                  ? "text-emerald-600 dark:text-emerald-400"
                  : "text-rose-600 dark:text-rose-400")
              }
            >
              {usd(Math.abs(paceDelta))} {under ? "under" : "over"}
            </span>
          </div>
          <div className="mt-auto">
            <PaceChart height={64} />
          </div>
        </Tile>

        <Tile title="Cash after cards" meta={`reserve ${usd(reserve)}`}>
          <Big>{usd(afterCards)}</Big>
          <p className="text-xs text-muted-foreground">
            Checking minus every open card balance. X Money is the reserve.
          </p>
          <div className="mt-auto flex flex-col gap-1.5">
            <Meter
              value={afterCards / (afterCards + reserve)}
              label="Cash after cards share"
            />
          </div>
        </Tile>

        <Tile title="Next paycheck" meta={rel(nextPay.date)}>
          <Big>{usd(nextPay.amount, 2)}</Big>
          <ul className="mt-auto flex flex-col gap-1 text-xs text-muted-foreground">
            {(nextPay.paycheck?.contributions ?? []).map(
              (c: { name: string; amount: number }) => (
                <li key={c.name} className="flex justify-between">
                  <span>{c.name}</span>
                  <Num>{usd(c.amount)}</Num>
                </li>
              )
            )}
          </ul>
        </Tile>

        <Tile title="Cards due" meta={`${cardsDue.length} statements`}>
          <ul className="flex flex-col gap-1.5 text-sm">
            {cardsDue.slice(0, 4).map((c) => (
              <li key={c.displayName} className="flex items-center gap-2">
                <span className="min-w-0 flex-1 truncate">{c.displayName}</span>
                <span className="text-xs text-muted-foreground">{md(c.due!)}</span>
                <Num className="w-20 text-right">{usd(c.statement!, 2)}</Num>
              </li>
            ))}
          </ul>
        </Tile>

        <Tile title="Emergency fund" meta={`${Math.round(ef.progress * 100)}%`}>
          <Big>{usd(ef.value)}</Big>
          <p className="text-xs text-muted-foreground">
            {usd(ef.remaining)} to {usd(ef.target)} · {ef.note}
          </p>
          <div className="mt-auto">
            <Meter value={ef.progress} tone="pos" label="Emergency fund" />
          </div>
        </Tile>

        <Tile title="2026 contributions">
          <ul className="flex flex-col gap-2.5">
            {yearGoals.map((g) => (
              <li key={g.id} className="flex flex-col gap-1">
                <div className="flex justify-between text-xs">
                  <span>{g.name}</span>
                  <Num className="text-muted-foreground">
                    {usd(g.value)} / {usd(g.target)}
                  </Num>
                </div>
                <Meter value={g.progress} label={g.name} />
              </li>
            ))}
          </ul>
        </Tile>

        <Tile title={loan.name} meta={`paid off ${md(loan.payoff)}`}>
          <Big>{usd(loan.balance)}</Big>
          <p className="text-xs text-muted-foreground">
            {usd(loan.payment, 2)}/mo · {Math.round(paid * 100)}% paid
          </p>
          <div className="mt-auto">
            <Meter value={paid} tone="muted" label="Loan paid" />
          </div>
        </Tile>

        <Tile title="Options" meta={equity.nextVest ? `vest ${rel(equity.nextVest.date)}` : undefined}>
          <Big>{usd(equity.vestedValue)}</Big>
          <p className="text-xs text-muted-foreground">
            vested of {usd(equity.totalValue)}
            {equity.nextVest && ` · +${equity.nextVest.shares} shares next`}
          </p>
          <div className="mt-auto">
            <Meter value={equity.vestedFraction} tone="muted" label="Vested" />
          </div>
        </Tile>
      </div>
    </Page>
  )
}
