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

// 마지막 핀이 온 뒤 이만큼 조용하면 지도를 핀에 맞춘다.
export const FIT_DELAY_MS = 300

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

// 핀 목록과 지도 위 오버레이를 맞춘다: 없어졌거나 자리·이름이 바뀐 것만 지우고, 새 핀만 만든다.
function syncOverlays({ sdk, map }: DrawnMap, live: Map<string, Live>, next: BuildingPin[], onPick: (id: string) => void) {
  const wanted = new Map(next.map((p) => [p.id, p]))
  for (const [id, item] of live) {
    const pin = wanted.get(id)
    if (pin && sigOf(pin) === item.sig) continue
    item.overlay.setMap(null)
    live.delete(id)
  }
  for (const pin of next) {
    if (live.has(pin.id)) continue
    const button = makeButton(pin, onPick)
    const position = new sdk.maps.LatLng(pin.lat, pin.lng)
    const overlay = new sdk.maps.CustomOverlay({ map, position, content: button, clickable: true })
    live.set(pin.id, { overlay, button, sig: sigOf(pin) })
  }
}

// 카카오 지도 위 건물 핀(HTML 오버레이). 핀 목록이 바뀌면 바뀐 핀만 지우고 더한다(지오코딩 결과가 하나씩 와도 기존 핀은 그대로).
// 핀이 바뀌고 잠잠해지면 지도를 그 동의 핀이 모두 보이게 맞추고, 건물을 고르면 그 핀으로 옮긴다(움직임 줄이기면 바로).
export function useBuildingOverlays(drawn: DrawnMap | null, pins: BuildingPin[] | undefined, selectedId: string | null, onPick: (id: string) => void) {
  const live = useRef(new Map<string, Live>())
  const pick = useRef(onPick)
  // 지도 맞춤 타이머가 그때의 선택을 읽도록 최신 값을 둔다.
  const latest = useRef(selectedId)
  useEffect(() => {
    pick.current = onPick
    latest.current = selectedId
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
    syncOverlays(drawn, live.current, next, (id) => pick.current(id))
    if (!next.length) return
    // 지오코딩 핀이 잇달아 오는 동안은 기다렸다가 한 번만 맞춘다(핀마다 지도가 튀지 않게).
    // 건물을 고른 뒤에는 맞추지 않는다(고른 핀에서 시야를 빼앗지 않게).
    const timer = setTimeout(() => {
      if (latest.current) return
      const bounds = new maps.LatLngBounds()
      for (const p of next) bounds.extend(new maps.LatLng(p.lat, p.lng))
      drawn.map.setBounds(bounds)
    }, FIT_DELAY_MS)
    return () => clearTimeout(timer)
  }, [drawn, pinsKey])

  useEffect(() => {
    if (!drawn) return
    for (const [id, { button }] of live.current) button.setAttribute('aria-pressed', String(id === selectedId))
  }, [drawn, pinsKey, selectedId])

  usePanToChosen(drawn, pins, selectedId)
}

// 고른 건물의 핀으로 지도를 옮긴다(움직임 줄이기면 바로). 그 핀의 자리가 생기거나 바뀔 때만 움직이므로
// 나중에 온 지오코딩 핀으로는 옮기고, 다른 핀이 더 와도 다시 옮기지 않는다.
function usePanToChosen(drawn: DrawnMap | null, pins: BuildingPin[] | undefined, selectedId: string | null) {
  const chosen = selectedId ? pins?.find((p) => p.id === selectedId) : undefined
  const at = chosen ? `${chosen.lat},${chosen.lng}` : ''
  useEffect(() => {
    if (!drawn || !at) return
    const [lat, lng] = at.split(',').map(Number)
    const position = new drawn.sdk.maps.LatLng(lat, lng)
    if (prefersReducedMotion()) drawn.map.setCenter(position)
    else drawn.map.panTo(position)
  }, [drawn, at])
}
