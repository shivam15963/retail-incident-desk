import React, { useCallback, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import GuidedDemo from './guided-demo'
import {
  assigneeName, DEFAULT_DEMO_USERNAME, supportTierLabel, supportTierName, TICKET_ACTION_LABELS, TICKET_STATUS,
} from './wording'
import './styles.css'

const SERVICES = ['storefront', 'checkout', 'payments', 'inventory', 'orders']
const STATUS = Object.keys(TICKET_STATUS)
const NOW = () => new Date().toISOString()
const label = (value) => value?.replaceAll('_', ' ').replace(/^./, (letter) => letter.toUpperCase())
const time = (value) => value ? new Date(value).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : '—'
const percent = (value) => new Intl.NumberFormat(undefined, { style: 'percent', maximumFractionDigits: 1 }).format(value)
const identifier = () => crypto.randomUUID()
const emptyTicket = { summary: '', description: '', logs: '', service: 'checkout', environment: 'production',
  impact: 2, urgency: 2, tier: 1 }

function useLiveClock(active) {
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    if (!active) return
    const update = () => setNow(Date.now())
    update()
    const timer = window.setInterval(update, 1000)
    return () => window.clearInterval(timer)
  }, [active])
  return now
}

function formatDuration(seconds) {
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor(seconds / 60) % 60
  const remainder = seconds % 60
  return hours ? `${hours}h ${minutes}m ${remainder}s` : minutes ? `${minutes}m ${remainder}s` : `${remainder}s`
}

async function api(path, { body, method = 'GET', csrf, key, signal } = {}) {
  const headers = { Accept: 'application/json' }
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  if (csrf) headers['X-CSRF-Token'] = csrf
  if (key) headers['Idempotency-Key'] = key
  const response = await fetch('/api/v1' + path, { method, headers, signal,
    body: body === undefined ? undefined : JSON.stringify(body) })
  const result = await response.json()
  if (!response.ok) {
    const message = typeof result.detail === 'string' ? result.detail :
      result.detail?.map?.(item => item.msg).join('. ') || 'The request failed.'
    throw Object.assign(new Error(message), { status: response.status })
  }
  return result
}

function Badge({ children, tone = '' }) {
  return <span className={'badge ' + tone}>{children}</span>
}

function DeadlineBadge({ ticket, now }) {
  if (ticket.first_resolved_at) {
    const late = ticket.sla_state === 'breached'
    return <Badge tone={late ? 'warn' : 'good'}>{late ? 'Resolved late' : 'Resolved on time'}</Badge>
  }
  const remaining = Date.parse(ticket.deadline) - now
  if (!Number.isFinite(remaining)) return <Badge>Deadline unavailable</Badge>
  const overdue = remaining < 0
  const duration = formatDuration(Math.ceil(Math.abs(remaining) / 1000))
  return <span className="deadline-countdown" role="timer" title={time(ticket.deadline)}>
    <Badge tone={overdue ? 'warn' : ''}>{duration} {overdue ? 'overdue' : 'remaining'}</Badge>
  </span>
}

function ErrorPanel({ error }) {
  return error ? <p className="error" role="alert">{error}</p> : null
}

function useAction(session, onSuccess) {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const run = async (path, body, method = 'POST', keyed = false) => {
    setBusy(true)
    setError('')
    try {
      const result = await api(path, { method, body, csrf: session.csrf, key: keyed ? identifier() : undefined })
      await onSuccess?.(result)
    } catch (failure) {
      setError(failure.message)
    } finally {
      setBusy(false)
    }
  }
  return { run, busy, error }
}

function Login({ onLogin }) {
  const [form, setForm] = useState({ username: DEFAULT_DEMO_USERNAME, password: '' })
  const { run, busy, error } = useAction({}, onLogin)
  return <main className="login-page">
    <div className="login-card">
      <div className="brand-icon" aria-hidden="true">R</div>
      <h1>Retail Incident Desk</h1>
      <p>Sign in to triage incidents and investigate operational evidence.</p>
      <form onSubmit={(event) => { event.preventDefault(); run('/sessions', form) }}>
        <label>Username<input autoComplete="username" required value={form.username}
          onChange={(e) => setForm({ ...form, username: e.target.value })} /></label>
        <label>Password<input type="password" autoComplete="current-password" required value={form.password}
          onChange={(e) => setForm({ ...form, password: e.target.value })} /></label>
        <ErrorPanel error={error} />
        <button className="primary" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
      </form>
    </div>
  </main>
}

