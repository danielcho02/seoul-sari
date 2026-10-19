import { useId, useRef, useState, type FormEvent, type Ref } from 'react'
import type { AreaBand, AreaRequest, FactorKey } from '../api/types'
import { INITIAL_FORM, toRequest, validateForm, type FieldErrors, type FieldName, type FormValues } from '../lib/form'
import { FACTOR_LABELS, FACTORS, normalizeWeights } from '../lib/weights'
import DestinationField from './DestinationField'

interface Props {
  onSubmit: (request: AreaRequest) => void
  busy: boolean
}

const FIELD_ORDER: readonly FieldName[] = ['destination', 'maxDeposit', 'maxRent', 'maxCommute', 'weights']

const AREA_BANDS: readonly { value: AreaBand; label: string }[] = [
  { value: 'le33', label: '33㎡ 이하' },
  { value: '33_60', label: '33~60㎡' },
  { value: 'gt60', label: '60㎡ 초과' },
]

export default function ConditionForm({ onSubmit, busy }: Props) {
  const id = useId()
  const [values, setValues] = useState<FormValues>(INITIAL_FORM)
  const [errors, setErrors] = useState<FieldErrors>({})
  // 오류가 난 첫 칸으로 초점을 옮길 때 쓴다.
  const destinationRef = useRef<HTMLInputElement | HTMLSelectElement>(null)
  const depositRef = useRef<HTMLInputElement>(null)
  const rentRef = useRef<HTMLInputElement>(null)
  const commuteRef = useRef<HTMLInputElement>(null)
  const weightsRef = useRef<HTMLInputElement>(null)
  const shares = normalizeWeights(values.weights)

  // 고친 칸의 오류는 바로 지운다. 나머지는 다음 제출 때 다시 검사한다.
  const set = <K extends keyof FormValues>(key: K, value: FormValues[K]) => {
    setValues((v) => ({ ...v, [key]: value }))
    setErrors((e) => (key in e ? { ...e, [key]: undefined } : e))
  }
  function handleSubmit(e: FormEvent) {
    e.preventDefault()
    const found = validateForm(values)
    setErrors(found)
    const first = FIELD_ORDER.find((f) => found[f])
    if (first) {
      const refs = { destination: destinationRef, maxDeposit: depositRef, maxRent: rentRef, maxCommute: commuteRef, weights: weightsRef }
      return refs[first].current?.focus()
    }
    onSubmit(toRequest(values))
  }

  const weightsHint = `${id}-weights-hint`
  const weightsError = `${id}-weights-error`

  return (
    <form className="condition-form" noValidate onSubmit={handleSubmit}>
      <DestinationField
        value={values.destination}
        onChange={(d) => set('destination', d)}
        error={errors.destination}
        ref={destinationRef}
      />

      <div className="field-row">
        <NumberField label="최대 보증금 (만원)" value={values.maxDeposit} error={errors.maxDeposit} ref={depositRef} onChange={(v) => set('maxDeposit', v)} />
        <NumberField label="최대 월세 (만원)" value={values.maxRent} error={errors.maxRent} ref={rentRef} onChange={(v) => set('maxRent', v)} />
      </div>
      <NumberField label="최대 통근시간 (분)" value={values.maxCommute} error={errors.maxCommute} ref={commuteRef} onChange={(v) => set('maxCommute', v)} />

      <fieldset className="weights" aria-describedby={errors.weights ? `${weightsHint} ${weightsError}` : weightsHint}>
        <legend>중요도</legend>
        <p id={weightsHint} className="field-hint">
          합이 100이 되도록 자동으로 맞춥니다.
        </p>
        <div className="weight-stack" aria-hidden="true">
          {FACTORS.map((k) => (
            <span key={k} className={`factor-${k}`} style={{ flexGrow: shares?.[k] ?? 0 }} />
          ))}
        </div>
        {FACTORS.map((k: FactorKey, i) => {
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
                value={values.weights[k]}
                aria-valuetext={`반영 ${share}%`}
                onChange={(e) => set('weights', { ...values.weights, [k]: Number(e.target.value) })}
              />
              <output htmlFor={`${id}-w-${k}`} aria-hidden="true">
                {share}%
              </output>
            </div>
          )
        })}
        <p className="weight-total">합계 {shares ? 100 : 0}%</p>
        {errors.weights && (
          <p id={weightsError} className="field-error">
            {errors.weights}
          </p>
        )}
      </fieldset>

      <fieldset className="choice">
        <legend>선호 면적</legend>
        {AREA_BANDS.map((b) => (
          <label key={b.value} className="chip">
            <input
              type="radio"
              name={`${id}-band`}
              value={b.value}
              checked={values.areaBand === b.value}
              onChange={() => set('areaBand', b.value)}
            />
            {b.label}
          </label>
        ))}
      </fieldset>

      <fieldset className="choice">
        <legend>교통수단</legend>
        <label className="chip">
          <input type="radio" name={`${id}-mode`} value="subway" defaultChecked />
          지하철
        </label>
        <label className="chip chip-disabled">
          <input type="radio" name={`${id}-mode`} value="bus" disabled />
          버스 (준비 중)
        </label>
        <p className="field-hint">통근시간은 지하철 기준</p>
      </fieldset>

      <button type="submit" className="button-primary" disabled={busy}>
        추천 받기
      </button>
    </form>
  )
}

interface NumberFieldProps {
  label: string
  value: string
  error?: string
  ref: Ref<HTMLInputElement>
  onChange: (value: string) => void
}

function NumberField({ label, value, error, ref, onChange }: NumberFieldProps) {
  const id = useId()
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        ref={ref}
        type="text"
        inputMode="numeric"
        autoComplete="off"
        value={value}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${id}-error` : undefined}
        onChange={(e) => onChange(e.target.value)}
      />
      {error && (
        <p id={`${id}-error`} className="field-error">
          {error}
        </p>
      )}
    </div>
  )
}
