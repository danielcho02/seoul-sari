import { describe, expect, it } from 'vitest'
import { clampCamera, panBy, screenToMap, zoomAt, type CameraLimits } from './camera'
import type { Box } from './mapFocus'

// 지도 카메라 계산(PR A, QA Q1·Q6). jsdom에는 레이아웃·실제 손가락이 없어 제스처는 이 순수 함수로 증명한다.
const SIZE = { w: 200, h: 100 }
const VB: Box = [0, 0, 100, 50]
const NO_INSETS = { top: 0, right: 0, bottom: 0, left: 0 }
const LIMITS: CameraLimits = { bounds: [0, 0, 100, 50], minW: 10, maxW: 200, insets: NO_INSETS }
const close = (a: number[], b: number[]) => a.forEach((v, i) => expect(v).toBeCloseTo(b[i], 6))

describe('screenToMap', () => {
  it('maps a screen pixel to map units, also with meet letterboxing', () => {
    close(screenToMap(VB, SIZE, [100, 50]), [50, 25])
    // 정사각 viewBox를 2:1 화면에 meet로 그리면 좌우에 50px씩 빈 띠가 생긴다.
    close(screenToMap([0, 0, 100, 100], SIZE, [50, 0]), [0, 0])
    close(screenToMap([0, 0, 100, 100], SIZE, [150, 100]), [100, 100])
  })
})

describe('zoomAt', () => {
  it('keeps the map point under the pointer fixed while zooming in and out', () => {
    const p: [number, number] = [40, 70]
    const before = screenToMap(VB, SIZE, p)
    const zoomedIn = zoomAt(VB, SIZE, p, 2)
    expect(zoomedIn[2]).toBeCloseTo(50)
    close(screenToMap(zoomedIn, SIZE, p), before)
    const zoomedOut = zoomAt(VB, SIZE, p, 0.5)
    expect(zoomedOut[2]).toBeCloseTo(200)
    close(screenToMap(zoomedOut, SIZE, p), before)
  })

  it('keeps the point fixed with meet letterboxing too', () => {
    const square: Box = [0, 0, 100, 100]
    const p: [number, number] = [120, 30]
    close(screenToMap(zoomAt(square, SIZE, p, 3), SIZE, p), screenToMap(square, SIZE, p))
  })

  // 리뷰(63-A): 한계에서 확대하면 clampCamera가 가운데 기준으로 되돌려 포인터 아래 지점이 밀렸다. 한계를 주면 배율을 먼저 깎는다.
  it('does not move the view when zooming past a limit with the limits given', () => {
    const atMin: Box = [20, 10, 10, 5]
    close(zoomAt(atMin, SIZE, [40, 70], 1.25, LIMITS), atMin)
  })

  it('keeps the point under the pointer after zoomAt + clampCamera between the limits', () => {
    const p: [number, number] = [40, 70]
    const zoomed = clampCamera(zoomAt(VB, SIZE, p, 1.25, LIMITS), SIZE, LIMITS)
    close(screenToMap(zoomed, SIZE, p), screenToMap(VB, SIZE, p))
  })
})

describe('panBy', () => {
  it('moves the content with the finger (drag right → view moves left in map units)', () => {
    close(panBy(VB, SIZE, 20, -10), [-10, 5, 100, 50])
  })
})

describe('clampCamera', () => {
  it('limits the zoom range around the same center', () => {
    close(clampCamera([45, 22.5, 2, 1], SIZE, LIMITS), [41, 20.5, 10, 5])
    close(clampCamera([-150, -75, 400, 200], SIZE, LIMITS), [-50, -25, 200, 100])
  })

  it('keeps the middle of the free area over the map so Seoul cannot be dragged away', () => {
    // 오른쪽으로 아주 멀리 끌어도, 보이는 곳 가운데에는 지도의 오른쪽 끝이 남는다.
    const far = clampCamera([500, 0, 100, 50], SIZE, LIMITS)
    expect(far[0] + far[2] / 2).toBeCloseTo(100)
    const up = clampCamera([0, -500, 100, 50], SIZE, LIMITS)
    expect(up[1] + up[3] / 2).toBeCloseTo(0)
  })

  it('measures the middle over the area left free by panels and bars', () => {
    // 오른쪽 100px(화면의 절반)을 패널이 덮으면, 남은 왼쪽 절반의 가운데(화면 50px)가 기준이다.
    const limits = { ...LIMITS, insets: { ...NO_INSETS, right: 100 } }
    const far = clampCamera([500, 0, 100, 50], SIZE, limits)
    close([screenToMap(far, SIZE, [50, 50])[0]], [100])
  })

  it('leaves a view that is already inside alone', () => {
    close(clampCamera(VB, SIZE, LIMITS), VB)
  })
})
