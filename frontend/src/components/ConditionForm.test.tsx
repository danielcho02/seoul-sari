import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { INITIAL_FORM, PRESET_DESTINATIONS, type FormValues } from '../lib/form'
import ConditionForm from './ConditionForm'

// 폼 값은 App이 들고 있다. 테스트에서는 같은 일을 하는 얇은 껍데기를 쓴다.
function Harness({ onSubmit, busy, mode, start }: { onSubmit: () => void; busy: boolean; mode?: 'steps' | 'sheet'; start?: FormValues }) {
  const [values, setValues] = useState(start ?? INITIAL_FORM)
  return <ConditionForm values={values} onChange={setValues} onSubmit={onSubmit} busy={busy} mode={mode} />
}

function setup({ busy = false, mode, start }: { busy?: boolean; mode?: 'steps' | 'sheet'; start?: FormValues } = {}) {
  const onSubmit = vi.fn()
  const user = userEvent.setup()
  render(<Harness onSubmit={onSubmit} busy={busy} mode={mode} start={start} />)
  return { onSubmit, user }
}

const slider = (name: string) => screen.getByRole('slider', { name })
const currentStep = () => within(screen.getByRole('list', { name: '진행 단계' })).getAllByRole('listitem').findIndex((li) => li.getAttribute('aria-current') === 'step')