function TicketForm({ ticket, session, done, cancel }) {
  const [form, setForm] = useState(() => ticket
    ? Object.fromEntries(Object.keys(emptyTicket).map(key => [key, ticket[key]]))
    : emptyTicket)
  const { busy, error, run } = useAction(session, done)
  const [showRouting, setShowRouting] = useState(Boolean(ticket?.logs || (ticket && ticket.environment !== 'production')))
  const change = (key, value) => setForm((old) => ({ ...old, [key]: value }))
  return <form className="stack panel" onSubmit={event => {
    event.preventDefault()
    run(ticket ? '/tickets/' + ticket.key : '/tickets',
      ticket ? { ...form, version: ticket.version } : form, ticket ? 'PATCH' : 'POST', !ticket)
  }}>
    <label>Summary<input autoFocus required maxLength={180} value={form.summary}
      placeholder="For example, checkout gets stuck after clicking Pay"
      onChange={e => change('summary', e.target.value)} /></label>
    <label>What happened? <textarea aria-label="Description" rows={3} maxLength={5000} value={form.description}
      placeholder="Who is affected? What were they trying to do?"
      onChange={e => change('description', e.target.value)} /></label>
    <div className="form-grid">
      <label>Service<select value={form.service} onChange={e => change('service', e.target.value)}>
        {SERVICES.map(item => <option value={item} key={item}>{label(item)}</option>)}</select></label>
      {['impact', 'urgency'].map(key => <label key={key}>{label(key)}<select value={form[key]}
        onChange={e => change(key, Number(e.target.value))}>
        <option value={1}>High</option><option value={2}>Medium</option><option value={3}>Low</option></select></label>)}
    </div>
    <details className="disclosure" open={showRouting} onToggle={event => setShowRouting(event.currentTarget.open)}>
      <summary>Logs and routing</summary>
      <div className="form-grid extra-fields">
        <label>Environment<select value={form.environment} onChange={e => change('environment', e.target.value)}>
          <option value="production">Production</option><option value="staging">Staging</option></select></label>
        {!ticket && <label>Initial support tier<select value={form.tier} onChange={e => change('tier', Number(e.target.value))}>
          {[1, 2, 3].map(tier => <option value={tier} key={tier}>{supportTierLabel(tier)}</option>)}</select></label>}
      </div>
      <label>Log excerpt<textarea rows={3} maxLength={3000} value={form.logs}
        onChange={e => change('logs', e.target.value)} /></label>
    </details>
    <ErrorPanel error={error} />
    <div className="actions"><button type="submit" className="primary" disabled={busy}>
      {ticket ? 'Save changes' : 'Create incident'}</button><button type="button" onClick={cancel}>Cancel</button></div>
  </form>
}

