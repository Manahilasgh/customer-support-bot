'use client'

import Link from 'next/link'
import { useParams } from 'next/navigation'
import { useCallback, useEffect, useState, type FormEvent } from 'react'
import Gate from '../../../components/Gate'
import { API_BASE, errorText, useApi, type Bot, type Source, type Unanswered } from '../../../lib/api'

const TONES = ['friendly', 'professional', 'casual', 'concise']

const REASONS: Record<string, string> = {
  low_score: 'No page on your site matched',
  model_declined: 'Pages were found, but none answered it',
  ungrounded: 'The answer could not be verified from your pages',
}

const STATUS_TEXT: Record<Source['status'], string> = {
  pending: 'Queued (it starts answering once this says Ready)',
  processing: 'Reading your site… (can take a few minutes; it starts answering when this says Ready)',
  done: 'Ready',
  failed: 'Failed',
}

// ---------------------------------------------------------------- install snippet
function InstallCard({ bot }: { bot: Bot }) {
  const [copied, setCopied] = useState(false)
  const snippet = `<script src="${API_BASE}/widget.js" data-bot-id="${bot.public_id}" async></script>`
  const localOnly = bot.allowed_domains.length === 0
  const canTry = /localhost|127\.0\.0\.1/.test(API_BASE)

  async function copy() {
    try {
      await navigator.clipboard.writeText(snippet)
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    } catch {
      /* clipboard not available */
    }
  }

  return (
    <section className="card">
      <h2>1. Add it to your website</h2>
      <p className="muted">Paste this line just before the closing &lt;/body&gt; tag of your site.</p>
      <pre className="code">{snippet}</pre>
      <div className="row">
        <button className="btn" onClick={copy}>
          {copied ? 'Copied!' : 'Copy'}
        </button>
        {canTry && (
          <a className="btn" href={`${API_BASE}/demo?bot=${bot.public_id}`} target="_blank" rel="noreferrer">
            Try it on a demo page
          </a>
        )}
      </div>
      {localOnly && (
        <p className="warn">
          No website domains are set yet, so the chat only works on localhost. Add your domain under Settings below.
        </p>
      )}
    </section>
  )
}

