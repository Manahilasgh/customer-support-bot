'use client'

import { useState } from 'react'
import { useAuth, SignInButton, UserButton } from '@clerk/nextjs'

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'

export default function Home() {
  const { isLoaded, isSignedIn, getToken } = useAuth()
  const [result, setResult] = useState('')
  const [token, setToken] = useState('')
  const [copied, setCopied] = useState(false)

  async function callMe() {
    setResult('Loading...')
    try {
      const t = await getToken()
      const res = await fetch(`${API}/me`, { headers: { Authorization: `Bearer ${t}` } })
      setResult(`${res.status}: ${await res.text()}`)
    } catch (err) {
      setResult(`Request failed: ${String(err)}`)
    }
  }

  async function showToken() {
    setCopied(false)
    const t = await getToken()
    setToken(t ?? '')
    if (t) {
      await navigator.clipboard.writeText(t)
      setCopied(true)
    }
  }

  if (!isLoaded) return <main style={{ padding: 32 }}>Loading...</main>

  return (
    <main style={{ padding: 32, fontFamily: 'sans-serif', maxWidth: 720 }}>
      <h1>Support Widget Dashboard</h1>
      {!isSignedIn ? (
        <SignInButton />
      ) : (
        <>
          <UserButton />
          <p>
            <button onClick={callMe}>Call backend /me</button>
          </p>
          <pre>{result}</pre>

          <h3>Developer token</h3>
          <p>
            Paste this into the Authorize box on <code>{API}/docs</code>. It expires after about a
            minute, so click again whenever you get a 401.
          </p>
          <button onClick={showToken}>Get token (copies to clipboard)</button>
          {copied && <span> Copied!</span>}
          {token && (
            <textarea
              readOnly
              value={token}
              rows={5}
              style={{ width: '100%', marginTop: 8, fontSize: 12 }}
            />
          )}
        </>
      )}
    </main>
  )
}