describe('ConditionForm (steps)', () => {
  it('labels every control and starts from the P1 conditions', () => {
    setup()
    expect(screen.getByRole('combobox', { name: '목적지' })).toHaveValue('')
    expect(screen.getByRole('textbox', { name: '최대 보증금 (만원)' })).toHaveValue('1000')
    expect(screen.getByRole('textbox', { name: '최대 월세 (만원)' })).toHaveValue('60')
    expect(screen.getByRole('textbox', { name: '최대 통근시간 (분)' })).toHaveValue('40')
    expect(screen.getByRole('radio', { name: '가격 우선' })).toBeChecked()
    expect(screen.getByRole('button', { name: '동네 찾기' })).toBeInTheDocument()
  })

  it('walks the four steps with next/back and validates the current step only', async () => {
    const { user } = setup()
    expect(currentStep()).toBe(0)
    expect(screen.queryByRole('button', { name: '이전' })).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '다음' }))
    expect(currentStep()).toBe(0)
    const destination = screen.getByRole('combobox', { name: '목적지' })
    expect(destination).toHaveFocus()
    expect(destination).toHaveAccessibleDescription('목적지를 고르세요.')

    await user.selectOptions(destination, '강남역 (2호선·신분당선)')
    expect(destination).not.toHaveAttribute('aria-invalid')
    await user.click(screen.getByRole('button', { name: '다음' }))
    expect(currentStep()).toBe(1)
    expect(screen.getByRole('textbox', { name: '최대 보증금 (만원)' })).toHaveFocus()

    await user.clear(screen.getByRole('textbox', { name: '최대 월세 (만원)' }))
    await user.click(screen.getByRole('button', { name: '다음' }))
    expect(currentStep()).toBe(1)
    expect(screen.getByRole('textbox', { name: '최대 월세 (만원)' })).toHaveFocus()

    await user.type(screen.getByRole('textbox', { name: '최대 월세 (만원)' }), '80')
    await user.click(screen.getByRole('button', { name: '다음' }))
    await user.click(screen.getByRole('button', { name: '다음' }))
    expect(currentStep()).toBe(3)
    expect(screen.queryByRole('button', { name: '다음' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '이전' }))
    expect(currentStep()).toBe(2)
  })

  it('submits from any step with Enter and jumps to the first invalid step', async () => {
    const { onSubmit, user } = setup()
    await user.type(screen.getByRole('textbox', { name: '최대 통근시간 (분)' }), '{Enter}')
    expect(onSubmit).not.toHaveBeenCalled()
    expect(currentStep()).toBe(0)
    expect(screen.getByRole('combobox', { name: '목적지' })).toHaveFocus()

    await user.selectOptions(screen.getByRole('combobox', { name: '목적지' }), '광화문역 (5호선)')
    await user.type(screen.getByRole('textbox', { name: '최대 통근시간 (분)' }), '{Enter}')
    expect(onSubmit).toHaveBeenCalledTimes(1)
  })

  it('maps priority presets to weights and keeps the five sliders behind 직접 조절', async () => {
    const { onSubmit, user } = setup()
    const custom = screen.getByRole('button', { name: '직접 조절' })
    expect(custom).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByRole('slider', { name: '주거비' })).not.toBeInTheDocument()

    await user.click(screen.getByRole('radio', { name: '통근 우선' }))
    await user.click(custom)
    expect(slider('통근')).toHaveAttribute('aria-valuetext', '반영 50%')
    expect(slider('안심')).toHaveValue('0')
    expect(slider('안심')).toHaveAttribute('aria-valuetext', '반영 0%')
    expect(screen.getByText('합계 100')).toBeInTheDocument()

    await user.click(screen.getByRole('radio', { name: '균형' }))
    expect(slider('주거비')).toHaveAttribute('aria-valuetext', '반영 25%')

    await user.selectOptions(screen.getByRole('combobox', { name: '목적지' }), '광화문역 (5호선)')
    await user.click(screen.getByRole('button', { name: '동네 찾기' }))
    expect(onSubmit.mock.calls[0][0].weights).toEqual({ cost: 25, commute: 25, station: 25, amenity: 25 })
  })

  it('shows no preset as checked after hand-tuning and normalizes the sliders to 100', async () => {
    const { user } = setup()
    await user.click(screen.getByRole('button', { name: '직접 조절' }))
    fireEvent.change(slider('주거비'), { target: { value: '50' } })
    fireEvent.change(slider('통근'), { target: { value: '50' } })
    fireEvent.change(slider('역 접근성'), { target: { value: '50' } })
    fireEvent.change(slider('생활편의'), { target: { value: '0' } })

    expect(slider('주거비')).toHaveAttribute('aria-valuetext', '반영 34%')
    expect(slider('통근')).toHaveAttribute('aria-valuetext', '반영 33%')
    for (const name of ['가격 우선', '통근 우선', '균형', '역세권']) expect(screen.getByRole('radio', { name })).not.toBeChecked()
  })

  it('refuses all-zero importance', async () => {
    const zero = { ...INITIAL_FORM, weights: { cost: 0, commute: 0, station: 0, amenity: 0, safety: 0 } }
    const { onSubmit, user } = setup({ start: { ...zero, destination: { label: 'x', lat: 37.5, lng: 127 } } })
    await user.click(screen.getByRole('button', { name: '동네 찾기' }))
    expect(onSubmit).not.toHaveBeenCalled()
    expect(screen.getByRole('group', { name: '중요도' })).toHaveAccessibleDescription(expect.stringContaining('중요도를 하나 이상 0보다 크게 두세요.'))
    expect(slider('주거비')).toHaveFocus()
  })

  it('keeps area band and transport under 더 보기 (subway fixed, bus not ready)', async () => {
    const { user } = setup()
    expect(screen.queryByRole('radio', { name: '33㎡ 이하' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '더 보기' }))
    expect(screen.getByRole('radio', { name: '33㎡ 이하' })).toBeChecked()
    expect(screen.getByRole('radio', { name: '지하철' })).toBeChecked()
    expect(screen.getByRole('radio', { name: '버스 준비 중' })).toBeDisabled()
  })

  it('offers an optional build-year floor under 더 보기, for building candidates only', async () => {
    const { user } = setup()
    await user.click(screen.getByRole('button', { name: '더 보기' }))
    const year = screen.getByRole('textbox', { name: '최소 건축연도 (년 이후)' })
    expect(year).toHaveValue('')
    expect(year).not.toBeRequired()
    expect(year).toHaveAccessibleDescription(/건물 후보에만/)
  })

  it('validates the build year on submit, opens 더 보기 and focuses the field', async () => {
    const onSubmit = vi.fn()
    const user = userEvent.setup()
    render(<Harness onSubmit={onSubmit} busy={false} mode="sheet" start={{ ...INITIAL_FORM, destination: PRESET_DESTINATIONS[0], minBuildYear: '1800' }} />)
    await user.click(screen.getByRole('button', { name: '동네 찾기' }))
    expect(onSubmit).not.toHaveBeenCalled()
    const year = screen.getByRole('textbox', { name: '최소 건축연도 (년 이후)' })
    expect(year).toHaveFocus()
    expect(year).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByRole('alert')).toHaveTextContent(/건축연도/)
  })

  it('shows a server error on the build year with 더 보기 open', () => {
    render(
      <ConditionForm
        values={{ ...INITIAL_FORM, destination: PRESET_DESTINATIONS[0], minBuildYear: '2010' }}
        onChange={() => {}}
        onSubmit={() => {}}
        busy={false}
        mode="sheet"
        serverErrors={{ minBuildYear: '서버가 이 건축연도를 받지 않았어요. 값을 확인하세요.' }}
      />,
    )
    expect(screen.getByRole('textbox', { name: '최소 건축연도 (년 이후)' })).toHaveAccessibleDescription(/서버가 이 건축연도/)
  })

  it('marks required fields and announces field errors as alerts (frontend-a11y)', async () => {
    const { user } = setup()
    expect(screen.getByRole('combobox', { name: '목적지' })).toBeRequired()
    for (const name of ['최대 보증금 (만원)', '최대 월세 (만원)', '최대 통근시간 (분)']) expect(screen.getByRole('textbox', { name })).toBeRequired()
    await user.click(screen.getByRole('button', { name: '다음' }))
    expect(screen.getByRole('alert')).toHaveTextContent('목적지를 고르세요.')
  })

  it('disables the submit button while busy', () => {
    setup({ busy: true })
    expect(screen.getByRole('button', { name: '동네 찾기' })).toBeDisabled()
  })
})

describe('ConditionForm (sheet)', () => {
  it('shows all fields at once without step navigation', () => {
    setup({ mode: 'sheet' })
    expect(screen.queryByRole('list', { name: '진행 단계' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '다음' })).not.toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: '목적지' })).toBeInTheDocument()
  })
})