function Queue({ openTicket, create, runDemo }) {
  const [filters, setFilters] = useState({ q: '', service: '', status: '', priority: '', band: '', assignee: '', sla: '' })
  const [result, setResult] = useState(null)
  const [users, setUsers] = useState([])
  const [showFilters, setShowFilters] = useState(false)
  const [error, setError] = useState('')
  const [page, setPage] = useState([null])
  const now = useLiveClock(result?.items.some(ticket => !ticket.first_resolved_at) ?? false)
  const change = (key, value) => { setPage([null]); setFilters(old => ({ ...old, [key]: value })) }
  useEffect(() => { api('/users').then(setUsers).catch(() => {}) }, [])
  useEffect(() => {
    const controller = new AbortController()
    const params = new URLSearchParams(Object.entries(filters).filter(([, value]) => value))
    if (page.at(-1)) params.set('before', page.at(-1))
    const refresh = () => api('/tickets?' + params, { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) { setResult(data); setError('') } })
      .catch(failure => { if (failure.name !== 'AbortError') setError(failure.message) })
    const initial = setTimeout(refresh, 170)
    const timer = setInterval(refresh, 5000)
    return () => { clearTimeout(initial); clearInterval(timer); controller.abort() }
  }, [filters, page])
  const options = [
    ['service', 'All services', SERVICES], ['status', 'Any status', STATUS],
    ['priority', 'Any priority', ['P1', 'P2', 'P3', 'P4']],
    ['band', 'Any risk', ['high', 'low', 'pending', 'unavailable', 'ineligible']],
    ['sla', 'Any deadline status', ['due', 'overdue', 'met', 'breached']],
  ]
  return <>
    <header className="page-heading"><div><h1>Incident queue</h1>
      <p>Open a ticket to see what needs attention and what to do next.</p></div>
      <div className="actions">
        <button onClick={runDemo}>Run guided demo</button>
        <button className="primary" onClick={create}>+ New incident</button>
      </div></header>
    <section className="panel queue">
      <div className="filters quick-filters">
        <input placeholder="Search incidents…" aria-label="Search incidents" value={filters.q}
          onChange={e => change('q', e.target.value)} />
        <button aria-pressed={filters.band === 'high'} onClick={() => change('band', filters.band === 'high' ? '' : 'high')}>
          High risk
        </button>
        <button aria-expanded={showFilters} aria-controls="queue-filters" onClick={() => setShowFilters(!showFilters)}>
          {showFilters ? 'Hide filters' : 'More filters'}
        </button>
      </div>
      <div className="filters" id="queue-filters" hidden={!showFilters}>
        {options.map(([key, placeholder, values]) => <select key={key} aria-label={placeholder} value={filters[key]}
          onChange={e => change(key, e.target.value)}>
          <option value="">{placeholder}</option>
          {values.map(item => <option key={item} value={item}>{key === 'status' ? TICKET_STATUS[item] : label(item)}</option>)}
        </select>)}
        <select aria-label="Assignee" value={filters.assignee} onChange={e => change('assignee', e.target.value)}>
          <option value="">Any assignee</option>
          {users.map(user => <option value={user.id} key={user.id}>{assigneeName(user.username)}</option>)}
        </select>
      </div>
      <ErrorPanel error={error} />
      <div className="table-scroll"><table>
        <thead><tr><th>Incident</th><th>Status</th><th>Escalation risk</th><th>Resolution deadline</th></tr></thead>
        <tbody>{result?.items.map(ticket => <tr key={ticket.key}>
          <td><button className="ticket-link" onClick={() => openTicket(ticket.key)}>
            {ticket.summary}<small>{ticket.key} · {label(ticket.service)}{ticket.assignee_name && ' · ' + assigneeName(ticket.assignee_name)}</small></button></td>
          <td><Badge>{TICKET_STATUS[ticket.status]}</Badge></td>
          <td><Badge tone={ticket.risk_band === 'high' ? 'warn' : ticket.risk_band === 'low' ? 'good' : ''}>
            {label(ticket.risk_band || ticket.risk_state)}</Badge></td>
          <td><DeadlineBadge ticket={ticket} now={now} /></td>
        </tr>)}</tbody>
      </table></div>
      {(!result || !result.items.length) && <div className="empty">{result ? 'No incidents match these filters.' : 'Loading incidents…'}</div>}
      {(result?.next || page.length > 1) && <div className="pagination">
        <button disabled={page.length === 1} onClick={() => setPage(page.slice(0, -1))}>Previous</button>
        <button disabled={!result?.next} onClick={() => setPage([...page, result.next])}>Next</button>
      </div>}
    </section>
  </>
}

