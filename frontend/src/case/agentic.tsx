/**
 * The agentic part of a Change Case: what the agents remember, what they recommend, the jobs they
 * drafted, and the Case Copilot conversation in which the engineer resolves open items.
 *
 * Everything shown comes from the case record or from one /api/case/converse reply. The copilot
 * proposes; the engineer presses a button for anything that changes the case (a clarification,
 * a re-run, a draft, a checkpoint). Case memory lives in this browser only.
 */
import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  Bot, Check, ClipboardList, Compass, Copy, GitCompareArrows, History, Lightbulb, MessagesSquare,
  PencilLine, Plus, RefreshCw, Send, UserRound, X, type LucideIcon,
} from 'lucide-react'
import { cssVar, tint, type Token } from '../theme/palette'
import { Card, SectionLabel } from '../components/ui'
import {
  converse, copilotContext, type CaseMemoryInput, type CaseMemoryResult, type CaseRecord, type CopilotReply,
  type HumanReview, type Job, type Recommendation, type Strength, type Turn, type WorkPackage,
} from './api'
import { Chip, WhyToggle } from './components'
import { shortName } from './run'

const LABEL = 'text-[11px] font-semibold uppercase tracking-widest text-white/45'

/** Work Package card hidden for now; the agent still runs on the server. Set true to show it again. */
export const SHOW_WORK_PACKAGE = false

// ── Case memory (this browser only) ───────────────────────────────────────────

/** What the page remembers from the last run, to say what changed. */
export interface Snapshot {
  run_id: string
  allocation: string | null
  rating: string | null
  recommendation: string | null
  strength: Strength | null
  findings: string[]
  gaps: string[]
  jobs: string[]
}

export interface StoredMemory {
  runs: number
  last_run_at: string | null
  settled: string[]          // texts of checkpoints the engineer marked done in earlier runs
  clarifications: string[]   // answers the engineer gave; sent with every run of this change
  last: Snapshot | null
  previous: Snapshot | null   // the run before `last`, to say what changed
}

const MEMORY_KEY = (assetId: string, changeType: string) => `moc-case-memory:${assetId}:${changeType}`
const emptyMemory = (): StoredMemory => ({ runs: 0, last_run_at: null, settled: [], clarifications: [], last: null, previous: null })

export function loadMemory(assetId: string, changeType: string): StoredMemory {
  try {
    const raw = localStorage.getItem(MEMORY_KEY(assetId, changeType))
    return raw ? { ...emptyMemory(), ...JSON.parse(raw) } : emptyMemory()
  } catch {
    return emptyMemory()
  }
}

export function saveMemory(assetId: string, changeType: string, m: StoredMemory) {
  try {
    localStorage.setItem(MEMORY_KEY(assetId, changeType), JSON.stringify(m))
  } catch { /* storage unavailable: memory lasts for this page only */ }
}

export const memoryInput = (m: StoredMemory): CaseMemoryInput | null =>
  m.runs ? { prior_runs: m.runs, last_run_at: m.last_run_at, settled: m.settled.slice(-30).map(s => s.slice(0, 300)) } : null

export function snapshot(c: CaseRecord): Snapshot {
  const why = c.why_trust
  return {
    run_id: c.run_id,
    allocation: c.who_decides?.result?.allocation_label ?? null,
    rating: c.what_happens.risk.overall_rating,
    recommendation: c.what_happens.recommendation?.title ?? null,
    strength: c.what_happens.recommendation?.strength ?? null,
    findings: why.findings.map(f => f.statement),
    gaps: [...why.missing, ...why.uncertainties, ...why.assumptions].map(g => g.text),
    jobs: SHOW_WORK_PACKAGE ? (c.what_happens.work_package?.jobs ?? []).map(j => j.title) : [],
  }
}

export interface Change { text: string; tone: Token }

