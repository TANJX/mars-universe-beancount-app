"use client"
// PROTO:home shared pieces, built from the app's own primitives.
import {
  CalendarClock,
  CreditCard,
  type LucideIcon,
  Sparkles,
  Wallet,
} from "lucide-react"
import type * as React from "react"
import {
  Area,
  AreaChart,
  Line,
  LineChart,
  ReferenceDot,
  ReferenceLine,
  ResponsiveContainer,
  XAxis,
  YAxis,
} from "recharts"

import { Panel } from "@/components/overview/panel"
import { cn } from "@/lib/utils"

import { flex, md, type PlanEvent, rel, usd } from "./data"

export { Panel }

export function Page({
  children,
  className,
}: {
  children: React.ReactNode
  className?: string
}) {
  // pb clears the prototype picker.
  return (
    <div className={cn("flex flex-col gap-4 px-7 pt-2 pb-24", className)}>
      {children}
    </div>
  )
}

export function Eyebrow({ children }: { children: React.ReactNode }) {
  return (
    <div className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
      {children}
    </div>
  )
}

export function Num({
  children,
  className,
}: {
  children: React.ReactNode
  className?: string
}) {
  return (
    <span className={cn("font-mono tracking-tight tabular-nums", className)}>
      {children}
    </span>
  )
}

/** Thin progress meter; `tone` picks the fill. */
export function Meter({
  value,
  tone = "primary",
  className,
  label,
}: {
  value: number
  tone?: "primary" | "pos" | "muted"
  className?: string
  label: string
}) {
  const pct = Math.max(0, Math.min(1, value)) * 100
  return (
    <div
      role="meter"
      aria-label={label}
      aria-valuenow={Math.round(pct)}
      aria-valuemin={0}
      aria-valuemax={100}
      className={cn("h-1.5 overflow-hidden rounded-full bg-muted", className)}
    >
      <div
        className={cn(
          "h-full rounded-full",
          tone === "primary" && "bg-primary",
          tone === "pos" && "bg-emerald-500",
          tone === "muted" && "bg-muted-foreground/50"
        )}
        style={{ width: `${pct}%` }}
      />
    </div>
  )
}

const KIND_ICON: Record<string, LucideIcon> = {
  pay: Wallet,
  card: CreditCard,
  bill: CalendarClock,
  info: Sparkles,
}

/** One plan event row: date, label, amount, running cash. */
export function EventRow({
  e,
  showBalance = true,
}: {
  e: PlanEvent
  showBalance?: boolean
}) {
  const Icon = KIND_ICON[e.kind] ?? CalendarClock
  return (
    <div className="flex items-center gap-3 px-4 py-1.5 text-sm">
      <span className="w-16 shrink-0 text-xs text-muted-foreground">
        {rel(e.date)}
      </span>
      <Icon size={14} className="shrink-0 text-muted-foreground" />
      <span className="min-w-0 flex-1 truncate">
        {e.label}
        {e.note && (
          <span className="text-muted-foreground"> · {e.note}</span>
        )}
      </span>
      {e.kind === "info" ? (
        <span className="text-xs text-muted-foreground">No cash</span>
      ) : (
        <Num
          className={cn(
            "text-sm",
            e.amount > 0 ? "text-emerald-600 dark:text-emerald-400" : ""
          )}
        >
          {e.amount > 0 ? "+" : ""}
          {usd(e.amount, 2)}
        </Num>
      )}
      {showBalance && (
        <Num className="w-20 text-right text-xs text-muted-foreground">
          {usd(e.balance)}
        </Num>
      )}
    </div>
  )
}

/** Month-to-date day-to-day spend against the usual curve. */
export function PaceChart({ height = 120 }: { height?: number }) {
  // Both curves are cumulative, one point per day of the month.
  const data = flex.usualCurve.map((u, i) => ({
    day: i + 1,
    usual: u,
    mtd: i < flex.mtdCurve.length ? flex.mtdCurve[i] : undefined,
  }))
  return (
    <div style={{ height }} className="w-full">
      <ResponsiveContainer>
        <LineChart data={data} margin={{ top: 6, right: 4, bottom: 0, left: 4 }}>
          <XAxis dataKey="day" hide />
          <YAxis hide domain={[0, "dataMax"]} />
          <Line
            dataKey="usual"
            stroke="var(--muted-foreground)"
            strokeOpacity={0.5}
            strokeDasharray="3 3"
            dot={false}
            strokeWidth={1.25}
            isAnimationActive={false}
          />
          <Line
            dataKey="mtd"
            stroke="var(--primary)"
            strokeWidth={2}
            dot={false}
            connectNulls
            isAnimationActive={false}
          />
        </LineChart>
      </ResponsiveContainer>
    </div>
  )
}

export function Spark({
  data,
  dataKey,
  height = 56,
  color = "var(--primary)",
}: {
  data: Record<string, number | string>[]
  dataKey: string
  height?: number
  color?: string
}) {
  const id = `spark-${dataKey}-${height}`
  return (
    <div style={{ height }} className="w-full">
      <ResponsiveContainer>
        <AreaChart data={data} margin={{ top: 4, right: 0, bottom: 0, left: 0 }}>
          <defs>
            <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={color} stopOpacity={0.22} />
              <stop offset="100%" stopColor={color} stopOpacity={0} />
            </linearGradient>
          </defs>
          <YAxis hide domain={["dataMin", "dataMax"]} />
          <Area
            dataKey={dataKey}
            stroke={color}
            strokeWidth={1.75}
            fill={`url(#${id})`}
            isAnimationActive={false}
          />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  )
}

/** Projected cash as a step line with today, low point and paydays. */
export function CashChart({
  points,
  low,
  paydays,
  height = 220,
}: {
  points: { date: string; balance: number }[]
  low: { date: string; balance: number }
  paydays: string[]
  height?: number
}) {
  const ticks = points
    .filter((_, i) => i % 7 === 0)
    .map((p) => p.date)
  return (
    <div style={{ height }} className="w-full">
      <ResponsiveContainer>
        <AreaChart data={points} margin={{ top: 16, right: 12, bottom: 0, left: 12 }}>
          <defs>
            <linearGradient id="cash-fill" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="var(--primary)" stopOpacity={0.16} />
              <stop offset="100%" stopColor="var(--primary)" stopOpacity={0} />
            </linearGradient>
          </defs>
          <XAxis
            dataKey="date"
            ticks={ticks}
            tickFormatter={(d: string) => md(d)}
            tick={{ fontSize: 11, fill: "var(--muted-foreground)" }}
            axisLine={false}
            tickLine={false}
          />
          <YAxis hide domain={[0, "dataMax"]} />
          {paydays.map((d) => (
            <ReferenceLine
              key={d}
              x={d}
              stroke="var(--color-emerald-500)"
              strokeOpacity={0.35}
              strokeDasharray="2 3"
            />
          ))}
          <Area
            type="stepAfter"
            dataKey="balance"
            stroke="var(--primary)"
            strokeWidth={2}
            fill="url(#cash-fill)"
            isAnimationActive={false}
          />
          <ReferenceDot
            x={low.date}
            y={low.balance}
            r={4}
            fill="var(--background)"
            stroke="var(--primary)"
            strokeWidth={2}
            label={{
              value: `Low ${usd(low.balance)}`,
              position: "bottom",
              fontSize: 11,
              fill: "var(--foreground)",
              offset: 10,
            }}
          />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  )
}