function TicketActions({ ticket, session, refresh }) {
  const [command, setCommand] = useState(null)
  const [note, setNote] = useState('')
  const [tier, setTier] = useState(ticket.tier + 1)
  const [assignee, setAssignee] = useState('')
  const [users, setUsers] = useState([])
  const { run, busy, error } = useAction(session, () => { setNote(''); setCommand(null); return refresh() })
  useEffect(() => { api('/users').then(setUsers).catch(() => {}) }, [])
  useEffect(() => { setTier(ticket.tier + 1); setCommand(null); setAssignee('') }, [ticket.status, ticket.tier])
  const canManage = session.tier >= ticket.tier
  const nextActions = canManage ? ({
    Open: ['start'], 'In Progress': ['resolve'], Resolved: ['close', 'reopen'], Closed: ['reopen'],
  }[ticket.status] ?? []) : []
  if (canManage && ticket.tier < 3 && ['Open', 'In Progress'].includes(ticket.status)) nextActions.push('escalate')
  const names = { ...TICKET_ACTION_LABELS, escalate: 'Send to ' + supportTierName(ticket.tier + 1) }
  const confirmations = { resolve: 'Confirm fix', reopen: 'Confirm reopening', comment: 'Save note',
    assign: 'Save assignee', escalate: 'Confirm handoff to ' + supportTierName(tier) }
  const assignedUser = users.find(user => user.id === ticket.assignee)
  const save = (kind) => run('/tickets/' + ticket.key + '/events', {
    version: ticket.version, kind, note: kind === command ? note : '',
    tier: kind === 'escalate' ? tier : null, assignee: kind === 'assign' && assignee ? Number(assignee) : null,
  })
  const choose = (kind) => {
    setNote('')
    if (kind === 'assign') setAssignee(ticket.assignee ? String(ticket.assignee) : '')
    if (kind === 'start' || kind === 'close') save(kind)
    else setCommand(kind)
  }
  return <div className="stack">
    <div className="actions">
      {nextActions.map((kind, index) => <button key={kind} className={index === 0 ? 'primary' : ''}
        disabled={busy} onClick={() => choose(kind)}>{names[kind]}</button>)}
      <button disabled={busy} onClick={() => choose('comment')}>Add a note</button>
      {canManage && <button disabled={busy} onClick={() => choose('assign')}>Assign ticket</button>}
    </div>
    {assignedUser && <p className="muted">Assigned to <strong>{assigneeName(assignedUser.username)}</strong></p>}
    {!canManage && <p className="muted">{supportTierLabel(ticket.tier)} is handling this ticket. You can still add a note.</p>}
    <ErrorPanel error={error} />
    {command && <form className="stack action-form" aria-label={names[command]} onSubmit={event => {
      event.preventDefault()
      save(command)
    }}>
    {command === 'assign' && <label>Assignee<select value={assignee} onChange={e => setAssignee(e.target.value)}>
      <option value="">Unassigned</option>
      {users.filter(user => user.tier === ticket.tier).map(user =>
        <option key={user.id} value={user.id}>{assigneeName(user.username)}</option>)}
    </select></label>}
    {command === 'escalate' && <label>Send to<select value={tier} onChange={e => setTier(Number(e.target.value))}>
      {[2, 3].filter(option => option > ticket.tier).map(option =>
        <option key={option} value={option}>{supportTierLabel(option)}</option>)}
    </select></label>}
    {command !== 'assign' && <label>{{ resolve: 'What fixed it?', reopen: 'Why reopen it?',
      escalate: 'Why is additional help needed?', comment: 'Note' }[command]}
      <textarea autoFocus value={note} maxLength={3000} rows={2} onChange={e => setNote(e.target.value)} required />
    </label>}
    <div className="actions"><button disabled={busy} className="primary">{confirmations[command]}</button>
      <button type="button" onClick={() => setCommand(null)}>Cancel</button></div>
    </form>}
  </div>
}

function StepHeading({ number, children }) {
  return <h2 className="step-heading"><span aria-hidden="true">{number}</span>{children}</h2>
}

function RiskPanel({ ticket, session, refresh }) {
  const { risk } = ticket
  const { run, busy, error } = useAction(session, refresh)
  const now = useLiveClock(!ticket.first_resolved_at)
  const resolutionSeconds = ticket.first_resolved_at
    ? Math.max(0, Math.floor((Date.parse(ticket.first_resolved_at) - Date.parse(ticket.created_at)) / 1000))
    : null
  return <section className="panel workflow-step">
    <StepHeading number={1}>Check urgency</StepHeading>
    <p className="deadline-line">Resolution deadline <strong>{time(ticket.deadline)}</strong>
      <DeadlineBadge ticket={ticket} now={now} /></p>
    {Number.isFinite(resolutionSeconds) && <p className="muted">First resolved in {formatDuration(resolutionSeconds)}</p>}
    {risk.state === 'ready' ? <>
      <p className="risk-summary"><Badge tone={risk.band === 'high' ? 'warn' : 'good'}>
        {risk.band === 'high' ? 'Review soon' : 'Routine review'}</Badge>
        {percent(risk.probability)} estimated chance of needing additional support within 24 hours of opening.</p>
      {risk.explanation ? <details className="disclosure"><summary>Why this score?</summary>
        <h3>Score drivers</h3><p className="muted">{label(risk.explanation.scale)}</p>
        <dl className="drivers">{risk.explanation.drivers.map(({ feature, value }) =>
          <div key={feature}><dt>{feature.replaceAll('_', ' ')}</dt><dd className={value >= 0 ? 'plus' : 'minus'}>
            {value >= 0 ? '+' : ''}{value.toFixed(3)}</dd></div>)}</dl>
        <small className="muted">{risk.model} · {time(risk.scored_at)}</small>
      </details> : <p className="muted">Score details unavailable.</p>}
    </> : <p className="muted">{{
      pending: 'Scoring queued or in progress.', unavailable: 'Scoring unavailable. Manual triage is available.',
      ineligible: 'This incident went directly to support level L' + ticket.tier + ' when it was opened.',
    }[risk.state] || label(risk.state)}</p>}
    {risk.state === 'unavailable' && risk.job_id && session.role === 'admin' &&
      <button disabled={busy} onClick={() => run('/jobs/' + risk.job_id + '/retry')}>Retry scoring</button>}
    <ErrorPanel error={error} />
  </section>
}

