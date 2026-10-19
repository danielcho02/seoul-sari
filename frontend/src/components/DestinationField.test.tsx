import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Destination } from '../lib/form'
import DestinationField from './DestinationField'

const kakao = vi.hoisted(() => ({ key: 'js-key', load: vi.fn() }))

vi.mock('../lib/kakao', () => ({
  kakaoJsKey: () => kakao.key,
  loadKakao: kakao.load,
}))

type SearchResult = [unknown[], string]

function fakeSdk(result: SearchResult) {
  const keywordSearch = vi.fn((_q: string, cb: (data: unknown[], status: string) => void) => cb(...result))
  return {
    keywordSearch,
    sdk: {
      maps: {
        services: {
          Places: function Places() {
            return { keywordSearch }
          },
          Status: { OK: 'OK', ZERO_RESULT: 'ZERO_RESULT', ERROR: 'ERROR' },
        },
      },
    },
  }
}

const GANGNAM = {
  id: '21160803',
  place_name: '강남역 2호선',
  road_address_name: '서울 강남구 강남대로 396',
  address_name: '서울 강남구 역삼동 858',
  x: '127.0276',
  y: '37.4979',
}

function Harness({ onChange }: { onChange: (d: Destination | null) => void }) {
  const [value, setValue] = useState<Destination | null>(null)
  return (
    <DestinationField
      value={value}
      onChange={(d) => {
        setValue(d)
        onChange(d)
      }}
    />
  )
}

beforeEach(() => {
  kakao.key = 'js-key'
  kakao.load.mockReset()
})

describe('DestinationField with a Kakao JS key', () => {
  it('searches places and keeps the chosen coordinates only in component state', async () => {
    const { sdk, keywordSearch } = fakeSdk([[GANGNAM], 'OK'])
    kakao.load.mockResolvedValue(sdk)
    const onChange = vi.fn()
    const user = userEvent.setup()
    render(<Harness onChange={onChange} />)

    const input = await screen.findByRole('searchbox', { name: '목적지 검색' })
    await user.type(input, '강남역{Enter}')

    expect(keywordSearch).toHaveBeenCalledWith('강남역', expect.any(Function))
    await user.click(await screen.findByRole('button', { name: '강남역 2호선 선택 (서울 강남구 강남대로 396)' }))
    expect(onChange).toHaveBeenCalledWith({ label: '강남역 2호선', lat: 37.4979, lng: 127.0276 })
    expect(screen.getByText('선택한 목적지: 강남역 2호선')).toBeInTheDocument()
    expect(kakao.load).toHaveBeenCalledWith('js-key')
  })

  it('tells the user when nothing matches', async () => {
    kakao.load.mockResolvedValue(fakeSdk([[], 'ZERO_RESULT']).sdk)
    const user = userEvent.setup()
    render(<Harness onChange={vi.fn()} />)

    await user.type(await screen.findByRole('searchbox', { name: '목적지 검색' }), '없는곳')
    await user.click(screen.getByRole('button', { name: '검색' }))

    expect(await screen.findByText('검색 결과가 없습니다.')).toBeInTheDocument()
  })

  it('reports a search error', async () => {
    kakao.load.mockResolvedValue(fakeSdk([[], 'ERROR']).sdk)
    const user = userEvent.setup()
    render(<Harness onChange={vi.fn()} />)

    await user.type(await screen.findByRole('searchbox', { name: '목적지 검색' }), '역{Enter}')

    expect(await screen.findByText('장소 검색에 실패했습니다. 잠시 뒤 다시 시도하세요.')).toBeInTheDocument()
  })

  it('asks for a query before searching', async () => {
    const { sdk, keywordSearch } = fakeSdk([[GANGNAM], 'OK'])
    kakao.load.mockResolvedValue(sdk)
    const user = userEvent.setup()
    render(<Harness onChange={vi.fn()} />)

    await screen.findByRole('searchbox', { name: '목적지 검색' })
    await user.click(screen.getByRole('button', { name: '검색' }))

    expect(screen.getByText('검색어를 입력하세요.')).toBeInTheDocument()
    expect(keywordSearch).not.toHaveBeenCalled()
  })

  it('falls back to the preset stations when the SDK fails to load', async () => {
    kakao.load.mockRejectedValue(new Error('카카오 지도 SDK를 불러오지 못했습니다.'))
    const onChange = vi.fn()
    const user = userEvent.setup()
    render(<Harness onChange={onChange} />)

    expect(await screen.findByText(/장소 검색을 쓸 수 없어 주요 역 목록으로 고릅니다/)).toBeInTheDocument()
    await user.selectOptions(screen.getByRole('combobox', { name: '목적지' }), '강남역 (2호선·신분당선)')
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ lat: 37.4979, lng: 127.0276 }))
  })
})

describe('DestinationField without a key', () => {
  it('uses the preset select and never loads the SDK', async () => {
    kakao.key = ''
    const onChange = vi.fn()
    const user = userEvent.setup()
    render(<Harness onChange={onChange} />)

    await user.selectOptions(screen.getByRole('combobox', { name: '목적지' }), '서울대입구역 (2호선)')
    expect(onChange).toHaveBeenLastCalledWith({ label: '서울대입구역 (2호선)', lat: 37.4812, lng: 126.9527 })
    await user.selectOptions(screen.getByRole('combobox', { name: '목적지' }), '')
    expect(onChange).toHaveBeenLastCalledWith(null)
    expect(kakao.load).not.toHaveBeenCalled()
  })
})
