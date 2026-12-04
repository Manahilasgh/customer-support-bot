'use client'

import Link from 'next/link'
import { SignInButton, useAuth } from '@clerk/nextjs'

export default function Home() {
  const { isLoaded, isSignedIn } = useAuth()
  return (
    <main className="wrap">
      <h1>Answer customer questions automatically</h1>
      <p className="lead">
        Point the assistant at your website. It answers your visitors using only your own content, shows where each
        answer came from, and says &ldquo;I don&rsquo;t know&rdquo; when your pages don&rsquo;t cover a question.
      </p>
      {isLoaded &&
        (isSignedIn ? (
          <Link className="btn primary" href="/bots">
            Go to my bots
          </Link>
        ) : (
          <SignInButton mode="modal">
            <button className="btn primary">Sign in to get started</button>
          </SignInButton>
        ))}
    </main>
  )
}
