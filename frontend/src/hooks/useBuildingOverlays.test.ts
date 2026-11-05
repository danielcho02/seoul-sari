import { renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { BuildingPin } from '../lib/buildings'
import { FIT_DELAY_MS, useBuildingOverlays, type DrawnMap } from './useBuildingOverlays'

// 카카오 지도 건물 핀 오버레이의 수명(요구 5·10): 바뀐 핀만 갈아 끼움, 지도 맞춤, 고른 핀으로 이동(움직임 줄이기면 바로), 정리.
function fakeMap() {
  const overlays: { content: HTMLElement; clickable?: boolean; map: unknown }[] = []
  const map = { setBounds: vi.fn(), setCenter: vi.fn(), panTo: vi.fn() }
  const sdk = {
    maps: {
      LatLng: function LatLng(lat: number, lng: number) {
        return { lat, lng }
      },
      LatLngBounds: function LatLngBounds() {
        return { extend() {} }
      },
      CustomOverlay: function CustomOverlay(o: { content: HTMLElement; clickable?: boolean; map: unknown }) {
        const overlay = { ...o, setMap: (m: unknown) => (overlay.map = m) }
        overlays.push(overlay)
        return overlay
      },
    },
  }
  return { drawn: { sdk, map } as unknown as DrawnMap, overlays, map }
}

const pin = (id: string, rank: number, lat = 37.48): BuildingPin => ({ id, rank, label: `${rank}위 건물${id}`, lat, lng: 126.95 })
const reduceMotion = (reduce: boolean) => vi.stubGlobal('matchMedia', (q: string) => ({ matches: reduce && q.includes('reduce') }))

afterEach(() => {
  vi.unstubAllGlobals()
})

type Props = { pins: BuildingPin[]; selected: string | null }

describe('useBuildingOverlays', () => {
  it('adds only new pins, replaces moved ones and keeps the rest (focus survives)', () => {
    const { drawn, overlays } = fakeMap()
    const { rerender } = renderHook((p: Props) => useBuildingOverlays(drawn, p.pins, p.selected, () => {}), {
      initialProps: { pins: [pin('a', 1)], selected: null } as Props,
    })
    const first = overlays[0]
    rerender({ pins: [pin('a', 1), pin('b', 2)], selected: null })
    expect(overlays).toHaveLength(2)
    expect(first.map).not.toBeNull()
    rerender({ pins: [pin('a', 1, 37.49), pin('b', 2)], selected: null })
    expect(first.map).toBeNull()
    expect(overlays).toHaveLength(3)
    expect(overlays.every((o) => o.clickable === true)).toBe(true)
  })

  it('names each pin, reports clicks and marks the chosen one pressed', () => {
    const { drawn, overlays } = fakeMap()
    const onPick = vi.fn()
    const { rerender } = renderHook((p: Props) => useBuildingOverlays(drawn, p.pins, p.selected, onPick), {
      initialProps: { pins: [pin('a', 1), pin('b', 2)], selected: null } as Props,
    })
    expect(overlays.map((o) => o.content.getAttribute('aria-label'))).toEqual(['1위 건물a', '2위 건물b'])
    overlays[1].content.click()
    expect(onPick).toHaveBeenCalledWith('b')
    rerender({ pins: [pin('a', 1), pin('b', 2)], selected: 'b' })
    expect(overlays.map((o) => o.content.getAttribute('aria-pressed'))).toEqual(['false', 'true'])
  })

  it('fits the map once the pins settle, not on every arriving pin', () => {
    vi.useFakeTimers()
    try {
      const { drawn, map } = fakeMap()
      const { rerender } = renderHook((p: Props) => useBuildingOverlays(drawn, p.pins, p.selected, () => {}), {
        initialProps: { pins: [pin('a', 1)], selected: null } as Props,
      })
      vi.advanceTimersByTime(FIT_DELAY_MS - 1)
      rerender({ pins: [pin('a', 1), pin('b', 2)], selected: null })
      vi.advanceTimersByTime(FIT_DELAY_MS - 1)
      rerender({ pins: [pin('a', 1), pin('b', 2), pin('c', 3)], selected: null })
      expect(map.setBounds).not.toHaveBeenCalled()
      vi.advanceTimersByTime(FIT_DELAY_MS)
      expect(map.setBounds).toHaveBeenCalledTimes(1)
    } finally {
      vi.useRealTimers()
    }
  })

  it('keeps the view on the chosen pin: no fit over it, no re-pan when other pins arrive (santa 2라운드)', () => {
    vi.useFakeTimers()
    try {
      reduceMotion(false)
      const { drawn, map } = fakeMap()
      const { rerender } = renderHook((p: Props) => useBuildingOverlays(drawn, p.pins, p.selected, () => {}), {
        initialProps: { pins: [pin('a', 1)], selected: 'a' } as Props,
      })
      expect(map.panTo).toHaveBeenCalledTimes(1)
      rerender({ pins: [pin('a', 1), pin('b', 2)], selected: 'a' })
      vi.advanceTimersByTime(FIT_DELAY_MS * 2)
      expect(map.setBounds).not.toHaveBeenCalled()
      expect(map.panTo).toHaveBeenCalledTimes(1)
    } finally {
      vi.useRealTimers()
    }
  })

  it('pans to a chosen building once its pin arrives later (geocoded after the choice)', () => {
    reduceMotion(false)
    const { drawn, map } = fakeMap()
    const { rerender } = renderHook((p: Props) => useBuildingOverlays(drawn, p.pins, p.selected, () => {}), {
      initialProps: { pins: [pin('a', 1)], selected: 'b' } as Props,
    })
    expect(map.panTo).not.toHaveBeenCalled()
    rerender({ pins: [pin('a', 1), pin('b', 2)], selected: 'b' })
    expect(map.panTo).toHaveBeenCalledTimes(1)
  })

  it('pans to the chosen pin, or jumps there with reduced motion', () => {
    reduceMotion(false)
    const smooth = fakeMap()
    const { rerender } = renderHook((p: Props) => useBuildingOverlays(smooth.drawn, p.pins, p.selected, () => {}), {
      initialProps: { pins: [pin('a', 1)], selected: null } as Props,
    })
    rerender({ pins: [pin('a', 1)], selected: 'a' })
    expect(smooth.map.panTo).toHaveBeenCalledTimes(1)
    expect(smooth.map.setCenter).not.toHaveBeenCalled()

    reduceMotion(true)
    const still = fakeMap()
    renderHook(() => useBuildingOverlays(still.drawn, [pin('a', 1)], 'a', () => {}))
    expect(still.map.setCenter).toHaveBeenCalledTimes(1)
    expect(still.map.panTo).not.toHaveBeenCalled()
  })

  it('removes every overlay on unmount and draws nothing before the map is ready', () => {
    const { drawn, overlays } = fakeMap()
    renderHook(() => useBuildingOverlays(null, [pin('a', 1)], null, () => {}))
    expect(overlays).toHaveLength(0)
    const { unmount } = renderHook(() => useBuildingOverlays(drawn, [pin('a', 1), pin('b', 2)], null, () => {}))
    unmount()
    expect(overlays.every((o) => o.map === null)).toBe(true)
  })
})
