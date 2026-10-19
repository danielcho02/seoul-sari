import { useId, useRef, useState, type FormEvent, type ReactNode, type Ref } from 'react'
import type { AreaBand, AreaRequest, FactorKey } from '../api/types'
import { toRequest, validateForm, type FieldErrors, type FieldName, type FormValues } from '../lib/form'
import { FACTOR_LABELS, FACTORS, normalizeWeights } from '../lib/weights'
import DestinationField from './DestinationField'

interface Props {
  values: FormValues
  onChange: (values: FormValues) => void
  onSubmit: (request: AreaRequest) => void
  busy: boolean
}

const FIELD_ORDER: readonly FieldName[] = ['destination', 'maxDeposit', 'maxRent', 'maxCommute', 'weights']

const AREA_BANDS: readonly { value: AreaBand; label: string }[] = [
  { value: 'le33', label: '33㎡ 이하' },
  { value: '33_60', label: '33~60㎡' },
  { value: 'gt60', label: '60㎡ 초과' },
]

// 화면에는 짧은 이름만, 스크린 리더에는 단위까지 읽힌다.
const sr = (text: string) => <span className="sr-only">{text}</span>

export default function ConditionForm({ values, onChange, onSubmit, busy }: Props) {
  const id = useId()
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
    onChange({ ...values, [key]: value })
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
        <NumberField label={<>{sr('최대')} 보증금 {sr('(만원)')}</>} unit="만원" value={values.maxDeposit} error={errors.maxDeposit} ref={depositRef} onChange={(v) => set('maxDeposit', v)} />
        <NumberField label={<>{sr('최대')} 월세 {sr('(만원)')}</>} unit="만원" value={values.maxRent} error={errors.maxRent} ref={rentRef} onChange={(v) => set('maxRent', v)} />
      </div>
      <NumberField label={<>{sr('최대')} 통근{sr('시간')} {sr('(분)')}</>} unit="분" value={values.maxCommute} error={errors.maxCommute} ref={commuteRef} onChange={(v) => set('maxCommute', v)} />

      <fieldset className="choice">
        <legend>면적</legend>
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

      <fieldset className="weights" aria-describedby={errors.weights ? weightsError : undefined}>
        <legend>중요도</legend>
        <span className="weight-total">합계 {shares ? 100 : 0}</span>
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
                {share}
              </output>
            </div>
          )
        })}
        {errors.weights && (
          <p id={weightsError} className="field-error">
            {errors.weights}
          </p>
        )}
      </fieldset>

      <button type="submit" className="button-primary" disabled={busy}>
        추천 받기
      </button>
    </form>
  )
}

interface NumberFieldProps {
  label: ReactNode
  unit: string
  value: string
  error?: string
  ref: Ref<HTMLInputElement>
  onChange: (value: string) => void
}

function NumberField({ label, unit, value, error, ref, onChange }: NumberFieldProps) {
  const id = useId()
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
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? `${id}-error` : undefined}
          onChange={(e) => onChange(e.target.value)}
        />
        <span aria-hidden="true">{unit}</span>
      </div>
      {error && (
        <p id={`${id}-error`} className="field-error">
          {error}
        </p>
      )}
    </div>
  )
}
