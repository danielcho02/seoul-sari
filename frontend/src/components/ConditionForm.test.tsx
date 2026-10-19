import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { INITIAL_FORM } from '../lib/form'
import ConditionForm from './ConditionForm'

// 폼 값은 App이 들고 있다. 테스트에서는 같은 일을 하는 얇은 껍데기를 쓴다.
function Harness({ onSubmit, busy }: { onSubmit: () => void; busy: boolean }) {
  const [values, setValues] = useState(INITIAL_FORM)
  return <ConditionForm values={values} onChange={setValues} onSubmit={onSubmit} busy={busy} />
}

function setup(busy = false) {
  const onSubmit = vi.fn()
  const user = userEvent.setup()
  render(<Harness onSubmit={onSubmit} busy={busy} />)
  return { onSubmit, user }
}

const slider = (name: string) => screen.getByRole('slider', { name })

describe('ConditionForm', () => {
  it('labels every control and starts from the P1 conditions', () => {
    setup()
    expect(screen.getByRole('combobox', { name: '목적지' })).toHaveValue('')
    expect(screen.getByRole('textbox', { name: '최대 보증금 (만원)' })).toHaveValue('1000')
    expect(screen.getByRole('textbox', { name: '최대 월세 (만원)' })).toHaveValue('60')
    expect(screen.getByRole('textbox', { name: '최대 통근시간 (분)' })).toHaveValue('40')
    expect(slider('주거비')).toHaveAttribute('aria-valuetext', '반영 40%')
    expect(slider('통근')).toHaveAttribute('aria-valuetext', '반영 35%')
    expect(slider('역 접근성')).toHaveAttribute('aria-valuetext', '반영 15%')
    expect(slider('생활편의')).toHaveAttribute('aria-valuetext', '반영 10%')
    expect(screen.getByRole('radio', { name: '33㎡ 이하' })).toBeChecked()
  })

  it('fixes the mode to subway and shows bus as not ready', () => {
    setup()
    expect(screen.getByRole('radio', { name: '지하철' })).toBeChecked()
    expect(screen.getByRole('radio', { name: '버스 준비 중' })).toBeDisabled()
  })

  it('shows accessible errors and focuses the first invalid field', async () => {
    const { onSubmit, user } = setup()
    const rent = screen.getByRole('textbox', { name: '최대 월세 (만원)' })
    await user.clear(rent)
    await user.type(rent, '5')
    await user.click(screen.getByRole('button', { name: '추천 받기' }))

    expect(onSubmit).not.toHaveBeenCalled()
    const destination = screen.getByRole('combobox', { name: '목적지' })
    expect(destination).toHaveFocus()
    expect(destination).toHaveAttribute('aria-invalid', 'true')
    expect(destination).toHaveAccessibleDescription('목적지를 고르세요.')
    expect(rent).toHaveAttribute('aria-invalid', 'true')
    expect(rent).toHaveAccessibleDescription(expect.stringContaining('최대 월세는 10~500만원 사이여야 합니다.'))
  })

  it('clears an error once the field is fixed and submitted again', async () => {
    const { onSubmit, user } = setup()
    await user.click(screen.getByRole('button', { name: '추천 받기' }))
    expect(screen.getByText('목적지를 고르세요.')).toBeInTheDocument()

    await user.selectOptions(screen.getByRole('combobox', { name: '목적지' }), '광화문역 (5호선)')
    // 고친 칸의 오류는 제출 전에 바로 사라진다.
    expect(screen.queryByText('목적지를 고르세요.')).not.toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: '목적지' })).not.toHaveAttribute('aria-invalid')
    await user.click(screen.getByRole('button', { name: '추천 받기' }))

    expect(onSubmit).toHaveBeenCalledTimes(1)
  })

  it('normalizes the four importance sliders to a total of 100 as you move them', () => {
    setup()
    fireEvent.change(slider('주거비'), { target: { value: '50' } })
    fireEvent.change(slider('통근'), { target: { value: '50' } })
    fireEvent.change(slider('역 접근성'), { target: { value: '50' } })
    fireEvent.change(slider('생활편의'), { target: { value: '0' } })

    expect(slider('주거비')).toHaveAttribute('aria-valuetext', '반영 34%')
    expect(slider('통근')).toHaveAttribute('aria-valuetext', '반영 33%')
    expect(slider('역 접근성')).toHaveAttribute('aria-valuetext', '반영 33%')
    expect(slider('생활편의')).toHaveAttribute('aria-valuetext', '반영 0%')
    expect(screen.getByText('합계 100')).toBeInTheDocument()
  })

  it('refuses all-zero importance', async () => {
    const { onSubmit, user } = setup()
    for (const name of ['주거비', '통근', '역 접근성', '생활편의']) {
      fireEvent.change(slider(name), { target: { value: '0' } })
    }
    await user.selectOptions(screen.getByRole('combobox', { name: '목적지' }), '강남역 (2호선·신분당선)')
    await user.click(screen.getByRole('button', { name: '추천 받기' }))

    expect(onSubmit).not.toHaveBeenCalled()
    expect(screen.getByRole('group', { name: '중요도' })).toHaveAccessibleDescription(
      expect.stringContaining('중요도를 하나 이상 0보다 크게 두세요.'),
    )
    expect(slider('주거비')).toHaveFocus()
  })

  it('submits the P2 request from keyboard input alone', async () => {
    const { onSubmit, user } = setup()
    await user.selectOptions(screen.getByRole('combobox', { name: '목적지' }), '강남역 (2호선·신분당선)')
    const deposit = screen.getByRole('textbox', { name: '최대 보증금 (만원)' })
    await user.clear(deposit)
    await user.type(deposit, '3,000')
    await user.clear(screen.getByRole('textbox', { name: '최대 월세 (만원)' }))
    await user.type(screen.getByRole('textbox', { name: '최대 월세 (만원)' }), '80')
    await user.clear(screen.getByRole('textbox', { name: '최대 통근시간 (분)' }))
    await user.type(screen.getByRole('textbox', { name: '최대 통근시간 (분)' }), '45')
    fireEvent.change(slider('주거비'), { target: { value: '20' } })
    fireEvent.change(slider('통근'), { target: { value: '50' } })
    fireEvent.change(slider('역 접근성'), { target: { value: '20' } })
    fireEvent.change(slider('생활편의'), { target: { value: '10' } })
    await user.click(screen.getByRole('radio', { name: '33~60㎡' }))
    await user.type(screen.getByRole('textbox', { name: '최대 통근시간 (분)' }), '{Enter}')

    expect(onSubmit).toHaveBeenCalledWith({
      destination: { lat: 37.4979, lng: 127.0276 },
      budget: { max_deposit: 3000, max_rent: 80 },
      max_commute_min: 45,
      mode: 'subway',
      weights: { cost: 20, commute: 50, station: 20, amenity: 10 },
      area_band: '33_60',
      housing_types: ['apartment', 'officetel', 'rowhouse', 'detached'],
      limit: 10,
    })
  })

  it('disables the submit button while busy', () => {
    setup(true)
    expect(screen.getByRole('button', { name: '추천 받기' })).toBeDisabled()
  })
})
