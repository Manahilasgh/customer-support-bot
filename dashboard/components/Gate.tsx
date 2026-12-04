'use client'

import { SignInButton, useAuth } from '@clerk/nextjs'
import type { ReactNode } from 'react'

/** Shows its children only to signed-in users. */
export default function Gate({ children }: { children: ReactNode }) {
  const { isLoaded, isSignedIn } = useAuth()
  if (!isLoaded) return <p className="muted">Loading…</p>
  if (!isSignedIn) {
    return (
      <div className="card center">
        <h2>Please sign in to continue</h2>
        <SignInButton mode="modal">
          <button className="btn primary">Sign in</button>
        </SignInButton>
      </div>
    )
  }
  return <>{children}</>
}
