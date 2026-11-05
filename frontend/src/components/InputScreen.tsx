import type { AreaRequest } from '../api/types'
import type { FieldErrors, FormValues } from '../lib/form'
import ConditionForm from './ConditionForm'
import { GuSlideshow } from './Media'

interface Props {
  values: FormValues
  onChange: (values: FormValues) => void
  onSubmit: (request: AreaRequest) => void
  busy: boolean
  reloadNote: boolean
  serverErrors?: FieldErrors
}

// 첫 화면 = 조건 입력. 따로 소개 화면을 두지 않는다. 뒤에는 구 사진이 천천히 바뀐다.
export default function InputScreen({ values, onChange, onSubmit, busy, reloadNote, serverErrors }: Props) {
  return (
    <main id="main" tabIndex={-1} className="input-screen" aria-labelledby="input-title">
      <GuSlideshow />
      <div className="input-scrim" aria-hidden="true" />
      <section className="input-card">
        <h2 id="input-title" className="input-title">
          어디서 살까
        </h2>
        {reloadNote && (
          <p role="status" className="note">
            새로고침하면 처음부터 다시 입력해요
          </p>
        )}
        <ConditionForm values={values} onChange={onChange} onSubmit={onSubmit} busy={busy} mode="steps" serverErrors={serverErrors} />
      </section>
    </main>
  )
}