// ---------------------------------------------------------------- knowledge (sources)
function SourcesCard({ botId }: { botId: string }) {
  const api = useApi()
  const [sources, setSources] = useState<Source[] | null>(null)
  const [url, setUrl] = useState('')
  const [error, setError] = useState('')
  const [adding, setAdding] = useState(false)

  const load = useCallback(async () => {
    try {
      setSources(await api.get<Source[]>(`/bots/${botId}/sources`))
    } catch (e) {
      setError(errorText(e))
    }
  }, [api, botId])

  useEffect(() => {
    void load()
  }, [load])

  // while anything is still being read, check again every few seconds
  useEffect(() => {
    if (!sources?.some((s) => s.status === 'pending' || s.status === 'processing')) return
    const timer = setTimeout(() => void load(), 3000)
    return () => clearTimeout(timer)
  }, [sources, load])

  async function add(event: FormEvent) {
    event.preventDefault()
    setError('')
    let value = url.trim()
    if (!value) return
    if (!/^https?:\/\//i.test(value)) value = `https://${value}`
    setAdding(true)
    try {
      await api.post(`/bots/${botId}/sources`, { url: value })
      setUrl('')
      await load()
    } catch (e) {
      setError(errorText(e))
    } finally {
      setAdding(false)
    }
  }

  async function recrawl(id: string) {
    setError('')
    try {
      await api.post(`/bots/${botId}/sources/${id}/recrawl`)
      await load()
    } catch (e) {
      setError(errorText(e))
    }
  }

  async function remove(source: Source) {
    if (!window.confirm(`Remove ${source.location}? The bot will forget everything it learned from it.`)) return
    setError('')
    try {
      await api.del(`/bots/${botId}/sources/${source.id}`)
      await load()
    } catch (e) {
      setError(errorText(e))
    }
  }

  return (
    <section className="card">
      <h2>2. Teach it about your business</h2>
      <p className="muted">
        Enter your website or help-center address. The bot reads up to 50 pages and answers using only that content.
        Pages behind a login can&rsquo;t be read.
      </p>
      <form onSubmit={add} className="row">
        <input
          className="grow"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          placeholder="https://docs.yourcompany.com"
          aria-label="Website address"
        />
        <button className="btn primary" disabled={adding}>
          {adding ? 'Adding…' : 'Add'}
        </button>
      </form>
      {error && <p className="error">{error}</p>}
      {sources === null && !error && <p className="muted">Loading…</p>}
      {sources?.length === 0 && <p className="muted">Nothing added yet.</p>}
      {sources?.map((s) => (
        <div key={s.id} className="source">
          <div className="grow">
            <div className="break">{s.location}</div>
            <div className="small">
              <span className={`badge ${s.status}`}>{STATUS_TEXT[s.status]}</span>
              {s.status === 'done' && <span className="muted"> · {s.chunk_count} pieces of content stored</span>}
              {s.status === 'failed' && s.error && <span className="error"> {s.error}</span>}
            </div>
          </div>
          <button className="btn" onClick={() => recrawl(s.id)} disabled={s.status === 'processing' || s.status === 'pending'}>
            Read again
          </button>
          <button className="btn danger" onClick={() => remove(s)}>
            Remove
          </button>
        </div>
      ))}
    </section>
  )
}

// ---------------------------------------------------------------- settings
function SettingsCard({ bot, onSaved }: { bot: Bot; onSaved: (bot: Bot) => void }) {
  const api = useApi()
  const [name, setName] = useState(bot.name)
  const [tone, setTone] = useState(bot.tone)
  const [color, setColor] = useState(bot.primary_color)
  const [email, setEmail] = useState(bot.fallback_email ?? '')
  const [domains, setDomains] = useState(bot.allowed_domains.join('\n'))
  const [error, setError] = useState('')
  const [saved, setSaved] = useState(false)
  const [saving, setSaving] = useState(false)

  async function save(event: FormEvent) {
    event.preventDefault()
    setError('')
    setSaved(false)
    setSaving(true)
    try {
      const updated = await api.patch<Bot>(`/bots/${bot.id}`, {
        name: name.trim() || bot.name,
        tone,
        primary_color: color,
        fallback_email: email.trim(),
        allowed_domains: domains.split(/[\s,]+/).filter(Boolean),
      })
      setDomains(updated.allowed_domains.join('\n'))
      onSaved(updated)
      setSaved(true)
    } catch (e) {
      setError(errorText(e))
    } finally {
      setSaving(false)
    }
  }

  return (
    <form onSubmit={save} className="card">
      <h2>3. Settings</h2>
      <label>
        Bot name
        <input value={name} onChange={(e) => setName(e.target.value)} maxLength={60} />
      </label>
      <div className="row">
        <label className="grow">
          Tone
          <select value={tone} onChange={(e) => setTone(e.target.value)}>
            {[...new Set([...TONES, tone])].map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </label>
        <label>
          Color
          <input type="color" value={color} onChange={(e) => setColor(e.target.value)} className="color" />
        </label>
      </div>
      <label>
        Websites where the chat may appear (one per line)
        <textarea
          rows={3}
          value={domains}
          onChange={(e) => setDomains(e.target.value)}
          placeholder={'yourcompany.com\nshop.yourcompany.com'}
        />
        <span className="muted small">Subdomains are included. Only these sites can use your bot.</span>
      </label>
      <label>
        Contact email (shown when the bot can&rsquo;t answer)
        <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="support@yourcompany.com" />
      </label>
      {error && <p className="error">{error}</p>}
      <div className="row">
        <button className="btn primary" disabled={saving}>
          {saving ? 'Saving…' : 'Save settings'}
        </button>
        {saved && <span className="ok">Saved</span>}
      </div>
    </form>
  )
}

// ---------------------------------------------------------------- unanswered questions
function UnansweredCard({ botId }: { botId: string }) {
  const api = useApi()
  const [items, setItems] = useState<Unanswered[] | null>(null)
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    try {
      setItems(await api.get<Unanswered[]>(`/bots/${botId}/unanswered`))
    } catch (e) {
      setError(errorText(e))
    }
  }, [api, botId])

  useEffect(() => {
    void load()
  }, [load])

  return (
    <section className="card">
      <div className="row">
        <h2 className="grow">Questions it couldn&rsquo;t answer</h2>
        <button className="btn" onClick={() => void load()}>
          Refresh
        </button>
      </div>
      <p className="muted">
        These show where your content has gaps. Add a page that covers them, then use &ldquo;Read again&rdquo; above.
      </p>
      {error && <p className="error">{error}</p>}
      {items === null && !error && <p className="muted">Loading…</p>}
      {items?.length === 0 && <p className="muted">None yet.</p>}
      {items?.map((q) => (
        <div key={`${q.conversation_id}-${q.created_at}`} className="unanswered">
          <div className="break">{q.question}</div>
          <div className="muted small">
            {REASONS[q.reason ?? ''] ?? 'Not answered'} · {new Date(q.created_at).toLocaleString()}
          </div>
        </div>
      ))}
    </section>
  )
}

// ---------------------------------------------------------------- page
function BotDetail({ id }: { id: string }) {
  const api = useApi()
  const [bot, setBot] = useState<Bot | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    api
      .get<Bot>(`/bots/${id}`)
      .then(setBot)
      .catch((e) => setError(errorText(e)))
  }, [api, id])

  if (error) {
    return (
      <>
        <p className="error">{error}</p>
        <Link href="/bots">← Back to my bots</Link>
      </>
    )
  }
  if (!bot) return <p className="muted">Loading…</p>

  return (
    <>
      <p>
        <Link href="/bots">← My bots</Link>
      </p>
      <h1>{bot.name}</h1>
      <InstallCard bot={bot} />
      <SourcesCard botId={bot.id} />
      <SettingsCard bot={bot} onSaved={setBot} />
      <UnansweredCard botId={bot.id} />
    </>
  )
}

export default function BotPage() {
  const params = useParams<{ id: string }>()
  return (
    <main className="wrap">
      <Gate>
        <BotDetail id={params.id} />
      </Gate>
    </main>
  )
}