/** Plain-language differences between two runs of the same change. */
export function diffSnapshots(prev: Snapshot, next: Snapshot): Change[] {
  const out: Change[] = []
  const moved = (label: string, a: string | null, b: string | null, tone: Token) => {
    if (a !== b) out.push({ text: `${label}: ${a ?? 'none'} is now ${b ?? 'none'}.`, tone })
  }
  moved('Who decides', prev.allocation, next.allocation, 'accent2')
  moved('Overall risk', prev.rating, next.rating, 'warn')
  moved('Recommended course of action', prev.recommendation, next.recommendation, 'accent')
  if (prev.recommendation === next.recommendation) moved('Recommendation strength', prev.strength, next.strength, 'accent')
  const gone = (a: string[], b: string[]) => a.filter(x => !b.includes(x))
  const closed = gone(prev.gaps, next.gaps)
  const opened = gone(next.gaps, prev.gaps)
  if (closed.length) out.push({ text: `${closed.length} gap(s) closed: ${closed.slice(0, 2).join(' ')}`, tone: 'ok' })
  if (opened.length) out.push({ text: `${opened.length} new gap(s): ${opened.slice(0, 2).join(' ')}`, tone: 'warn' })
  const added = gone(next.jobs, prev.jobs)
  const dropped = gone(prev.jobs, next.jobs)
  if (added.length) out.push({ text: `New job(s): ${added.join('; ')}.`, tone: 'accent' })
  if (dropped.length) out.push({ text: `No longer needed: ${dropped.join('; ')}.`, tone: 'ok' })
  const newFindings = gone(next.findings, prev.findings).length
  const oldFindings = gone(prev.findings, next.findings).length
  if (newFindings || oldFindings) out.push({ text: `${newFindings} finding(s) added and ${oldFindings} removed.`, tone: 'slate' })
  return out
}

export function ChangedSinceLastRun({ changes, runs, previousRunId }: { changes: Change[]; runs: number; previousRunId: string }) {
  return (
    <Card className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <GitCompareArrows className="h-4 w-4 text-accent" strokeWidth={1.75} aria-hidden />
          <SectionLabel>Changed since the last run</SectionLabel>
        </div>
        <span className="text-[11px] text-white/40">Run {runs} of this change · compared with case {previousRunId}</span>
      </div>
      {changes.length ? (
        <ul className="space-y-1">
          {changes.map((d, i) => (
            <li key={i} className="flex items-start gap-2 text-sm text-white/75">
              <span className="mt-[7px] h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: cssVar(d.tone) }} aria-hidden />
              {d.text}
            </li>
          ))}
        </ul>
      ) : <p className="text-sm text-white/55">The agents reached the same result as last time.</p>}
    </Card>
  )
}

// ── Recommended course of action ──────────────────────────────────────────────
const STRENGTH: Record<Strength, { label: string; tone: Token }> = {
  strong: { label: 'Strong recommendation', tone: 'ok' },
  moderate: { label: 'Moderate recommendation', tone: 'warn' },
  weak: { label: 'Weak recommendation', tone: 'danger' },
}

