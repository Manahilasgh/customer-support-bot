'use client'

import { useAuth } from '@clerk/nextjs'
import { useEffect, useMemo, useRef } from 'react'

export const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'

export type Bot = {
  id: string
  public_id: string
  name: string
  tone: string
  primary_color: string
  fallback_email: string | null
  allowed_domains: string[]
  created_at: string
}

export type Source = {
  id: string
  kind: string
  location: string
  status: 'pending' | 'processing' | 'done' | 'failed'
  error: string | null
  created_at: string
  chunk_count: number
}

export type Unanswered = {
  question: string
  reason: string | null
  best_score: number | null
  created_at: string
  conversation_id: string
}

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

export function errorText(e: unknown): string {
  return e instanceof Error ? e.message : 'Something went wrong'
}

function messageFrom(body: unknown, status: number): string {
  if (body && typeof body === 'object' && 'detail' in body) {
    const detail = (body as { detail: unknown }).detail
    if (typeof detail === 'string') return detail
    if (Array.isArray(detail) && detail.length > 0) {
      const first = detail[0] as { msg?: string; loc?: unknown[] }
      const field = first.loc?.[first.loc.length - 1]
      return first.msg ? `${String(field ?? 'input')}: ${first.msg}` : 'Invalid input'
    }
  }
  return `Request failed (${status})`
}

/** Calls the backend with the signed-in user's token. The returned object never changes identity,
 *  so it is safe to use inside useEffect/useCallback dependency lists. */
export function useApi() {
  const { getToken } = useAuth()
  const tokenRef = useRef(getToken)
  useEffect(() => {
    tokenRef.current = getToken
  })

  return useMemo(() => {
    async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
      const token = await tokenRef.current()
      if (!token) throw new ApiError(401, 'Please sign in again')
      let res: Response
      try {
        res = await fetch(`${API_BASE}${path}`, {
          method,
          headers: {
            Authorization: `Bearer ${token}`,
            ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
          },
          body: body !== undefined ? JSON.stringify(body) : undefined,
        })
      } catch {
        throw new ApiError(0, 'Could not reach the server. Is the backend running?')
      }
      if (res.status === 204) return undefined as T
      let data: unknown = null
      try {
        data = await res.json()
      } catch {
        /* no JSON body */
      }
      if (!res.ok) throw new ApiError(res.status, messageFrom(data, res.status))
      return data as T
    }
    return {
      get: <T,>(path: string) => request<T>('GET', path),
      post: <T,>(path: string, body?: unknown) => request<T>('POST', path, body ?? {}),
      patch: <T,>(path: string, body: unknown) => request<T>('PATCH', path, body),
      del: (path: string) => request<void>('DELETE', path),
    }
  }, [])
}
