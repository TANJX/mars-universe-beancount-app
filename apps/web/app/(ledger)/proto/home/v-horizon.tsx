"use client"
// PROTO:home. Horizon: time is the layout. The hero is projected cash from
// today to the plan horizon (paychecks in, card payments out, the low
// point marked). Below it, what's behind you and what's ahead, side by side.
import {
  afterCards,
  cashProjection,
  categories,
  daysFrom,
  events,
  flex,
  keyDates,
  low,
  md,
  paceDelta,
  recent,
  rel,
  S,
  startCash,
  usd,
} from "./data"
import { CashChart, EventRow, Eyebrow, Num, PaceChart, Page, Panel } from "./ui"

export function Horizon() {
  const points = cashProjection()
  const paydays = events.filter((e) => e.kind === "pay").map((e) => e.date)
  const end = points.at(-1)!
  const under = paceDelta <= 0
  const later = keyDates.filter((k) => daysFrom(k.date) > 0)
  return (
    <Page>
      <section className="flex flex-col gap-3">
        <div className="flex items-end justify-between gap-6">
          <div className="flex flex-col gap-1.5">
            <Eyebrow>Cash, today to {md(S.plan.horizon)}</Eyebrow>
            <div className="flex items-baseline gap-3">
              <Num className="text-4xl font-medium">{usd(startCash)}</Num>
              <span className="text-sm text-muted-foreground">
                today → <Num className="text-foreground">{usd(end.balance)}</Num>{" "}
                on {md(end.date)}
              </span>
            </div>
          </div>
          <dl className="flex gap-8 text-right">
            <div>
              <dt className="text-xs text-muted-foreground">Low point</dt>
              <dd>
                <Num className="text-lg">{usd(low.balance)}</Num>
                <span className="ml-1.5 text-xs text-muted-foreground">
                  {md(low.date)}
                </span>
              </dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">After cards</dt>
              <dd>
                <Num className="text-lg">{usd(afterCards)}</Num>
              </dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Net worth</dt>
              <dd>
                <Num className="text-lg">{usd(S.netWorth.value)}</Num>
              </dd>
            </div>
          </dl>
        </div>
        <div className="rounded-xl bg-card px-2 pt-2 pb-1 shadow-[0_0_0_1px_rgb(0_0_0/0.05),0_1px_3px_rgb(0_0_0/0.05)] dark:shadow-[0_0_0_1px_rgb(255_255_255/0.08)]">
          <CashChart points={points} low={low} paydays={paydays} height={230} />
        </div>
      </section>

      <div className="grid grid-cols-2 gap-4">
        <div className="flex flex-col gap-4">
          <Eyebrow>Behind you</Eyebrow>
          <Panel
            title="Day-to-day this month"
            action={
              <span
                className={
                  "text-xs " +
                  (under
                    ? "text-emerald-600 dark:text-emerald-400"
                    : "text-rose-600 dark:text-rose-400")
                }
              >
                {usd(Math.abs(paceDelta))} {under ? "under" : "over"} usual
              </span>
            }
          >
            <div className="flex items-baseline gap-2 px-4">
              <Num className="text-2xl font-medium">{usd(flex.mtd)}</Num>
              <span className="text-xs text-muted-foreground">
                of a usual {usd(flex.usualMonth)}
              </span>
            </div>
            <div className="px-2">
              <PaceChart height={90} />
            </div>
          </Panel>
          <Panel title="Where it went">
            {categories.slice(0, 5).map((c) => (
              <div key={c.name} className="flex items-center gap-3 px-4 py-1.5 text-sm">
                <span className="min-w-0 flex-1 truncate">{c.name}</span>
                <span className="text-xs text-muted-foreground">
                  usual {usd(c.usual)}
                </span>
                <Num className="w-20 text-right">{usd(c.value)}</Num>
              </div>
            ))}
          </Panel>
          <Panel title="Lately">
            {recent.slice(0, 5).map((r, i) => (
              <div key={`${r.date}-${i}`} className="flex items-center gap-3 px-4 py-1.5 text-sm">
                <span className="min-w-0 flex-1 truncate">{r.payee}</span>
                <span className="text-xs text-muted-foreground">{rel(r.date)}</span>
                <Num className="w-20 text-right">{usd(-r.amount, 2)}</Num>
              </div>
            ))}
          </Panel>
        </div>

        <div className="flex flex-col gap-4">
          <Eyebrow>Ahead</Eyebrow>
          <Panel
            title="Scheduled"
            action={<span className="text-xs text-muted-foreground">Cash after</span>}
          >
            {events
              .filter((e) => e.kind !== "info")
              .slice(0, 9)
              .map((e) => (
                <EventRow key={e.id} e={e} />
              ))}
          </Panel>
          <Panel title="Further out">
            <ol className="relative mx-4 mb-2 ml-6 border-l-(length:--hairline) border-border">
              {later.map((k) => (
                <li key={k.date + k.label} className="relative py-1.5 pl-4">
                  <span
                    aria-hidden
                    className="absolute top-3 -left-[4.5px] size-2 rounded-full bg-primary"
                  />
                  <div className="flex items-baseline justify-between gap-3 text-sm">
                    <span className="font-medium">{k.label}</span>
                    <span className="text-xs text-muted-foreground">{md(k.date)}</span>
                  </div>
                  {k.note && (
                    <div className="text-xs text-muted-foreground">{k.note}</div>
                  )}
                </li>
              ))}
            </ol>
          </Panel>
        </div>
      </div>
    </Page>
  )
}