function RcaPanel({ ticket, run, session, refresh, showSource, editDetails }) {
  const [decision, setDecision] = useState(null)
  const [note, setNote] = useState('')
  useEffect(() => { setDecision(null); setNote('') }, [run?.id])
  const request = useAction(session, refresh)
  const review = useAction(session, () => { setNote(''); setDecision(null); return refresh() })
  const base = '/tickets/' + ticket.key + '/rca-runs'
  const active = ['queued', 'running'].includes(run?.state)
  const hasDraft = ['ready', 'evidence_only'].includes(run?.state)
  const reviewable = run && session.tier >= ticket.tier && !run.stale && !run.review &&
    ['ready', 'evidence_only', 'insufficient_evidence', 'generation_unavailable'].includes(run.state)
  const labels = { accept: 'Finding accepted', edit: 'Finding revised', reject: 'Finding dismissed',
    more_evidence: 'More information needed' }
  const saveReview = (choice) => review.run(base + '/' + run.id + '/reviews',
    { version: ticket.version, decision: choice, note: choice === 'accept' ? '' : note }, 'POST', true)
  const hypotheses = hasDraft ? run.result.hypotheses ?? [] : []
  const renderCause = (item) => <article className="hypothesis" key={item.id}>
    <h3>{label(item.claim)}</h3>
    {item.diagnostic && <p><strong>What to check</strong> {item.diagnostic}</p>}
    <div className="actions">{item.citations.map((id, index) => {
      const source = run.result.sources.find(item => item.id === id)
      return source && <button key={id} title={source.title} onClick={() => showSource(source)}>
        {index === 0 ? 'View evidence' : 'Source ' + (index + 1)}</button>
    })}</div>
  </article>
  return <>
  <section className="panel workflow-step">
    <div className="section-heading"><StepHeading number={2}>Investigate the cause</StepHeading>
      <button className={!hasDraft ? 'primary' : ''} disabled={request.busy || (active && !run?.stale)}
        onClick={() => request.run(base, { version: ticket.version }, 'POST', true)}>
        {active && !run.stale ? 'Looking for evidence…' : run ? 'Run new analysis' : 'Find possible causes'}</button>
    </div>
    <ErrorPanel error={request.error} />
    {!run && <p className="muted">Look for similar past incidents and see what you could check first.</p>}
    {run?.stale && <p className="notice">The ticket changed after this analysis. Run it again to include the latest details.</p>}
    {run?.state === 'insufficient_evidence' && <div className="notice next-detail">
      <div><strong>Not enough evidence yet</strong>
      <p>Add when it started, what the customer saw, or an error message, then run the analysis again.</p></div>
      {session.tier >= ticket.tier && <button onClick={editDetails}>Add incident details</button>}
    </div>}
    {run?.state === 'generation_unavailable' && <p className="notice">The analysis could not finish. You can still open the sources below.</p>}
    {run?.state === 'evidence_only' && <p className="notice">
      {run.result.generation_status === 'timeout' ? 'Language model timed out.' : 'Language model unavailable.'}
      {' '}These candidates come directly from retrieved evidence.</p>}
    {run?.state === 'evidence_unavailable' && <p className="notice">Evidence access changed. Start a fresh analysis.</p>}
    {run?.state === 'failed' && <p className="notice">Analysis failed. You can run it again or continue triage manually.</p>}
    {hypotheses.length > 0 && <><p className="muted">Possible cause to check first</p>{renderCause(hypotheses[0])}</>}
    {hypotheses.length > 1 && <details className="disclosure"><summary>Other possible causes ({hypotheses.length - 1})</summary>
      {hypotheses.slice(1).map(renderCause)}</details>}
    {run?.result.counterevidence?.length > 0 && <details className="disclosure"><summary>Evidence against other causes</summary>
      {run.result.counterevidence.map(item => {
        const source = run.result.sources.find(entry => entry.id === item.citation)
        return <p key={item.cause}>{label(item.observation)}. This weighs against {item.cause}.
          {' '}{source && <button onClick={() => showSource(source)}>{source.document_id}</button>}</p>
      })}
    </details>}
    {run?.result.sources?.length > 0 && <details className="disclosure"><summary>All sources ({run.result.sources.length})</summary>
      {run.result.sources.map(item => <button className="source-link" key={item.id} onClick={() => showSource(item)}>
        <span>{item.title}</span><small>{item.document_id} · {label(item.kind)} · v{item.version}</small>
      </button>)}</details>}
  </section>
  <section className="panel workflow-step">
    <StepHeading number={3}>Decide what to do</StepHeading>
    {(reviewable || run?.review) && <div className="review-block">
      <h3>Record your assessment</h3>
      {run?.review ? <p className="notice" role="status">{labels[run.review.decision]}
        {run.review.note && ' · ' + run.review.note}</p> : <>
        <div className="actions">
          {hasDraft && <button disabled={review.busy} onClick={() => saveReview('accept')}>Use this finding</button>}
          {[...(hasDraft ? [['edit', 'Revise finding']] : []), ['more_evidence', 'Record what’s missing'],
            ['reject', 'Dismiss analysis']].map(([key, name]) =>
            <button key={key} disabled={review.busy} onClick={() => { setDecision(key); setNote('') }}>{name}</button>)}
        </div>
        <ErrorPanel error={review.error} />
        {(decision && (hasDraft || decision !== 'edit')) && <form className="stack action-form" onSubmit={event => {
          event.preventDefault()
          saveReview(decision)
        }}><label>{{ edit: 'Your revised finding', more_evidence: 'What information is missing?',
          reject: 'Why dismiss this analysis?' }[decision]}
          <textarea autoFocus rows={2} value={note} maxLength={3000} required onChange={e => setNote(e.target.value)} />
        </label><div className="actions"><button disabled={review.busy} className="primary">Save assessment</button>
          <button type="button" onClick={() => setDecision(null)}>Cancel</button></div></form>}
      </>}
    </div>}
    <h3>Update the ticket</h3>
    <TicketActions ticket={ticket} session={session} refresh={refresh} />
  </section>
  </>
}