export function RecommendationCard({ rec, why }: { rec: Recommendation; why: CaseRecord['why_trust'] }) {
  const s = STRENGTH[rec.strength]
  const best = rec.options.find(o => o.id === rec.recommended) ?? rec.options[0]
  return (
    <Card className="space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex items-start gap-2.5">
          <Compass className="mt-0.5 h-5 w-5 shrink-0" style={{ color: cssVar('accent') }} strokeWidth={1.75} aria-hidden />
          <div>
            <SectionLabel>Recommended course of action</SectionLabel>
            <div className="text-base font-bold text-white">{rec.recommended} · {rec.title}</div>
          </div>
        </div>
        <Chip tone={s.tone}>{s.label}</Chip>
      </div>
      <p className="text-sm text-white/60">{rec.strength_reason}</p>
      {best && (
        <div>
          <div className={`${LABEL} mb-1`}>What to do</div>
          <ol className="list-decimal space-y-0.5 pl-5 text-sm text-white/75">
            {best.actions.map(a => <li key={a}>{a}</li>)}
          </ol>
        </div>
      )}
      <div className="overflow-x-auto">
        <table className="w-full text-left text-xs">
          <caption className={`${LABEL} mb-1 text-left`}>Options compared (lower score is better)</caption>
          <thead className="text-white/40">
            <tr>
              <th className="py-1 pr-2 font-semibold">Option</th>
              <th className="py-1 pr-2 font-semibold tabular-nums">Score</th>
              <th className="py-1 pr-2 font-semibold">Residual risk</th>
              <th className="py-1 pr-2 font-semibold">Downtime</th>
              <th className="py-1 pr-2 font-semibold">Delay</th>
              <th className="py-1 font-semibold">Open items</th>
            </tr>
          </thead>
          <tbody>
            {rec.options.map(o => {
              const on = o.id === rec.recommended
              return (
                <tr key={o.id} className="border-t border-white/5 align-top" style={on ? { background: tint('accent', 8) } : undefined}>
                  <td className="py-1.5 pr-2">
                    <div className={on ? 'font-semibold text-white' : 'text-white/75'}>{o.id} · {o.title}</div>
                    <div className="text-[11px] text-white/40">{o.offered_because}</div>
                  </td>
                  <td className="py-1.5 pr-2 tabular-nums text-white/80">{o.score}</td>
                  <td className="py-1.5 pr-2 tabular-nums text-white/65">{o.residual_risk}</td>
                  <td className="py-1.5 pr-2 tabular-nums text-white/65">{o.downtime_points}</td>
                  <td className="py-1.5 pr-2 tabular-nums text-white/65">{o.delay}</td>
                  <td className="py-1.5 tabular-nums text-white/65">{o.open_items}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      {rec.what_would_change.length > 0 && (
        <div>
          <div className={`${LABEL} mb-1`}>What would change this recommendation</div>
          <ul className="list-disc space-y-0.5 pl-5 text-sm text-white/65">
            {rec.what_would_change.map(w => <li key={w}>{w}</li>)}
          </ul>
        </div>
      )}
      <p className="text-[11px] text-white/40">
        Ranked by fixed rules and weights (one configuration file), not by a language model. Who decides
        {rec.allocation ? <> stays <b className="text-white/60">{rec.allocation}</b></> : null}, from the allocation model alone. A person chooses the course of action.
      </p>
      <WhyToggle why={why} focus={['recommendation']} label="Why this course of action?" />
    </Card>
  )
}

// ── Work package ──────────────────────────────────────────────────────────────
export function WorkPackageCard({ wp, review, onToggle, onDraft, names, why }: {
  wp: WorkPackage; review: HumanReview; onToggle: (id: string) => void; onDraft: (id: string, draft: string | null) => void
  names: Record<string, string>; why: CaseRecord['why_trust']
}) {
  const done = wp.jobs.filter(j => review.checked.includes(j.id)).length
  return (
    <Card className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <ClipboardList className="h-4 w-4 text-accent" strokeWidth={1.75} aria-hidden />
          <SectionLabel>Work package · {wp.count} jobs drafted in parallel</SectionLabel>
        </div>
        <span className="text-xs tabular-nums text-white/50">{done} / {wp.count} done</span>
      </div>
      <ul className="space-y-2">
        {wp.jobs.map(j => (
          <JobRow key={j.id} job={j} done={review.checked.includes(j.id)} edited={review.drafts?.[j.id]}
            onToggle={() => onToggle(j.id)} onReset={() => onDraft(j.id, null)} names={names} />
        ))}
      </ul>
      <p className="text-[11px] text-white/40">
        Drafts are filled from the case by fixed templates and are never sent. Copy each one into your own system once you have checked it.
      </p>
      <WhyToggle why={why} focus={['work_package']} label="Why these jobs?" />
    </Card>
  )
}

function JobRow({ job, done, edited, onToggle, onReset, names }: {
  job: Job; done: boolean; edited?: string; onToggle: () => void; onReset: () => void; names: Record<string, string>
}) {
  const [copied, setCopied] = useState(false)
  const text = edited ?? job.draft
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    } catch { /* clipboard blocked: the draft is still selectable */ }
  }
  return (
    <li className="rounded-xl border border-white/8 p-3">
      <div className="flex items-start gap-3">
        <input type="checkbox" checked={done} onChange={onToggle} aria-label={`Mark job "${job.title}" as done`}
          className="mt-1 h-4 w-4 shrink-0 accent-[var(--color-accent)]" />
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="tabular-nums text-[11px] text-white/35">{job.id}</span>
            <span className={`text-sm font-semibold ${done ? 'text-white/45 line-through' : 'text-white/90'}`}>{job.title}</span>
            <Chip tone="accent2">{job.owner_role}</Chip>
            <Chip tone="slate">{job.when}</Chip>
            {edited !== undefined && <Chip tone="highlight" icon={PencilLine}>Edited in conversation</Chip>}
          </div>
          <div className="text-xs text-white/55">{job.why}</div>
          <div className="text-[11px] text-white/35">From {job.from_agents.map(a => shortName(names[a] ?? a)).join(', ')}</div>
          <details className="group">
            <summary className="no-print cursor-pointer list-none text-xs font-semibold text-accent hover:text-accent-soft">Show the draft</summary>
            <pre className="mt-2 whitespace-pre-wrap rounded-lg border border-white/8 bg-white/[0.03] p-2.5 font-sans text-xs text-white/75">{text}</pre>
            <div className="no-print mt-1.5 flex gap-3">
              <button type="button" onClick={copy} className="inline-flex items-center gap-1 text-xs font-semibold text-accent hover:text-accent-soft">
                {copied ? <Check className="h-3.5 w-3.5" strokeWidth={2} aria-hidden /> : <Copy className="h-3.5 w-3.5" strokeWidth={2} aria-hidden />}
                {copied ? 'Copied' : 'Copy draft'}
              </button>
              {edited !== undefined && (
                <button type="button" onClick={onReset} className="text-xs font-semibold text-white/50 hover:text-white/80">Restore the agent&apos;s draft</button>
              )}
            </div>
          </details>
        </div>
      </div>
    </li>
  )
}

// ── Learned from past changes ─────────────────────────────────────────────────
export function MemoryCard({ memory, why }: { memory: CaseMemoryResult; why: CaseRecord['why_trust'] }) {
  const s = memory.summary
  const lessons = memory.past.flatMap(p => p.lessons.map(t => ({ moc: p.moc_id, text: t }))).slice(0, 4)
  return (
    <Card className="space-y-3">
      <div className="flex items-center gap-2">
        <History className="h-4 w-4 text-accent" strokeWidth={1.75} aria-hidden />
        <SectionLabel>Learned from past changes</SectionLabel>
      </div>
      {s && memory.past.length ? (
        <>
          <div className="flex flex-wrap gap-2 text-xs">
            <Chip tone="accent">{s.count} relevant past {s.count === 1 ? 'change' : 'changes'}</Chip>
            {s.cost_overrun_pct != null && (
              <Chip tone={s.cost_overrun_pct > 0 ? 'warn' : 'ok'}>Cost {s.cost_overrun_pct > 0 ? 'over' : 'under'} estimate by {Math.abs(s.cost_overrun_pct)}% on average</Chip>
            )}
            {s.manhours_overrun_pct != null && (
              <Chip tone={s.manhours_overrun_pct > 0 ? 'warn' : 'ok'}>Man-hours {s.manhours_overrun_pct > 0 ? 'over' : 'under'} by {Math.abs(s.manhours_overrun_pct)}%</Chip>
            )}
            {s.rework > 0 && <Chip tone="warn">{s.rework} needed rework</Chip>}
            {s.incidents > 0 && <Chip tone="danger">{s.incidents} related {s.incidents === 1 ? 'incident' : 'incidents'}</Chip>}
          </div>
          <ul className="space-y-1">
            {memory.past.map(p => (
              <li key={p.moc_id} className="flex flex-wrap items-baseline justify-between gap-2 border-b border-white/5 py-1 text-sm">
                <span className="text-white/70"><span className="tabular-nums text-accent mr-2">{p.moc_id}</span>{p.title}</span>
                <span className="text-[11px] text-white/40">{p.why.join(', ')}</span>
              </li>
            ))}
          </ul>
          {s.delays.length > 0 && (
            <div className="text-xs text-white/60">
              <b className="text-white/75">Delays seen before:</b> {s.delays.map(d => `${d.reason.replace(/\.$/, '')} (${d.moc_id}, +${d.hours} h)`).join('; ')}.
            </div>
          )}
          {lessons.length > 0 && (
            <ul className="space-y-1">
              {lessons.map(l => (
                <li key={`${l.moc}-${l.text}`} className="flex items-start gap-2 text-sm text-white/70">
                  <Lightbulb className="mt-0.5 h-3.5 w-3.5 shrink-0" style={{ color: cssVar('highlight') }} strokeWidth={2} aria-hidden />
                  <span>{l.text} <span className="text-white/35">({l.moc})</span></span>
                </li>
              ))}
            </ul>
          )}
        </>
      ) : <p className="text-sm text-white/55">No past change on this asset, of this type or with a similar description is recorded in the knowledge graph.</p>}
      {memory.case.prior_runs > 0 && (
        <p className="text-xs text-white/55">
          This change has been assessed {memory.case.prior_runs} {memory.case.prior_runs === 1 ? 'time' : 'times'} before in this browser
          {memory.case.settled.length ? `; you settled ${memory.case.settled.length} item(s) then` : ''}
          {memory.case.clarifications.length ? `; ${memory.case.clarifications.length} clarification(s) are included` : ''}.
        </p>
      )}
      <WhyToggle why={why} focus={['memory']} label="Why these lessons?" />
    </Card>
  )
}

// ── Case Copilot ──────────────────────────────────────────────────────────────
type Msg =
  | { id: number; role: 'agent'; agent: string; text: string; tone: Token }
  | { id: number; role: 'engineer'; text: string }
  | { id: number; role: 'copilot'; reply: CopilotReply }
  | { id: number; role: 'error'; text: string }

let msgId = 1

/** The agents' opening messages: what they need from the engineer, derived from the case. */
function opening(c: CaseRecord, review: HumanReview): Msg[] {
  const why = c.why_trust
  const w = c.what_happens
  const out: Msg[] = []
  for (const q of (w.intake?.questions ?? []).slice(0, 3)) out.push({ id: msgId++, role: 'agent', agent: 'intake', text: q, tone: 'warn' })
  for (const f of why.conflicts.slice(0, 2)) out.push({ id: msgId++, role: 'agent', agent: 'verifier', text: `Conflict to resolve: ${f.statement} [${f.id}]`, tone: 'danger' })
  const open = why.checkpoints.filter(k => k.kind === 'verification' && !review.checked.includes(k.id)).slice(0, 2)
  for (const k of open) out.push({ id: msgId++, role: 'agent', agent: k.raised_by, text: `Please confirm: ${k.what} (${k.role}) [${k.id}]`, tone: 'accent2' })
  if (w.recommendation) {
    out.push({ id: msgId++, role: 'agent', agent: 'recommendation', tone: 'accent',
      text: `I recommend ${w.recommendation.recommended}: ${w.recommendation.title} (${w.recommendation.strength}). Ask me why, or what would change it.` })
  }
  if (SHOW_WORK_PACKAGE && w.work_package?.count) {
    out.push({ id: msgId++, role: 'agent', agent: 'work_package', tone: 'accent',
      text: `I drafted ${w.work_package.count} jobs for ${w.work_package.owners.length} owner roles. Ask me to change any draft.` })
  }
  return out
}

const QUICK = ['Why this recommendation?', 'Who should decide, and why?', 'What did past changes teach us?', 'What should I do first?']

export function CopilotPanel({ c, review, jobs, names, pending, running, onClarify, onResolve, onDraft, onRerun }: {
  c: CaseRecord | null; review: HumanReview; jobs: Job[]; names: Record<string, string>; pending: string[]; running: boolean
  onClarify: (text: string) => void; onResolve: (id: string) => void; onDraft: (id: string, draft: string) => void; onRerun: () => void
}) {
  const [thread, setThread] = useState<Msg[]>([])
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [applied, setApplied] = useState<Set<number>>(new Set())
  const end = useRef<HTMLLIElement>(null)

  // A new case starts a new conversation with the agents' open items.
  useEffect(() => {
    setThread(c ? opening(c, review) : [])
    setApplied(new Set())
  }, [c?.run_id]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { end.current?.scrollIntoView({ block: 'nearest' }) }, [thread.length])

  const lookup = useMemo(() => {
    const m = new Map<string, string>()
    if (!c) return m
    for (const f of c.why_trust.findings) m.set(f.id, f.statement)
    for (const k of c.why_trust.checkpoints) m.set(k.id, k.what)
    for (const j of jobs) m.set(j.id, j.title)
    return m
  }, [c, jobs])

  if (!c) {
    return (
      <div>
        <div className={`${LABEL} mb-2`}>Case Copilot</div>
        <p className="text-xs text-white/45">Assess a change, then talk to the agents here: answer their questions, ask why, and re-run with what you add.</p>
      </div>
    )
  }

  const send = async (message: string) => {
    const m = message.trim()
    if (!m || busy || running) return
    const history: Turn[] = thread.flatMap((x): Turn[] =>
      x.role === 'engineer' ? [{ role: 'engineer', text: x.text.slice(0, 1500) }]
        : x.role === 'copilot' ? [{ role: 'copilot', text: x.reply.text.slice(0, 1500) }] : []).slice(-12)
    setThread(t => [...t, { id: msgId++, role: 'engineer', text: m }])
    setText('')
    setBusy(true)
    try {
      const reply = await converse({ request: c.request, context: copilotContext(c, jobs), message: m.slice(0, 1000), history })
      setThread(t => [...t, { id: msgId++, role: 'copilot', reply }])
    } catch (err) {
      setThread(t => [...t, { id: msgId++, role: 'error', text: err instanceof Error ? err.message : 'The copilot could not answer.' }])
    } finally {
      setBusy(false)
    }
  }

  const apply = (id: number, fn: () => void) => { fn(); setApplied(s => new Set(s).add(id)) }

  return (
    <div className="space-y-3">
      <div className="flex items-center gap-2">
        <MessagesSquare className="h-4 w-4 text-accent" strokeWidth={1.75} aria-hidden />
        <div className={LABEL}>Case Copilot</div>
      </div>

      <ul className="max-h-[420px] space-y-2.5 overflow-y-auto pr-1" aria-live="polite">
        {thread.map(m => (
          <li key={m.id}>
            {m.role === 'agent' && (
              <Bubble tone={m.tone} who={shortName(names[m.agent] ?? m.agent)} icon={Bot}>{m.text}</Bubble>
            )}
            {m.role === 'engineer' && (
              <div className="ml-6 rounded-xl border border-white/10 bg-white/[0.05] px-3 py-2 text-[12px] text-white/85">
                <div className="mb-0.5 flex items-center gap-1 text-[10px] font-semibold text-white/40"><UserRound className="h-3 w-3" strokeWidth={2} aria-hidden />You</div>
                {m.text}
              </div>
            )}
            {m.role === 'error' && <Bubble tone="danger" who="Copilot" icon={Bot}>{m.text}</Bubble>}
            {m.role === 'copilot' && (
              <Bubble tone={m.reply.grounded ? 'accent' : 'slate'} who="Copilot" icon={Bot}>
                <div>{m.reply.text}</div>
                {(m.reply.cites.length > 0 || m.reply.unverified_cites.length > 0) && (
                  <div className="mt-1.5 flex flex-wrap gap-1">
                    {m.reply.cites.map(id => <Chip key={id} tone="ok" title={lookup.get(id)}>{id}</Chip>)}
                    {m.reply.unverified_cites.map(id => <Chip key={id} tone="warn" title="Not in this case">{id} unverified</Chip>)}
                  </div>
                )}
                {m.reply.action === 'clarify' && m.reply.clarification && (
                  <Proposal label="Clarification" text={m.reply.clarification} done={applied.has(m.id) || pending.includes(m.reply.clarification)}
                    button="Add to the request" doneText="Added. Press Apply and re-run."
                    onApply={() => apply(m.id, () => onClarify(m.reply.clarification))} />
                )}
                {m.reply.action === 'draft' && m.reply.job_id && (
                  <Proposal label={`New draft for ${m.reply.job_id}`} text={m.reply.draft} done={applied.has(m.id)}
                    button="Use this draft" doneText="The job now uses this draft."
                    onApply={() => apply(m.id, () => onDraft(m.reply.job_id, m.reply.draft))} />
                )}
                {m.reply.action === 'resolve' && m.reply.checkpoint_id && (
                  <Proposal label={`Checkpoint ${m.reply.checkpoint_id}`} text={lookup.get(m.reply.checkpoint_id) ?? ''}
                    done={applied.has(m.id) || review.checked.includes(m.reply.checkpoint_id)}
                    button="Mark done" doneText="Marked done in your review."
                    onApply={() => apply(m.id, () => onResolve(m.reply.checkpoint_id))} />
                )}
                {m.reply.notes.map(n => <div key={n} className="mt-1 text-[10px] text-white/45">{n}</div>)}
                {m.reply.llm_status === 'unavailable' && (
                  <div className="mt-1 text-[10px]" style={{ color: cssVar('warn') }}>Rule-based reply: the AI service is unavailable.</div>
                )}
              </Bubble>
            )}
          </li>
        ))}
        {busy && <li className="text-[11px] text-white/45">The copilot is reading the case…</li>}
        <li ref={end} aria-hidden />
      </ul>

      {pending.length > 0 && (
        <div className="rounded-xl border p-2.5 space-y-2" style={{ borderColor: tint('accent', 40), background: tint('accent', 8) }}>
          <div className="text-[11px] text-white/70">{pending.length} new clarification(s) are ready. The agents reassess the change with them.</div>
          <button type="button" onClick={onRerun} disabled={running}
            className="moc-btn-primary inline-flex w-full items-center justify-center gap-2 rounded-xl px-3 py-2 text-xs font-semibold text-white disabled:opacity-50">
            <RefreshCw className={`h-3.5 w-3.5 ${running ? 'animate-spin' : ''}`} strokeWidth={2} aria-hidden />
            {running ? 'Agents re-running…' : 'Apply and re-run'}
          </button>
        </div>
      )}

      <div className="flex flex-wrap gap-1.5">
        {QUICK.map(q => (
          <button key={q} type="button" onClick={() => send(q)} disabled={busy || running}
            className="rounded-full border border-white/10 px-2.5 py-1 text-[11px] text-white/60 hover:border-accent/50 hover:text-white disabled:opacity-40">
            {q}
          </button>
        ))}
      </div>

      <form className="flex items-end gap-2" onSubmit={e => { e.preventDefault(); void send(text) }}>
        <textarea value={text} onChange={e => setText(e.target.value)} rows={2} maxLength={1000}
          onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); void send(text) } }}
          placeholder="Answer a question, add a fact, or ask why"
          aria-label="Message to the agents"
          className="moc-input-glass min-w-0 flex-1 resize-none rounded-xl px-3 py-2 text-xs text-white placeholder-white/30 focus:outline-none" />
        <button type="submit" disabled={!text.trim() || busy || running} aria-label="Send"
          className="moc-btn-primary rounded-xl p-2.5 text-white disabled:opacity-40">
          <Send className="h-4 w-4" strokeWidth={2} />
        </button>
      </form>
      <p className="text-[10px] text-white/35">
        One language-model call per message. The copilot cites the case, cannot change who decides, and changes nothing until you press a button.
      </p>
    </div>
  )
}

