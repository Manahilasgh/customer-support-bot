'use client'

import Link from 'next/link'
import { useAuth } from '@clerk/nextjs'
import { useCallback, useEffect, useState, type FormEvent } from 'react'
import Gate from '../../components/Gate'
import { API_BASE, errorText, useApi, type Bot } from '../../lib/api'

function BotList() {
  const api = useApi()
  const [bots, setBots] = useState<Bot[] | null>(null)
  const [name, setName] = useState('')
  const [error, setError] = useState('')
  const [creating, setCreating] = useState(false)

  const load = useCallback(async () => {
    try {
      setBots(await api.get<Bot[]>('/bots'))
    } catch (e) {
      setError(errorText(e))
    }
  }, [api])

  useEffect(() => {
    void load()
  }, [load])

  async function create(event: FormEvent) {
    event.preventDefault()
    setError('')
    setCreating(true)
    try {
      await api.post<Bot>('/bots', { name: name.trim() || 'Support Bot' })
      setName('')
      await load()
    } catch (e) {
      setError(errorText(e))
    } finally {
      setCreating(false)
    }
  }

  return (
    <>
      <h1>My bots</h1>
      {error && <p className="error">{error}</p>}
      {bots === null && !error && <p className="muted">Loading…</p>}
      {bots?.length === 0 && <p className="muted">You have no bots yet. Create your first one below.</p>}
      <div className="list">
        {bots?.map((bot) => (
          <Link key={bot.id} href={`/bots/${bot.id}`} className="card row link">
            <span className="swatch" style={{ background: bot.primary_color }} />
            <span className="grow">
              <strong>{bot.name}</strong>
              <span className="muted small"> · id {bot.public_id}</span>
            </span>
            <span className="muted">Manage →</span>
          </Link>
        ))}
      </div>

      <form onSubmit={create} className="card">
        <h2>Create a bot</h2>
        <div className="row">
          <input
            className="grow"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Bot name, for example “Acme Support”"
            maxLength={60}
            aria-label="Bot name"
          />
          <button className="btn primary" disabled={creating}>
            {creating ? 'Creating…' : 'Create'}
          </button>
        </div>
      </form>
      <DevToken />
    </>
  )
}

/** For developers: copy a login token to use the API's interactive docs page. */
function DevToken() {
  const { getToken } = useAuth()
  const [state, setState] = useState('')
  async function copy() {
    try {
      const token = await getToken()
      if (!token) return setState('Not signed in')
      await navigator.clipboard.writeText(token)
      setState('Copied. It expires after about a minute.')
    } catch {
      setState('Could not copy')
    }
  }
  return (
    <details className="muted small dev">
      <summary>Developer tools</summary>
      <p>
        Paste a token into the Authorize box on <code>{API_BASE}/docs</code>.
      </p>
      <button className="btn" onClick={copy}>
        Copy my token
      </button>{' '}
      {state}
    </details>
  )
}

export default function BotsPage() {
  return (
    <main className="wrap">
      <Gate>
        <BotList />
      </Gate>
    </main>
  )
}
