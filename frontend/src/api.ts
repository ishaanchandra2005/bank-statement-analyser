export type Status = 'QUEUED' | 'INITIATED' | 'COMPLETED' | 'ERRORED'

export interface Meta {
  statuses: Status[]
  subStatuses: string[]
  scanPolicies: string[]
  pageSizes: number[]
  maxFiles: number
  maxTotalBytes: number
  today: string
}

export interface RequestSummary {
  runId: string
  trackingId: string
  documentType: string
  pageCount: number | null
  fileCount: number
  createdBy: string
  createdAt: string
  completedAt: string | null
  status: Status
  subStatus: string | null
}

export interface RequestPage {
  items: RequestSummary[]
  total: number
  page: number
  pageSize: number
  pageCount: number
}

export interface MissingFields {
  type: number
  startDate: number
  valueDate: number
  transactionTimestamp: number
  amount: number
  balance: number
}

export interface FileView {
  id: number
  name: string
  sizeBytes: number
  pageCount: number | null
  responseStatus: string
  errorReason: string | null
  errorSummary: string | null
  warnings: string[]
  missingFields: MissingFields | null
}

export interface RequestErrors {
  runId: string
  trackingId: string
  status: Status
  subStatus: string | null
  files: FileView[]
}

export interface RequestConfig {
  recentTransactionMonths: number | null
  scanPolicy: string
  odCcLimits: { accountNumber: string | null; limit: string }[]
  relatedEntities: { name: string | null; mobile: string | null; accountNumber: string | null }[]
}

export interface RequestDetail extends RequestSummary {
  config: RequestConfig
  files: FileView[]
}

export interface RequestFilters {
  dateFrom: string
  dateTo: string
  status: string
  trackingId: string
  createdBy: string
}

export interface FieldError {
  field: string
  message: string
}

export class ApiError extends Error {
  errors: FieldError[]

  constructor(errors: FieldError[]) {
    super(errors.map((error) => error.message).join(' '))
    this.errors = errors
  }
}

async function call<T>(url: string, init?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(url, init)
  } catch {
    throw new ApiError([{ field: '', message: 'Cannot reach the Astra Analyzer server.' }])
  }
  // The session ended (or never began): the app shows the sign-in page.
  if (response.status === 401) window.dispatchEvent(new Event(SIGNED_OUT))
  if (!response.ok) throw new ApiError(await readErrors(response))
  return (response.status === 204 ? undefined : await response.json()) as T
}

export const SIGNED_OUT = 'astra:signed-out'

export interface User {
  id: number
  email: string
  name: string
  role: 'SUPER_ADMIN' | 'ADMIN'
  active: boolean
  locked: boolean
  lastLoginAt: string | null
}
export const ROLE_NAMES: Record<User['role'], string> = { SUPER_ADMIN: 'Super Admin', ADMIN: 'Admin' }

const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
})

export const getCaptcha = () => call<{ id: string; image: string }>('/api/auth/captcha')
export const signIn = (form: { email: string; password: string; captchaId: string; captchaAnswer: string }) =>
  call<User>('/api/auth/login', json('POST', form))
export const signOut = () => call<void>('/api/auth/logout', { method: 'POST' })
/** Whoever is signed in, or null. Asked directly so that "nobody" is an answer, not an error. */
export async function getMe(): Promise<User | null> {
  const response = await fetch('/api/auth/me')
  if (response.status === 401) return null
  if (!response.ok) throw new ApiError(await readErrors(response))
  return (await response.json()) as User
}
export const changeOwnPassword = (current: string, password: string) =>
  call<void>('/api/auth/password', json('POST', { current, password }))
export const listUsers = () => call<User[]>('/api/users')
export const createAdmin = (form: { email: string; name: string; password: string }) =>
  call<User>('/api/users', json('POST', form))
export const changeUser = (id: number, change: { active?: boolean; password?: string }) =>
  call<User>(`/api/users/${id}`, json('PATCH', change))

async function readErrors(response: Response): Promise<FieldError[]> {
  try {
    const body = await response.json()
    if (Array.isArray(body.errors)) return body.errors as FieldError[]
    if (typeof body.detail === 'string') return [{ field: '', message: body.detail }]
  } catch {
    // fall through to the generic message
  }
  return [{ field: '', message: `The server returned an error (${response.status}).` }]
}

export const getMeta = () => call<Meta>('/api/meta')

export interface BankSupport {
  name: string
  tested: number
  verified: number
  level: string
}
export const getBanks = () => call<BankSupport[]>('/api/banks')

