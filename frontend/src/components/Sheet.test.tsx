import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import Sheet from './Sheet'

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

function setup() {
  const onClose = vi.fn()
  const user = userEvent.setup()
  const view = render(
    <Sheet title="조건" onClose={onClose}>
      <button type="button">안</button>
    </Sheet>,
  )
  return { onClose, user, ...view }
}

describe('Sheet (motion-patterns modal rules)', () => {
  it('is a labelled modal dialog that locks page scroll while open', () => {
    const { unmount } = setup()
    expect(screen.getByRole('dialog', { name: '조건' })).toHaveAttribute('aria-modal', 'true')
    expect(document.body.style.overflow).toBe('hidden')
    unmount()
    expect(document.body.style.overflow).toBe('')
  })

  it('allows scrolling when a sheet initially focuses an invalid field', () => {
    const focus = vi.spyOn(HTMLElement.prototype, 'focus')
    render(
      <Sheet title="조건" onClose={vi.fn()}>
        <input aria-label="최소 건축연도" aria-invalid="true" />
      </Sheet>,
    )

    expect(screen.getByRole('textbox', { name: '최소 건축연도' })).toHaveFocus()
    expect(focus).toHaveBeenCalledWith({ preventScroll: false })
  })

  it('closes at once under reduced motion (tests have no matchMedia)', async () => {
    const { onClose, user } = setup()
    await user.click(screen.getByRole('button', { name: '닫기' }))
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('plays a short exit before closing when motion is allowed', async () => {
    vi.stubGlobal('matchMedia', () => ({ matches: false }))
    const { onClose, user } = setup()
    await user.keyboard('{Escape}')
    expect(screen.getByRole('dialog')).toHaveClass('is-closing')
    expect(onClose).not.toHaveBeenCalled()
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1))
  })
})
