import support from '../../config/support.json'

export const DEFAULT_DEMO_USERNAME = Object.keys(support.accounts)
  .find(username => support.accounts[username].role === 'analyst') ?? ''

export const TICKET_STATUS = {
  Open: 'Open',
  'In Progress': 'In progress',
  Resolved: 'Resolved',
  Closed: 'Closed',
}

export const TICKET_ACTION_LABELS = {
  start: 'Start work',
  resolve: 'Mark fixed',
  close: 'Close ticket',
  reopen: 'Reopen ticket',
  comment: 'Add a note',
  assign: 'Assign ticket',
}

export function supportTierName(tier) {
  return support.tiers[tier] ?? 'Support'
}

export function supportTierLabel(tier) {
  return supportTierName(tier) + ' · L' + tier
}

export function assigneeName(username) {
  if (!username) return 'Unassigned'
  if (Object.hasOwn(support.accounts, username)) return support.accounts[username].displayName
  return username.replace(/[_.-]+/g, ' ').replace(/(^|\s)\p{L}/gu, character => character.toUpperCase())
}
