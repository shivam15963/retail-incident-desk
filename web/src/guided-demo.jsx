import React, { useEffect, useState } from 'react'

const SAMPLE = {
  summary: '[Demo] Checkout gets stuck after clicking Pay',
  description: 'Fictional demo incident. Customers submit their carts, but checkout times out during a traffic increase.',
  logs: 'HTTP 504. Checkout pool wait rises while payment provider response times remain normal.',
  service: 'checkout', environment: 'production', impact: 1, urgency: 1, tier: 1,
}

const PENDING = ['pending', 'queued', 'running']

async function waitForResult(read, signal) {
  const limit = Date.now() + 120000
  while (Date.now() < limit) {
    const result = await read()
    if (!PENDING.includes(result.state)) return result
    await new Promise(resolve => setTimeout(resolve, 1200))
    signal.throwIfAborted()
  }
  throw new Error('The worker is taking longer than expected. Open the sample ticket to check its status.')
}

export default function GuidedDemo({ api, session, back, openTicket, showSource }) {
  const [runKey] = useState(() => crypto.randomUUID())
  const [steps, setSteps] = useState([])
  const [ticketKey, setTicketKey] = useState('')
  const [evidence, setEvidence] = useState(null)
  const [error, setError] = useState('')
  const [done, setDone] = useState(false)
  const [outcome, setOutcome] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    const get = path => api(path, { signal })
    const post = (path, body, step) => api(path, {
      method: 'POST', body, csrf: session.csrf, signal, key: step ? runKey + '-' + step : undefined,
    })
    async function show(title, run) {
      signal.throwIfAborted()
      setSteps(steps => [...steps, { title, detail: '', state: 'Running' }])
      try {
        const detail = await run()
        signal.throwIfAborted()
        setSteps(steps => [...steps.slice(0, -1), { title, detail, state: 'Done' }])
      } catch (failure) {
        if (!signal.aborted) setSteps(steps => [...steps.slice(0, -1), { title, detail: failure.message, state: 'Stopped' }])
        throw failure
      }
    }
    async function run() {
      let ticket, path, analysis, reviewable
      await show('Create a sample incident', async () => {
        ticket = await post('/tickets', SAMPLE, 'create')
        path = '/tickets/' + ticket.key
        setTicketKey(ticket.key)
        return ticket.key + ' · Checkout gets stuck after clicking Pay'
      })
      await show('Check urgency', async () => {
        const risk = await waitForResult(() => get(path + '/risk'), signal)
        if (risk.state !== 'ready') return 'Risk score unavailable. Continuing with the evidence check.'
        const score = new Intl.NumberFormat(undefined, { style: 'percent', maximumFractionDigits: 1 }).format(risk.probability)
        return (risk.band === 'high' ? 'Review soon' : 'Routine review') +
          ' · ' + score + ' estimated chance of needing specialist help within 24 hours.'
      })
      await show('Look for a cause', async () => {
        const run = await post(path + '/rca-runs', { version: ticket.version }, 'analysis')
        analysis = await waitForResult(() => get(path + '/rca-runs/' + run.id), signal)
        reviewable = ['ready', 'evidence_only', 'insufficient_evidence', 'generation_unavailable'].includes(analysis.state)
        const first = analysis.result.hypotheses?.[0]
        const source = analysis.result.sources?.find(source => source.id === first?.citations[0])
        if (source) setEvidence(source)
        if (!first) return analysis.state === 'insufficient_evidence'
          ? 'Not enough evidence to suggest a cause.'
          : 'The worker could not produce a finding.'
        return (analysis.state === 'evidence_only' ? 'Evidence-only finding · ' : 'Possible cause · ') + first.claim
      })
      if (!reviewable) {
        setOutcome('Open the sample ticket to retry the investigation.')
        return
      }
      const finding = analysis.result.hypotheses?.[0]
      const supported = ['ready', 'evidence_only'].includes(analysis.state) && Boolean(finding)
      await show('Record a sample assessment', async () => {
        await post(path + '/rca-runs/' + analysis.id + '/reviews', {
          version: ticket.version, decision: supported ? 'accept' : 'more_evidence',
          note: supported
            ? 'Guided demo: use this finding as the first thing to check.'
            : 'Guided demo: gather more checkout timing information before choosing a cause.',
        }, 'review')
        return supported ? 'Sample assessment saved.' : 'More information needed was saved to the ticket.'
      })
      if (!supported) {
        setOutcome('The demo stopped at the evidence check. A specialist handoff is available on the ticket.')
        return
      }
      await show('Send the sample to a specialist', async () => {
        await post(path + '/events', {
          version: ticket.version, kind: 'escalate', tier: 2,
          note: 'Guided demo: ask a specialist to check the checkout connection wait.',
        })
        return 'The sample ticket is now with Level 2 support.'
      })
      setOutcome('Open the sample ticket to see the score, finding, assessment, and handoff in its history.')
    }
    run().catch(failure => {
      if (!signal.aborted) setError(failure.message)
    }).finally(() => {
      if (!signal.aborted) setDone(true)
    })
    return () => controller.abort()
  }, [api, runKey, session.csrf])

  return <>
    <header className="page-heading"><div><h1>Guided demo</h1>
      <p>This replay uses the local model and saves its actions on a new fictional ticket.</p></div>
      <button onClick={back}>Back to queue</button>
    </header>
    <section className="panel demo-progress">
      <ol className="demo-steps" aria-label="Demo progress">
        {steps.map(step => <li key={step.title}>
          <strong>{step.title}</strong><span className="badge">{step.state}</span>
          {step.detail && <p>{step.detail}</p>}
          {step.title === 'Look for a cause' && evidence && <button onClick={() => showSource(evidence)}>View evidence</button>}
        </li>)}
      </ol>
      {error && <p className="error" role="alert">{error}</p>}
      {done && outcome && <p className="notice" role="status">{outcome}</p>}
      {done && ticketKey && <button className="primary" onClick={() => openTicket(ticketKey)}>Open sample ticket</button>}
    </section>
  </>
}
