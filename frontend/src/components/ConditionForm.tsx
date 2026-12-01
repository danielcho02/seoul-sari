import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode, type Ref } from 'react'
import type { AreaBand, AreaRequest } from '../api/types'
import { toRequest, validateForm, type FieldErrors, type FieldName, type FormValues } from '../lib/form'
import { PRESETS, presetOf } from '../lib/presets'
import { FACTOR_LABELS, normalizeWeights, WEIGHT_KEYS } from '../lib/weights'
import DestinationField from './DestinationField'

interface Props {
  values: FormValues
  onChange: (values: FormValues) => void
  onSubmit: (request: AreaRequest) => void
  busy: boolean
  // steps: 첫 화면(모바일은 한 단계씩, 데스크톱은 한 장에 모두). sheet: 결과 화면의 조건 시트.
  mode?: 'steps' | 'sheet'
  submitLabel?: string
  // API가 422로 거절한 칸(fieldErrorsFromApi). 칸 오류처럼 보이고, 그 칸을 고치거나 다시 제출하면 사라진다.
  serverErrors?: FieldErrors
}

// 단계 제목은 칸 이름과 겹치지 않게 짧은 질문·묶음 이름으로 둔다.
const STEPS = ['어디로 다녀요', '예산', '통근', '우선순위'] as const
const STEP_FIELDS: readonly FieldName[][] = [['destination'], ['maxDeposit', 'maxRent'], ['maxCommute'], ['weights', 'minBuildYear']]
const FIELD_ORDER = STEP_FIELDS.flat()
const stepOf = (field: FieldName) => STEP_FIELDS.findIndex((fs) => fs.includes(field))
const FOCUSABLE = 'input:not([disabled]), select:not([disabled]), button:not([disabled])'

const AREA_BANDS: readonly { value: AreaBand; label: string }[] = [
  { value: 'le33', label: '33㎡ 이하' },
  { value: '33to60', label: '33~60㎡' },
  { value: 'gt60', label: '60㎡ 초과' },
]

// 화면에는 짧은 이름만, 스크린 리더에는 단위까지 읽힌다.
const sr = (text: string) => <span className="sr-only">{text}</span>