function Detail({ incidentKey, session, back, showSource }) {
  const [ticket, setTicket] = useState(null)
  const [events, setEvents] = useState([])
  const [next, setNext] = useState(null)
  const [run, setRun] = useState(null)
  const [edit, setEdit] = useState(false)
  const [error, setError] = useState('')
  const base = '/tickets/' + incidentKey
  const refresh = useCallback(async (signal) => {
    try {
      const data = await api(base, { signal })
      setTicket(data)
      if (!events.length) {
        const timeline = await api(base + '/events', { signal })
        setEvents(timeline.items); setNext(timeline.next)
      } else {
        const last = events.at(-1).id
        if (!next) {
          const timeline = await api(base + '/events?after=' + last, { signal })
          if (timeline.items.length) setEvents(old => [...old, ...timeline.items.filter(item => item.id > old.at(-1).id)])
          if (timeline.next) setNext(timeline.next)
        }
      }
      if (data.latest_run_id) setRun(await api(base + '/rca-runs/' + data.latest_run_id, { signal }))
      setError('')
    } catch (failure) {
      if (failure.name !== 'AbortError') setError(failure.message)
    }
  }, [base, events, next])
  useEffect(() => {
    const controller = new AbortController()
    refresh(controller.signal)
    const timer = setInterval(() => refresh(controller.signal), 3500)
    return () => { controller.abort(); clearInterval(timer) }
  }, [refresh])
  const moreEvents = async () => {
    try {
      const timeline = await api(base + '/events?after=' + next)
      setEvents(old => [...old, ...timeline.items]); setNext(timeline.next)
    } catch (failure) { setError(failure.message) }
  }
  if (!ticket) return <><button onClick={back}>Back to queue</button><ErrorPanel error={error} /><p>Loading incident…</p></>
  return <>
    <button className="back" onClick={back}>← Incident queue</button>
    <header className="page-heading incident-heading"><div><span className="ticket-key">{ticket.key} · {label(ticket.service)}</span>
      <h1>{ticket.summary}</h1>
      <p className="preserve">{ticket.description}</p>
      <div className="actions"><Badge>{TICKET_STATUS[ticket.status]}</Badge><Badge>{ticket.priority}</Badge>
        <Badge>{supportTierLabel(ticket.tier)}</Badge>
        {ticket.environment !== 'production' && <Badge>{label(ticket.environment)}</Badge>}</div>
    </div>{session.tier >= ticket.tier && <button onClick={() => setEdit(true)}>Edit incident</button>}</header>
    <ErrorPanel error={error} />
    {edit && <TicketForm ticket={ticket} session={session} done={() => { setEdit(false); refresh() }} cancel={() => setEdit(false)} />}
    <div className="incident-workflow stack">
        <RiskPanel ticket={ticket} session={session} refresh={() => refresh()} />
        <RcaPanel ticket={ticket} run={run} session={session} refresh={() => refresh()}
          showSource={showSource} editDetails={() => {
            setEdit(true)
            window.scrollTo({ top: 0, behavior: 'auto' })
          }} />
        {ticket.logs && <details className="panel disclosure"><summary>Log excerpt</summary><pre>{ticket.logs}</pre></details>}
        <details className="panel disclosure"><summary>Activity history</summary><ol className="timeline">
          {events.map(event => <li key={event.id}><strong>{label(event.kind)}</strong>
            <small>{assigneeName(event.username)} · {time(event.occurred_at)}</small>
            {event.payload.note && <p>{event.payload.note}</p>}
            {event.payload.to_tier && <p>{supportTierLabel(event.payload.from_tier)} → {supportTierLabel(event.payload.to_tier)}</p>}</li>)}
        </ol>{next && <button onClick={moreEvents}>Load more</button>}</details>
    </div>
  </>
}

