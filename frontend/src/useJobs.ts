import { ref } from 'vue'
import { request, ApiError } from './api.ts'
import type { Job } from './types'

export const terminal = (job: Job) => !['queued', 'running'].includes(job.status)

export function useJobs(signal: AbortSignal, report: (error: unknown) => void) {
  const jobs = ref<Job[]>([])
  const retrying = ref(new Set<string>())
  // Review returns a receipt with an ID, not a job object.
  const pending = new Set<string>()
  function followJob(id: string) { pending.add(id) }
  function activeIds() {
    return new Set([...pending, ...jobs.value.filter(job => !terminal(job)).map(job => job.id)])
  }
  function trackJob(job: Job) {
    pending.delete(job.id)
    const index = jobs.value.findIndex(item => item.id === job.id)
    if (index < 0) jobs.value.unshift(job)
    else if (jobs.value[index]!.updated_at <= job.updated_at) jobs.value[index] = job
  }
  async function fetchJob(id: string, reconciling = false) {
    try {
      const job = await request<Job>('/jobs/' + encodeURIComponent(id), { signal })
      if (signal.aborted) return
      trackJob(job)
      return jobs.value.find(row => row.id === id)
    } catch (reason) {
      if (signal.aborted) return
      if (reason instanceof ApiError && [403, 404, 410, 422].includes(reason.status ?? 0)) {
        pending.delete(id)
        jobs.value = jobs.value.filter(row => row.id !== id)
        if (reconciling && [404, 410].includes(reason.status ?? 0)) return
      }
      report(reason)
    }
  }
  async function restoreJobs(collections: boolean) {
    const rows = await request<Job[]>(collections ? '/collections' : '/jobs?active=true', { signal })
    if (signal.aborted) return
    rows.forEach(trackJob)
    if (collections) return
    // An operation may have finished while offline. Resolve previously active
    // IDs missing from the snapshot once before reloading the visible page.
    const present = new Set(rows.map(job => job.id))
    await Promise.all([...activeIds()].filter(id => !present.has(id)).map(id => fetchJob(id, true)))
  }
  async function pollJobs() {
    const updates = await Promise.all([...activeIds()].map(id => fetchJob(id)))
    return updates.filter((job): job is Job => !!job && terminal(job))
  }
  return { jobs, terminal, retrying, trackJob, followJob, restoreJobs, pollJobs }
}