export default function ConditionForm({ values, onChange, onSubmit, busy, mode = 'steps', submitLabel = '동네 찾기', serverErrors }: Props) {
  const id = useId()
  const form = useRef<HTMLFormElement>(null)
  // 클라이언트 검사 오류(errors)와 API가 422로 거절한 칸(serverErrors, App이 그 값을 고치면 뺀다)을 따로 두고 합쳐 보인다.
  // 서버 쪽은 App의 상태에서 바로 내려오므로, 다시 찾아 성공하거나 칸을 고치면 따로 지우지 않아도 사라진다.
  const [errors, setErrors] = useState<FieldErrors>(() => (mode === 'sheet' ? validateForm(values) : {}))
  const shown: FieldErrors = Object.fromEntries(FIELD_ORDER.map((f) => [f, errors[f] ?? serverErrors?.[f]]))
  // 입력 화면(steps)은 서버가 거절한 첫 칸의 단계를 열고 그 칸에 초점을 준다. 시트는 useDialog가 aria-invalid 칸에 준다.
  const firstServerField = FIELD_ORDER.find((f) => serverErrors?.[f])
  const [step, setStep] = useState(() => (mode === 'steps' && firstServerField ? stepOf(firstServerField) : 0))
  const [customOpen, setCustomOpen] = useState(false)
  const [moreOpen, setMoreOpen] = useState(!!shown.minBuildYear)
  // 단계가 바뀐 뒤 그 단계(또는 오류 칸)로 초점을 옮긴다. 모바일에서 숨은 단계는 바뀐 다음에야 초점을 받을 수 있다.
  const focusNext = useRef<string | null>(mode === 'steps' ? (firstServerField ?? null) : null)
  const destinationRef = useRef<HTMLInputElement | HTMLSelectElement>(null)
  const depositRef = useRef<HTMLInputElement>(null)
  const rentRef = useRef<HTMLInputElement>(null)
  const commuteRef = useRef<HTMLInputElement>(null)
  const weightsRef = useRef<HTMLInputElement>(null)
  const yearRef = useRef<HTMLInputElement>(null)
  const shares = normalizeWeights(values.weights)
  const preset = presetOf(values.weights)
  const showSliders = customOpen || !preset || !!shown.weights
  // 더 보기 안의 칸에 오류가 있으면 펼쳐 둔다(숨은 칸은 초점을 받을 수 없다).
  const showMore = moreOpen || !!shown.minBuildYear
  const steps = mode === 'steps'
  const last = STEPS.length - 1

  useEffect(() => {
    const target = focusNext.current
    if (!target) return
    focusNext.current = null
    const fields = { destination: destinationRef, maxDeposit: depositRef, maxRent: rentRef, maxCommute: commuteRef, weights: weightsRef, minBuildYear: yearRef }
    if (target in fields) fields[target as FieldName].current?.focus()
    else form.current?.querySelector(`[data-step="${target}"]`)?.querySelector<HTMLElement>(FOCUSABLE)?.focus()
  }, [step, errors])

  // 고친 칸의 오류는 바로 지운다. 나머지는 다음 검사 때 다시 본다.
  const set = <K extends keyof FormValues>(key: K, value: FormValues[K]) => {
    onChange({ ...values, [key]: value })
    setErrors((e) => (key in e ? { ...e, [key]: undefined } : e))
  }

  function showErrors(found: FieldErrors, only: readonly FieldName[]) {
    const first = only.find((f) => found[f])
    setErrors((e) => ({ ...e, ...Object.fromEntries(only.map((f) => [f, found[f]])) }))
    if (!first) return false
    focusNext.current = first
    setStep(stepOf(first))
    return true
  }

  function next() {
    if (showErrors(validateForm(values), STEP_FIELDS[step])) return
    focusNext.current = String(step + 1)
    setStep(step + 1)
  }

  function back() {
    focusNext.current = String(step - 1)
    setStep(step - 1)
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault()
    if (showErrors(validateForm(values), FIELD_ORDER)) return
    onSubmit(toRequest(values))
  }

  const weightsError = `${id}-weights-error`
  const section = (i: number, body: ReactNode) => (
    <section className="step" data-step={i} data-active={!steps || i === step} aria-labelledby={`${id}-s${i}`}>
      <h3 id={`${id}-s${i}`} className="step-title">
        {STEPS[i]}
      </h3>
      {body}
    </section>
  )

  return (
    <form ref={form} className={`condition-form is-${mode}`} noValidate onSubmit={handleSubmit}>
      {steps && (
        <ol className="progress" aria-label="진행 단계">
          {STEPS.map((name, i) => (
            <li key={name} aria-current={i === step ? 'step' : undefined} className={i <= step ? 'is-done' : undefined}>
              <span className="sr-only">
                {i + 1}/{STEPS.length} {name}
              </span>
            </li>
          ))}
        </ol>
      )}

      {section(
        0,
        <DestinationField value={values.destination} onChange={(d) => set('destination', d)} error={shown.destination} ref={destinationRef} />,
      )}
      {section(
        1,
        <div className="field-row">
          <NumberField label={<>{sr('최대')} 보증금 {sr('(만원)')}</>} unit="만원" value={values.maxDeposit} error={shown.maxDeposit} ref={depositRef} onChange={(v) => set('maxDeposit', v)} />
          <NumberField label={<>{sr('최대')} 월세 {sr('(만원)')}</>} unit="만원" value={values.maxRent} error={shown.maxRent} ref={rentRef} onChange={(v) => set('maxRent', v)} />
        </div>,
      )}
      {section(
        2,
        <NumberField label={<>최대 {sr('통근시간')} {sr('(분)')}</>} unit="분" value={values.maxCommute} error={shown.maxCommute} ref={commuteRef} onChange={(v) => set('maxCommute', v)} />,
      )}
      {section(
        3,
        <>
          <fieldset className="choice presets">
            <legend className="sr-only">우선순위</legend>
            {PRESETS.map((p) => (
              <label key={p.id} className="chip">
                <input type="radio" name={`${id}-preset`} checked={preset?.id === p.id} onChange={() => set('weights', { safety: 0, ...p.weights })} />
                {p.label}
              </label>
            ))}
          </fieldset>
          <button
            type="button"
            className="disclosure"
            aria-expanded={showSliders}
            aria-controls={`${id}-weights`}
            onClick={() => setCustomOpen(!showSliders)}
            disabled={!preset}
          >
            직접 조절
          </button>
          <fieldset
            id={`${id}-weights`}
            className="weights"
            hidden={!showSliders}
            aria-describedby={shown.weights ? weightsError : undefined}
          >
            <legend>중요도</legend>
            <span className="weight-total">합계 {shares ? 100 : 0}</span>
            <div className="weight-stack" aria-hidden="true">
              {WEIGHT_KEYS.map((k) => (
                <span key={k} className={`factor-${k}`} style={{ flexGrow: shares?.[k] ?? 0 }} />
              ))}
            </div>
            {WEIGHT_KEYS.map((k, i) => {
              const share = shares?.[k] ?? 0
              return (
                <div key={k} className={`weight factor-${k}`}>
                  <label htmlFor={`${id}-w-${k}`}>{FACTOR_LABELS[k]}</label>
                  <input
                    id={`${id}-w-${k}`}
                    ref={i === 0 ? weightsRef : undefined}
                    type="range"
                    min={0}
                    max={100}
                    step={5}
                    value={values.weights[k] ?? 0}
                    aria-valuetext={`반영 ${share}%`}
                    aria-invalid={shown.weights ? true : undefined}
                    aria-describedby={shown.weights ? weightsError : undefined}
                    onChange={(e) => set('weights', { ...values.weights, [k]: Number(e.target.value) })}
                  />
                  <output htmlFor={`${id}-w-${k}`} aria-hidden="true">
                    {share}
                  </output>
                </div>
              )
            })}
            {shown.weights && (
              <p id={weightsError} className="field-error" role="alert">
                {shown.weights}
              </p>
            )}
          </fieldset>

          <button type="button" className="disclosure" aria-expanded={showMore} aria-controls={`${id}-more`} onClick={() => setMoreOpen(!showMore)}>
            더 보기
          </button>
          <div id={`${id}-more`} className="more" hidden={!showMore}>
            <fieldset className="choice">
              <legend>면적</legend>
              {AREA_BANDS.map((b) => (
                <label key={b.value} className="chip">
                  <input type="radio" name={`${id}-band`} value={b.value} checked={values.areaBand === b.value} onChange={() => set('areaBand', b.value)} />
                  {b.label}
                </label>
              ))}
            </fieldset>
            <NumberField
              label={<>{sr('최소')} 건축연도 {sr('(년 이후)')}</>}
              unit="년 이후"
              value={values.minBuildYear}
              error={shown.minBuildYear}
              hint="건물 후보에만 적용해요. 비우면 제한 없음."
              isRequired={false}
              ref={yearRef}
              onChange={(v) => set('minBuildYear', v)}
            />
            <fieldset className="choice">
              <legend>교통</legend>
              <label className="chip">
                <input type="radio" name={`${id}-mode`} value="subway" defaultChecked />
                지하철
              </label>
              <label className="chip chip-disabled">
                <input type="radio" name={`${id}-mode`} value="bus" disabled />
                버스 <small>준비 중</small>
              </label>
            </fieldset>
          </div>
        </>,
      )}

      <div className={`form-actions${steps && step < last ? ' is-mid' : ''}`}>
        {steps && step > 0 && (
          <button type="button" className="button-secondary step-nav" onClick={back}>
            이전
          </button>
        )}
        {steps && step < last && (
          <button type="button" className="button-secondary step-nav step-next" onClick={next}>
            다음
          </button>
        )}
        <button type="submit" className="button-primary" disabled={busy}>
          {submitLabel}
        </button>
      </div>
    </form>
  )
}

interface NumberFieldProps {
  label: ReactNode
  unit: string
  value: string
  error?: string
  // 칸 아래 늘 보이는 도움말(설명으로 연결된다).
  hint?: string
  isRequired?: boolean
  ref: Ref<HTMLInputElement>
  onChange: (value: string) => void
}

function NumberField({ label, unit, value, error, hint, isRequired = true, ref, onChange }: NumberFieldProps) {
  const id = useId()
  const described = [hint && `${id}-hint`, error && `${id}-error`].filter(Boolean).join(' ')
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <div className="input-unit">
        <input
          id={id}
          ref={ref}
          type="text"
          inputMode="numeric"
          autoComplete="off"
          value={value}
          aria-required={isRequired ? true : undefined}
          aria-invalid={error ? true : undefined}
          aria-describedby={described || undefined}
          onChange={(e) => onChange(e.target.value)}
        />
        <span aria-hidden="true">{unit}</span>
      </div>
      {hint && (
        <p id={`${id}-hint`} className="field-hint">
          {hint}
        </p>
      )}
      {error && (
        <p id={`${id}-error`} className="field-error" role="alert">
          {error}
        </p>
      )}
    </div>
  )
}