function Evidence({ showSource, session }) {
  const [q, setQ] = useState('')
  const [kind, setKind] = useState('')
  const [items, setItems] = useState([])
  const [error, setError] = useState('')
  const [importing, setImporting] = useState(false)
  const [refresh, setRefresh] = useState(0)
  const [sourceText, setSourceText] = useState('')
  const [parseError, setParseError] = useState('')
  const action = useAction(session, () => { setRefresh(old => old + 1); setImporting(false); setSourceText('') })
  useEffect(() => {
    let active = true
    api('/evidence?' + new URLSearchParams({ q, kind })).then(data => {
      if (active) { setItems(data); setError('') }
    }).catch(failure => { if (active) setError(failure.message) })
    return () => { active = false }
  }, [q, kind, refresh])
  return <><header className="page-heading"><div><h1>Evidence library</h1>
    <p>Browse versioned runbooks, incident resolutions, changes, and log excerpts.</p></div>
    {session.role === 'admin' && <button className="primary" onClick={() => {
      setImporting(!importing)
      if (!sourceText) setSourceText(JSON.stringify({ document_id: 'LOCAL-01', version: 1, title: '',
        kind: 'runbook', service: 'checkout', environment: 'production', source: 'Local incident desk',
        occurred_at: NOW(), min_tier: 1, content: '' }, null, 2))
    }}>Import evidence</button>}</header>
    {importing && <form className="panel stack" onSubmit={event => {
      event.preventDefault()
      setParseError('')
      try { action.run('/evidence/imports', JSON.parse(sourceText)) }
      catch { setParseError('Enter a valid JSON object.') }
    }}><label>Evidence JSON<textarea rows={12} value={sourceText} onChange={e => setSourceText(e.target.value)} /></label>
      <ErrorPanel error={parseError || action.error} /><button disabled={action.busy} className="primary">Import version</button></form>}
    <section className="panel queue"><div className="filters">
      <input aria-label="Search evidence" placeholder="Search titles…" value={q} onChange={e => setQ(e.target.value)} />
      <select aria-label="Evidence type" value={kind} onChange={e => setKind(e.target.value)}>
        <option value="">All types</option>{['runbook', 'incident', 'change', 'log'].map(value =>
          <option key={value} value={value}>{label(value)}</option>)}
      </select></div>
      <ErrorPanel error={error} />
      {items.map(item => <button className="source-link" key={item.document_id + item.version} onClick={() => showSource(item)}>
        <span>{item.title}</span><small>{label(item.kind)} · {label(item.service)} · v{item.version}</small>
      </button>)}
      {!items.length && <p className="empty">No matching evidence.</p>}
    </section></>
}

