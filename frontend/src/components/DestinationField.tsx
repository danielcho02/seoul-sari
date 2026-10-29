import { useEffect, useId, useRef, useState, type KeyboardEvent, type Ref } from 'react'
import { PRESET_DESTINATIONS, type Destination } from '../lib/form'
import { kakaoJsKey, loadKakao, type KakaoPlace, type KakaoSdk } from '../lib/kakao'

interface Props {
  value: Destination | null
  onChange: (destination: Destination | null) => void
  error?: string
  ref?: Ref<HTMLInputElement | HTMLSelectElement>
}

type Sdk = { status: 'loading' } | { status: 'ready'; sdk: KakaoSdk } | { status: 'failed' }

// 목적지 좌표는 부모 상태와 요청 본문에만 간다. 검색어·결과도 이 컴포넌트 상태에만 둔다(데이터 규칙 1).
export default function DestinationField(props: Props) {
  const key = kakaoJsKey()
  const [sdk, setSdk] = useState<Sdk>({ status: 'loading' })

  useEffect(() => {
    if (!key) return
    let alive = true
    loadKakao(key).then(
      (loaded) => alive && setSdk({ status: 'ready', sdk: loaded }),
      () => alive && setSdk({ status: 'failed' }),
    )
    return () => {
      alive = false
    }
  }, [key])

  if (!key) return <PresetSelect {...props} />
  if (sdk.status === 'failed') return <PresetSelect {...props} note="장소 검색을 쓸 수 없어 주요 역 목록으로 고릅니다." />
  // 준비되는 동안에도 주요 역은 고를 수 있게 한다(초점 이동·라벨 유지).
  if (sdk.status === 'loading') return <PresetSelect {...props} note="장소 검색을 준비하는 중… 그동안 주요 역에서 고를 수 있습니다." />
  return <PlaceSearch {...props} sdk={sdk.sdk} />
}

function ErrorText({ id, error }: { id: string; error?: string }) {
  return error ? (
    <p id={id} className="field-error" role="alert">
      {error}
    </p>
  ) : null
}

function PresetSelect({ value, onChange, error, ref, note }: Props & { note?: string }) {
  const id = useId()
  const selected = PRESET_DESTINATIONS.findIndex((p) => p.label === value?.label)
  return (
    <div className="field">
      <label htmlFor={`${id}-select`}>목적지</label>
      {note && <p className="field-hint">{note}</p>}
      <select
        id={`${id}-select`}
        ref={ref as Ref<HTMLSelectElement>}
        value={selected < 0 ? '' : String(selected)}
        aria-required="true"
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${id}-error` : undefined}
        onChange={(e) => onChange(e.target.value === '' ? null : PRESET_DESTINATIONS[Number(e.target.value)])}
      >
        <option value="">목적지를 고르세요</option>
        {PRESET_DESTINATIONS.map((p, i) => (
          <option key={p.label} value={String(i)}>
            {p.label}
          </option>
        ))}
      </select>
      <ErrorText id={`${id}-error`} error={error} />
    </div>
  )
}

function PlaceSearch({ value, onChange, error, ref, sdk }: Props & { sdk: KakaoSdk }) {
  const id = useId()
  const [query, setQuery] = useState('')
  const [places, setPlaces] = useState<KakaoPlace[]>([])
  const [message, setMessage] = useState('')
  // 늦게 온 이전 검색 결과가 새 결과를 덮지 않게 한다.
  const latest = useRef(0)

  function search() {
    const q = query.trim()
    if (!q) return setMessage('검색어를 입력하세요.')
    const ticket = ++latest.current
    new sdk.maps.services.Places().keywordSearch(q, (data, status) => {
      if (ticket !== latest.current) return
      const { Status } = sdk.maps.services
      setPlaces(status === Status.OK ? data : [])
      setMessage(
        status === Status.OK
          ? `검색 결과 ${data.length}곳`
          : status === Status.ZERO_RESULT
            ? '검색 결과가 없습니다.'
            : '장소 검색에 실패했습니다. 잠시 뒤 다시 시도하세요.',
      )
    })
  }

  function onKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    // 폼 전체 제출 대신 장소 검색을 한다. 한글 조합을 끝내는 Enter는 건너뛴다.
    if (e.key !== 'Enter' || e.nativeEvent.isComposing) return
    e.preventDefault()
    search()
  }

  const describedBy = [error && `${id}-error`, value && `${id}-chosen`].filter(Boolean).join(' ') || undefined

  return (
    <div className="field">
      <label htmlFor={`${id}-q`}>목적지 검색</label>
      <div className="search-row">
        <input
          id={`${id}-q`}
          ref={ref as Ref<HTMLInputElement>}
          type="search"
          autoComplete="off"
          placeholder="회사·학교 이름이나 주소"
          value={query}
          aria-required="true"
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={onKeyDown}
        />
        <button type="button" className="button-secondary" onClick={search}>
          검색
        </button>
      </div>
      {value && (
        <p id={`${id}-chosen`} className="field-hint">
          선택한 목적지: {value.label}
        </p>
      )}
      <p role="status" className="field-hint">
        {message}
      </p>
      {places.length > 0 && (
        <ul className="place-list" aria-label="검색 결과">
          {places.map((p) => {
            const address = p.road_address_name || p.address_name
            return (
              <li key={p.id}>
                <button
                  type="button"
                  className="place"
                  aria-label={`${p.place_name} 선택 (${address})`}
                  onClick={() => {
                    const lat = Number.parseFloat(p.y)
                    const lng = Number.parseFloat(p.x)
                    if (!Number.isFinite(lat) || !Number.isFinite(lng))
                      return setMessage('좌표가 없는 장소입니다. 다른 결과를 고르세요.')
                    onChange({ label: p.place_name, lat, lng })
                    setPlaces([])
                    setMessage(`${p.place_name}을(를) 목적지로 골랐습니다.`)
                    // 누른 버튼이 목록과 함께 사라지므로 초점을 검색칸으로 돌린다.
                    document.getElementById(`${id}-q`)?.focus()
                  }}
                >
                  <span className="place-name">{p.place_name}</span>
                  <span className="place-address">{address}</span>
                </button>
              </li>
            )
          })}
        </ul>
      )}
      <ErrorText id={`${id}-error`} error={error} />
    </div>
  )
}
