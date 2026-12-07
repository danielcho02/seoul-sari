import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { recommendNow } from '../api/mockClient'
import { INITIAL_FORM, PRESET_DESTINATIONS, toRequest } from '../lib/form'
import DetailPanel from './DetailPanel'

// S10c(B): 동 상세의 생활안전지도 외부 링크. 점수·순위와 무관한 참고 링크다.
const found = recommendNow(toRequest({ ...INITIAL_FORM, destination: PRESET_DESTINATIONS[0] }))
if (!found.success) throw new Error('목업이 실패했다')
const { area, meta } = { area: found.data.areas[0], meta: found.meta }

function setup() {
  render(
    <DetailPanel
      area={area}
      meta={meta}
      isSample={false}
      level="dong"
      onPreview={vi.fn()}
      onLock={vi.fn()}
      onClose={vi.fn()}
      buildings={{ status: 'idle' }}
      selectedBuildingId={null}
      onSelectBuilding={vi.fn()}
      missingPins={new Set()}
      onRetryBuildings={vi.fn()}
      onEditConditions={vi.fn()}
    />,
  )
}

describe('DetailPanel 생활안전지도 링크', () => {
  it('opens the public Safemap front page in a new window, safely, and says so in the name', () => {
    setup()
    const link = screen.getByRole('link', { name: /생활안전지도에서 범죄주의구간 보기/ })
    expect(link).toHaveAttribute('href', 'https://www.safemap.go.kr/main/smap_renewal.do')
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')
    expect(link).toHaveAccessibleName(/새 창에서 열림/)
    expect(link).toHaveAccessibleDescription(/동 위치가 아닌 첫 화면/)
  })

  it('shows the source, reference-only wording and that it opens the front page, without judgment words', () => {
    setup()
    const note = screen.getByText(/출처: 경찰청/)
    expect(note).toHaveTextContent('참고용 외부 정보')
    expect(note).toHaveTextContent('동 위치가 아닌 첫 화면')
    // 링크 이름과 안내문에서 서비스 이름(생활안전지도)을 뺀 나머지에 판단어가 없어야 한다.
    const link = screen.getByRole('link', { name: /생활안전지도/ })
    const words = `${link.textContent} ${note.textContent}`.replaceAll('생활안전지도', '')
    expect(words).not.toMatch(/안전|위험/)
  })
})