function SourceDialog({ source, close }) {
  const [document, setDocument] = useState(null)
  const [error, setError] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    api('/evidence/' + source.document_id + '/versions/' + source.version, { signal: controller.signal })
      .then(setDocument).catch(failure => { if (failure.name !== 'AbortError') setError(failure.message) })
    return () => controller.abort()
  }, [source])
  useEffect(() => {
    const handler = (event) => { if (event.key === 'Escape') close() }
    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
  }, [close])
  const matches = document && source.excerpt && document.digest === source.digest
  return <div className="overlay" onClick={close}><section className="panel modal" role="dialog" aria-modal="true"
    aria-labelledby="source-title" onClick={e => e.stopPropagation()}>
    <div className="section-heading"><h2 id="source-title">{source.title}</h2><button autoFocus onClick={close}>Close</button></div>
    <ErrorPanel error={error} />
    {document && <><p className="muted">{document.document_id} · v{document.version} · {document.source} · {time(document.available_at)}</p>
      {matches && <blockquote>{document.content.slice(source.start, source.end)}</blockquote>}
      <pre>{document.content}</pre></>}
  </section></div>
}

function App() {
  const [session, setSession] = useState(undefined)
  const [page, setPage] = useState('queue')
  const [incident, setIncident] = useState('')
  const [source, setSource] = useState(null)
  const closeSource = useCallback(() => setSource(null), [])
  useEffect(() => { api('/sessions/current').then(setSession).catch(() => setSession(null)) }, [])
  const openTicket = (key) => { setIncident(key); setPage('detail') }
  const signOut = async () => {
    await api('/sessions/current', { method: 'DELETE', csrf: session.csrf })
    setSession(null); setPage('queue'); setIncident(''); setSource(null)
  }
  if (session === undefined) return <main className="loading">Loading incident desk…</main>
  if (!session) return <Login onLogin={setSession} />
  return <div className="layout">
    <aside className="sidebar">
      <div className="brand"><span className="brand-icon" aria-hidden="true">R</span><strong>Retail<br />Incident Desk</strong></div>
      <nav aria-label="Workspace">
        <button className={page === 'evidence' ? '' : 'active'} onClick={() => setPage('queue')}>Incident queue</button>
        <button className={page === 'evidence' ? 'active' : ''} onClick={() => setPage('evidence')}>Evidence library</button>
      </nav>
      <div className="account"><strong>{assigneeName(session.username)}</strong>
        <small>{assigneeName(session.username) === supportTierName(session.tier) ? 'L' + session.tier : supportTierLabel(session.tier)}</small>
        <button onClick={() => signOut().catch(() => window.location.reload())}>Sign out</button></div>
    </aside>
    <main className="workspace">
      {page === 'queue' && <Queue openTicket={openTicket} create={() => setPage('create')} runDemo={() => setPage('demo')} />}
      {page === 'demo' && <GuidedDemo api={api} session={session} back={() => setPage('queue')}
        openTicket={openTicket} showSource={setSource} />}
      {page === 'create' && <><header className="page-heading"><h1>New incident</h1></header>
        <TicketForm session={session} done={ticket => openTicket(ticket.key)} cancel={() => setPage('queue')} /></>}
      {page === 'detail' && <Detail key={incident} incidentKey={incident} session={session}
        back={() => setPage('queue')} showSource={setSource} />}
      {page === 'evidence' && <Evidence showSource={setSource} session={session} />}
    </main>
    {source && <SourceDialog source={source} close={closeSource} />}
  </div>
}

createRoot(document.getElementById('root')).render(<App />)