export function listRequests(filters: RequestFilters, page: number, pageSize: number) {
  const params = new URLSearchParams({ page: String(page), pageSize: String(pageSize) })
  for (const [key, value] of Object.entries(filters)) {
    if (value.trim()) params.set(key, value.trim())
  }
  return call<RequestPage>(`/api/requests?${params}`)
}

export const getRequest = (runId: string) =>
  call<RequestDetail>(`/api/requests/${encodeURIComponent(runId)}`)

export const getRequestErrors = (runId: string) =>
  call<RequestErrors>(`/api/requests/${encodeURIComponent(runId)}/errors`)

export interface CategoryPeriod {
  code: string
  amount: { total: number; average: number }
  count: { total: number }
}
export interface MonthAnalysis {
  month: string
  fullMonth: boolean
  incomeAmount: number
  expensesAmount: number
  savingAmount: number
  balance: { closingBalanceAmount: number; averageBalanceAmount: number }
}
export interface Recurring {
  descriptionSource: string
  monthlyAverageAmount: number
  matchedTransactionsCount: number
  averageGapDays: number
  category: string
}
export interface Transaction {
  transactionId: string
  bookingDate: string
  amount: number
  description: string
  category: string
  additionalInformation: string
  balance?: { amount: number }
}
export interface RiskTotals {
  periodTotalTransactionsAmount: number
  periodTotalTransactionsCount: number
  monthlyAverageTransactionsAmount: number
  monthlyAverageTransactionsCount: number
}
export interface Score {
  score: number
  area: string
  tranche: number // 1 is the highest risk, 5 the lowest and 0 means no score
}
export interface Balances {
  totalBalanceAmount: number
  averageBalanceAmount: number
}
export interface Report {
  output: {
    analytics: {
      consumer: {
        base: {
          subject: {
            dataPeriod: { startDate: string; endDate: string; daysCount: number }
            kpi: { balance: Balances }
            connections: {
              connectionId: string
              accounts: { accountId: string; dataPeriod: { endDate: string }; kpi: { balance: Balances } }[]
            }[]
          }
        }
        risk: {
          // As in CRIF's output, a part with nothing in it is left out.
          cash?: { deposit?: RiskTotals; withdrawal?: RiskTotals & { incomeRatio: number } }
          indebtedness?: { loanInstalment?: RiskTotals; creditCard?: RiskTotals; total: RiskTotals; incomeRatio: number }
          unsuccessfulDirectDebit?: { chargeBack: RiskTotals }
        }
        cashFlow: {
          monthlyAnalysis: MonthAnalysis[]
          periodAnalysis: {
            incomeAmount: { total: number; average: number }
            incomeByCategory: CategoryPeriod[]
            expensesAmount: { total: number; average: number }
            expensesByCategory: CategoryPeriod[]
            savingAmount: { total: number }
            savingRatio: number
            incomeExpensesRatio: number
            monthsWithNegativeSavingCount: number
          }
          insights: {
            recurringIncomes: { data: Recurring[] }
            recurringExpenses: { data: Recurring[] }
            expensesRunwayMonths: number
            savingRunwayMonths?: number
          }
        }
      }
    }
    categorizedTransactions: { accountId: string; transactions: Transaction[] }[]
  }
  quality: {
    warnings: string[]
    genericShare: number
    proposedInstalments: number
    loanDisbursals: number
    totalCredits: number
    totalDebits: number
  }
  categoryNames: Record<string, string>
  score: Score
}

export const getReport = (runId: string) =>
  call<Report>(`/api/requests/${encodeURIComponent(runId)}/report`)

export const downloadUrl = (runId: string) => `/api/requests/${encodeURIComponent(runId)}/download`

export const excelUrl = (runId: string) => `/api/requests/${encodeURIComponent(runId)}/excel`

const RUPEES = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' })
export const formatMoney = (value: number) => RUPEES.format(value)

/** 1802000 as 18.02L, the way CRIF shortens amounts. */
export function formatShort(value: number): string {
  const size = Math.abs(value)
  const units = [[1e7, 'Cr'], [1e5, 'L'], [1e3, 'K']] as const
  const [by, unit] = units.find(([limit]) => size >= limit) ?? [1, '']
  return `${Number((value / by).toFixed(2))}${unit}`
}

export function submitRequest(trackingId: string, config: object, files: File[]) {
  const form = new FormData()
  form.set('trackingId', trackingId)
  form.set('config', JSON.stringify(config))
  for (const file of files) form.append('files', file)
  return call<RequestDetail>('/api/requests', { method: 'POST', body: form })
}

export function formatDateTime(iso: string): string {
  const date = new Date(iso)
  const pad = (value: number) => String(value).padStart(2, '0')
  const day = `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
  return `${day} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

export const label = (code: string) => code.replaceAll('_', ' ')
