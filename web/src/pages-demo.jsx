import React, { useState } from 'react'

const EXAMPLES = [
  {
    key: 'DEMO-001', title: 'Checkout gets stuck after clicking Pay', service: 'Checkout',
    report: 'Customers can submit their carts, but the checkout page spins after they click Pay.',
    risk: 'Review soon', target: '60 minutes', reason: 'Customers are unable to finish purchases.',
    finding: 'Checkout may be waiting for a free database connection.',
    check: 'Compare how long checkout waits for connections with the payment provider’s response time.',
    source: 'Sample checkout runbook',
    excerpt: 'When checkout connection wait rises while the payment provider remains responsive, check checkout connection usage before investigating the provider.',
  },
  {
    key: 'DEMO-002', title: 'One product photo is missing', service: 'Storefront',
    report: 'The product page opens normally, but the photo for one blue backpack is blank.',
    risk: 'Routine review', target: '24 hours', reason: 'The issue affects one product page.',
    finding: 'The product page may point to a missing image.',
    check: 'Open the image URL on the product listing and compare it with the image in the product catalog.',
    source: 'Sample storefront runbook',
    excerpt: 'For a single missing product image, confirm that the current catalog entry points to an image that exists and is available to the storefront.',
  },
  {
    key: 'DEMO-003', title: 'A customer says their order is late', service: 'Orders',
    report: 'One customer called about a late delivery. No tracking details were provided.',
    risk: 'Routine review', target: '24 hours', reason: 'Only one delayed delivery has been reported.',
    check: 'Ask for the order number and the last tracking update before investigating the delivery.',
  },
]

const REPOSITORY = 'https://github.com/shivam15963/retail-incident-desk'

function Step({ number, title, children }) {
  return <section className="panel workflow-step">
    <h2 className="step-heading"><span aria-hidden="true">{number}</span>{title}</h2>
    {children}
  </section>
}

function Example({ example }) {
  const [investigated, setInvestigated] = useState(false)
  const [review, setReview] = useState('')
  const [status, setStatus] = useState('Open')
  return <div className="incident-workflow stack">
    <header className="demo-case-heading">
      <p className="ticket-key">{example.key} · {example.service}</p>
      <h2>{example.title}</h2><p>{example.report}</p>
      <span className="badge">{status}</span>
    </header>
    <Step number={1} title="Check urgency">
      <p className="risk-summary">
        <span className={'badge ' + (example.risk === 'Review soon' ? 'warn' : 'good')}>{example.risk}</span>
        {example.reason}
      </p>
      <p className="muted">Example resolution target · {example.target}</p>
    </Step>
    <Step number={2} title="Investigate the cause">
      {!investigated ? <button className="primary demo-action" onClick={() => setInvestigated(true)}>Find possible causes</button>
        : <>
          <h3>{example.finding || 'Not enough evidence yet'}</h3>
          <p><strong>What to check</strong> {example.check}</p>
          {example.source && <details className="disclosure">
            <summary>View evidence</summary>
            <p className="muted">{example.source}</p>
            <blockquote>{example.excerpt}</blockquote>
          </details>}
        </>}
    </Step>
    <Step number={3} title="Decide what to do">
      {investigated && !review && <div className="actions">
        {example.finding && <button onClick={() => setReview('Finding accepted')}>Use this finding</button>}
        <button onClick={() => setReview('More information needed')}>Record what’s missing</button>
      </div>}
      {review && <p className="notice" role="status">{review}</p>}
      {status === 'Open' && <div className="actions">
        <button className="primary" onClick={() => setStatus('In progress')}>Start work</button>
        <button onClick={() => setStatus('With Specialist')}>Send to Specialist</button>
      </div>}
      {status === 'In progress' && <div className="actions">
        <button className="primary" onClick={() => setStatus('Resolved')}>Mark fixed</button>
        <button onClick={() => setStatus('With Specialist')}>Send to Specialist</button>
      </div>}
      {status !== 'Open' && <p className="muted" role="status">Ticket status · {status}</p>}
    </Step>
  </div>
}

export default function PagesDemo() {
  const [selected, setSelected] = useState(EXAMPLES[0].key)
  const [attempt, setAttempt] = useState(0)
  return <main className="workspace demo-workspace">
    <header className="page-heading">
      <div><h1>Retail Incident Desk</h1>
        <p>Try a retail incident from first report to your next action.</p>
      </div>
      <a className="demo-repo" href={REPOSITORY + '#run-the-project'}>Run the full app</a>
    </header>
    <p className="notice demo-notice">This browser demo uses fictional tickets and prepared findings. The full app runs the Python API and AI models locally.</p>
    <div className="demo-layout">
      <nav className="panel demo-queue" aria-label="Sample incidents">
        <h2>Pick an incident</h2>
        {EXAMPLES.map(example => <button key={example.key} aria-pressed={selected === example.key}
          onClick={() => setSelected(example.key)}>
          <small>{example.key} · {example.service}</small>{example.title}
        </button>)}
        <button className="demo-reset" onClick={() => setAttempt(attempt + 1)}>Reset this example</button>
      </nav>
      <Example key={selected + ':' + attempt} example={EXAMPLES.find(example => example.key === selected)} />
    </div>
  </main>
}