function Bubble({ tone, who, icon: Icon, children }: { tone: Token; who: string; icon: LucideIcon; children: React.ReactNode }) {
  return (
    <div className="mr-6 rounded-xl border px-3 py-2 text-[12px] leading-snug text-white/80"
      style={{ borderColor: tint(tone, 30), background: tint(tone, 7) }}>
      <div className="mb-0.5 flex items-center gap-1 text-[10px] font-semibold" style={{ color: cssVar(tone) }}>
        <Icon className="h-3 w-3" strokeWidth={2} aria-hidden />{who}
      </div>
      {children}
    </div>
  )
}

function Proposal({ label, text, button, doneText, done, onApply }: {
  label: string; text: string; button: string; doneText: string; done: boolean; onApply: () => void
}) {
  return (
    <div className="mt-2 rounded-lg border border-white/10 bg-white/[0.03] p-2">
      <div className="text-[10px] font-semibold uppercase tracking-wider text-white/40">{label}</div>
      {text && <div className="mt-0.5 max-h-32 overflow-y-auto whitespace-pre-wrap text-[11px] text-white/75">{text}</div>}
      {done ? (
        <div className="mt-1.5 inline-flex items-center gap-1 text-[11px]" style={{ color: cssVar('ok') }}>
          <Check className="h-3 w-3" strokeWidth={2} aria-hidden />{doneText}
        </div>
      ) : (
        <button type="button" onClick={onApply} className="mt-1.5 inline-flex items-center gap-1 text-[11px] font-semibold text-accent hover:text-accent-soft">
          <Plus className="h-3 w-3" strokeWidth={2} aria-hidden />{button}
        </button>
      )}
    </div>
  )
}

/** The clarifications attached to the next run, each removable. */
export function ClarificationList({ items, applied, onRemove }: { items: string[]; applied: string[]; onRemove: (t: string) => void }) {
  if (!items.length) return null
  return (
    <div>
      <div className={`${LABEL} mb-1`}>Clarifications sent with the change</div>
      <ul className="space-y-1">
        {items.map(t => (
          <li key={t} className="flex items-start gap-2 text-xs text-white/70">
            <span className="flex-1">{t}</span>
            {!applied.includes(t) && <Chip tone="accent">new</Chip>}
            <button type="button" onClick={() => onRemove(t)} aria-label="Remove this clarification" className="text-white/40 hover:text-white">
              <X className="h-3.5 w-3.5" strokeWidth={2} />
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}
