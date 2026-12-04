import type { Metadata } from 'next'
import { ClerkProvider } from '@clerk/nextjs'
import Header from '../components/Header'
import './globals.css'
import './ui.css'

export const metadata: Metadata = { title: 'Support Widget Dashboard' }

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <ClerkProvider>
      <html lang="en">
        <body>
          <Header />
          {children}
        </body>
      </html>
    </ClerkProvider>
  )
}
