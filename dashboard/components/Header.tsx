'use client'

import Link from 'next/link'
import { SignInButton, UserButton, useAuth } from '@clerk/nextjs'

export default function Header() {
  const { isLoaded, isSignedIn } = useAuth()
  return (
    <header className="topbar">
      <Link href="/" className="brand">
        Support Widget
      </Link>
      <nav>
        {isLoaded && isSignedIn && <Link href="/bots">My bots</Link>}
        {isLoaded &&
          (isSignedIn ? (
            <UserButton />
          ) : (
            <SignInButton mode="modal">
              <button className="btn">Sign in</button>
            </SignInButton>
          ))}
      </nav>
    </header>
  )
}
