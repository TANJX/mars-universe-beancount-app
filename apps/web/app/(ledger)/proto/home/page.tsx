"use client"
// PROTO:home (throwaway). This folder is untracked and must never be
// committed: data.ts imports snapshot.local.json (real numbers), and only that
// JSON file is listed in .git/info/exclude, so `git add -A` would pick up the
// rest. Production code must not import from proto/. Home dashboard
// directions behind a picker.
import "./picker.css"

import * as React from "react"

import OverviewPage from "../../overview/page"
import { Brief } from "./v-brief"
import { Horizon } from "./v-horizon"
import { Instruments } from "./v-instruments"
import { Progress } from "./v-progress"
import { SpecVariant } from "./v-spec"

const VARIANTS: { name: string; C: React.ComponentType }[] = [
  { name: "Current", C: OverviewPage },
  { name: "Brief", C: Brief },
  { name: "Instruments", C: Instruments },
  { name: "Horizon", C: Horizon },
  { name: "Progress", C: Progress },
  { name: "Spec", C: SpecVariant },
]

export default function HomeProto() {
  const [index, setIndex] = React.useState(0)
  const [ready, setReady] = React.useState(false)
  const itemRefs = React.useRef<(HTMLButtonElement | null)[]>([])
  const hl = React.useRef<HTMLSpanElement>(null)

  React.useEffect(() => {
    const n = parseInt(new URLSearchParams(location.search).get("v") ?? "", 10)
    if (n >= 1 && n <= VARIANTS.length) setIndex(n - 1)
    const id = requestAnimationFrame(() =>
      requestAnimationFrame(() => setReady(true))
    )
    return () => cancelAnimationFrame(id)
  }, [])

  const select = React.useCallback((i: number) => {
    if (i < 0 || i >= VARIANTS.length) return
    setIndex(i)
    const url = new URL(location.href)
    url.searchParams.set("v", String(i + 1))
    history.replaceState(null, "", url)
  }, [])

  const move = React.useCallback(() => {
    const el = itemRefs.current[index]
    if (!el || !hl.current) return
    hl.current.style.width = `${el.offsetWidth}px`
    hl.current.style.transform = `translateX(${el.offsetLeft}px)`
  }, [index])
  React.useLayoutEffect(move, [move])
  React.useEffect(() => {
    addEventListener("resize", move)
    return () => removeEventListener("resize", move)
  }, [move])

  // Digits only (←/→ belong to other pages' controls).
  React.useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null
      if (
        t &&
        (/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) || t.isContentEditable)
      )
        return
      if (e.metaKey || e.ctrlKey || e.altKey) return
      const n = parseInt(e.key, 10)
      if (n >= 1 && n <= VARIANTS.length) select(n - 1)
    }
    addEventListener("keydown", onKey)
    return () => removeEventListener("keydown", onKey)
  }, [select])

  const V = VARIANTS[index].C
  return (
    <>
      <V key={index} />
      <nav
        className="proto-picker"
        aria-label="Prototype variants"
        data-ready={ready || undefined}
      >
        <span ref={hl} className="proto-picker-highlight" aria-hidden="true" />
        {VARIANTS.map((v, i) => (
          <button
            key={v.name}
            ref={(el) => {
              itemRefs.current[i] = el
            }}
            type="button"
            className="proto-picker-item"
            data-active={i === index || undefined}
            aria-current={i === index ? "true" : undefined}
            onClick={() => select(i)}
          >
            {v.name}
          </button>
        ))}
      </nav>
    </>
  )
}
