import { useEffect, useRef } from 'react'
import type { BuildingPin } from '../lib/buildings'
import type { KakaoCustomOverlay, KakaoMap, KakaoSdk } from '../lib/kakao'
import { prefersReducedMotion } from '../lib/motion'

export interface DrawnMap {
  sdk: KakaoSdk
  map: KakaoMap
}

interface Live {
  overlay: KakaoCustomOverlay
  button: HTMLButtonElement
  // 자리·이름이 같으면 그대로 둔다(다시 만들면 그 버튼에 있던 키보드 초점이 날아간다).
  sig: string
}

const sigOf = (p: BuildingPin) => `${p.lat},${p.lng},${p.label}`

function makeButton(pin: BuildingPin, onPick: (id: string) => void): HTMLButtonElement {
  // DOM API로만 만든다(HTML 문자열을 넣지 않는다). 이름은 "n위 건물명", 누름 상태는 아래 효과가 맞춘다.
  const button = document.createElement('button')
  button.type = 'button'
  button.className = 'building-pin is-overlay'
  button.textContent = String(pin.rank)
  button.setAttribute('aria-label', pin.label)
  button.setAttribute('aria-pressed', 'false')
  button.addEventListener('click', () => onPick(pin.id))
  return button
}

// 카카오 지도 위 건물 핀(HTML 오버레이). 핀 목록이 바뀌면 바뀐 핀만 지우고 더한다(지오코딩 결과가 하나씩 와도 기존 핀은 그대로).
// 핀이 바뀌면 지도를 그 동의 핀이 모두 보이게 맞추고, 건물을 고르면 그 핀으로 옮긴다(움직임 줄이기면 바로).
export function useBuildingOverlays(drawn: DrawnMap | null, pins: BuildingPin[] | undefined, selectedId: string | null, onPick: (id: string) => void) {
  const live = useRef(new Map<string, Live>())
  const pick = useRef(onPick)
  useEffect(() => {
    pick.current = onPick
  })
  const pinsKey = JSON.stringify(pins ?? [])

  useEffect(() => {
    if (!drawn) return
    const shown = live.current
    return () => {
      for (const { overlay } of shown.values()) overlay.setMap(null)
      shown.clear()
    }
  }, [drawn])

  useEffect(() => {
    if (!drawn) return
    const { maps } = drawn.sdk
    const next = JSON.parse(pinsKey) as BuildingPin[]
    const wanted = new Map(next.map((p) => [p.id, p]))
    for (const [id, item] of live.current) {
      const pin = wanted.get(id)
      if (pin && sigOf(pin) === item.sig) continue
      item.overlay.setMap(null)
      live.current.delete(id)
    }
    for (const pin of next) {
      if (live.current.has(pin.id)) continue
      const button = makeButton(pin, (id) => pick.current(id))
      const position = new maps.LatLng(pin.lat, pin.lng)
      const overlay = new maps.CustomOverlay({ map: drawn.map, position, content: button, clickable: true })
      live.current.set(pin.id, { overlay, button, sig: sigOf(pin) })
    }
    if (!next.length) return
    const bounds = new maps.LatLngBounds()
    for (const p of next) bounds.extend(new maps.LatLng(p.lat, p.lng))
    drawn.map.setBounds(bounds)
  }, [drawn, pinsKey])

  useEffect(() => {
    if (!drawn) return
    for (const [id, { button }] of live.current) button.setAttribute('aria-pressed', String(id === selectedId))
    const chosen = selectedId ? (JSON.parse(pinsKey) as BuildingPin[]).find((p) => p.id === selectedId) : undefined
    if (!chosen) return
    const at = new drawn.sdk.maps.LatLng(chosen.lat, chosen.lng)
    if (prefersReducedMotion()) drawn.map.setCenter(at)
    else drawn.map.panTo(at)
  }, [drawn, pinsKey, selectedId])
}
